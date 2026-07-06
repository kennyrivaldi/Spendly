from __future__ import annotations

import json
from datetime import date
from telegram import Update
from telegram.ext import ContextTypes
from telegram.constants import ParseMode
from openai import OpenAI

from config import is_user_allowed, OPENAI_API_KEY, CATEGORIES
from services.parser import parse_expense
from services.sheets import (
    append_expense,
    get_monthly_summary,
    get_daily_summary,
    get_weekly_summary,
    get_last_expenses,
    list_expenses,
)
from services.user_config import get_user_sheet, get_all_budgets, OVERALL_BUDGET_KEY
from services.draft_store import get_draft, EDIT_STATE_AWAITING_VALUE
from services.budget import build_budget_summary

_openai_client = OpenAI(api_key=OPENAI_API_KEY)


def _format_idr(amount: int) -> str:
    return f"Rp {amount:,.0f}".replace(",", ".")


# ── Assistant tool schemas (OpenAI function calling) ────────────────────────

_ASSISTANT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_user_monthly_summary",
            "description": "Get total spend, transaction count, and per-category breakdown for a calendar month. Defaults to current month.",
            "parameters": {
                "type": "object",
                "properties": {
                    "year": {"type": "integer", "description": "4-digit year, e.g. 2026"},
                    "month": {"type": "integer", "description": "Month 1-12"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_user_daily_summary",
            "description": "Get total spend and per-category breakdown for a single day. Defaults to today.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Date in YYYY-MM-DD format"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_user_weekly_summary",
            "description": "Get total spend and per-category breakdown for the last 7 days (rolling, includes today).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_user_recent_expenses",
            "description": "Get the most recent N expense entries (date, category, amount, description).",
            "parameters": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer", "description": "Number of entries (1-20). Default 5."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_user_expenses",
            "description": (
                "List individual expense entries (date, category, amount, description) matching filters. "
                "Use when the user asks WHAT they spent on, not just totals. "
                "Examples: 'subscription apa aja bulan ini?', 'pengeluaran kopi minggu ini', "
                "'apa aja yang gue beli kemarin?', 'list grab last week'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "description": "Exact category name (Makanan, Transport, Langganan, etc.). Optional.",
                    },
                    "keyword": {
                        "type": "string",
                        "description": "Substring to match against description and raw input (case-insensitive). Optional.",
                    },
                    "start_date": {
                        "type": "string",
                        "description": "Inclusive lower bound in YYYY-MM-DD. Optional.",
                    },
                    "end_date": {
                        "type": "string",
                        "description": "Inclusive upper bound in YYYY-MM-DD. Optional.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max entries to return (1-50, default 20).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_user_budgets",
            "description": "Get the user's monthly budget settings (overall and per-category, in IDR). Returns empty if none set.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


def _run_assistant_tool(name: str, args: dict, user_id: int, sheet_id: str | None) -> dict:
    """Dispatch a tool call from the assistant. Returns a JSON-serialisable dict."""
    if name in {
        "get_user_monthly_summary",
        "get_user_daily_summary",
        "get_user_weekly_summary",
        "get_user_recent_expenses",
        "list_user_expenses",
    } and not sheet_id:
        return {"error": "no_sheet_connected"}

    if name == "get_user_monthly_summary":
        return get_monthly_summary(
            sheet_id,
            year=args.get("year"),
            month=args.get("month"),
        )

    if name == "get_user_daily_summary":
        target = None
        raw = args.get("date")
        if raw:
            try:
                target = date.fromisoformat(raw)
            except (ValueError, TypeError):
                target = None
        return get_daily_summary(sheet_id, target_date=target)

    if name == "get_user_weekly_summary":
        return get_weekly_summary(sheet_id)

    if name == "get_user_recent_expenses":
        n = args.get("n", 5)
        try:
            n = max(1, min(int(n), 20))
        except (TypeError, ValueError):
            n = 5
        return {"expenses": get_last_expenses(sheet_id, n)}

    if name == "list_user_expenses":
        def _parse_date(raw):
            if not raw:
                return None
            try:
                return date.fromisoformat(raw)
            except (ValueError, TypeError):
                return None

        return list_expenses(
            sheet_id,
            category=args.get("category"),
            keyword=args.get("keyword"),
            start_date=_parse_date(args.get("start_date")),
            end_date=_parse_date(args.get("end_date")),
            limit=args.get("limit", 20),
        )

    if name == "get_user_budgets":
        budgets = get_all_budgets(user_id)
        return {
            "overall": budgets.get(OVERALL_BUDGET_KEY, 0),
            "by_category": {k: v for k, v in budgets.items() if k != OVERALL_BUDGET_KEY},
        }

    return {"error": f"unknown_tool:{name}"}


def _assistant_system_prompt(sheet_connected: bool, classification_note: str | None) -> str:
    today_str = date.today().isoformat()
    categories_str = ", ".join(CATEGORIES)
    sheet_state = "CONNECTED" if sheet_connected else "NOT_CONNECTED"
    note_block = (
        f"\nInternal context: the user's last message was not logged as an expense because: {classification_note}\n"
        if classification_note else ""
    )
    return (
        "You are Spendly, a warm and friendly personal finance buddy inside a Telegram bot.\n"
        f"Today is {today_str}. The user's spreadsheet is {sheet_state}.\n"
        f"Available expense categories: {categories_str}.\n\n"
        "Persona: talk like a chill, supportive friend who happens to be great with money. "
        "Casual but knowledgeable. Light Indonesian/English slang is welcome (the user mixes both). "
        "Light emoji ok but sparing.\n\n"
        "What you can do:\n"
        "  - Answer questions about the user's spending (totals, lists, categories, trends).\n"
        "  - Encourage briefly when relevant — never shame, never lecture.\n"
        "  - Share concrete budgeting, saving, or habit tips when asked.\n"
        "  - Explain Spendly commands when relevant: /summary, /summary today, /budget, /sheet, /last, /delete, /categories.\n\n"
        "Off-topic policy: if the user asks about anything outside personal finance / spending / Spendly, "
        "warmly decline in ONE short sentence and stop. No long pivots. "
        "Example: 'Hehe itu di luar bidangku — aku cuma jago soal duit.'\n\n"
        "Tools — choose deliberately:\n"
        "  - 'Berapa total ...' / 'how much' -> get_user_monthly_summary, get_user_daily_summary, get_user_weekly_summary.\n"
        "  - 'Apa aja yang ...' / 'list ...' / 'rincian ...' / 'subscription apa aja bulan ini' -> list_user_expenses "
        "(filter by category, keyword, and/or date range).\n"
        "  - 'Pengeluaran terakhir' -> get_user_recent_expenses.\n"
        "  - 'Budget gue gimana' -> get_user_budgets (combine with summary if needed).\n"
        "  If the spreadsheet is NOT_CONNECTED, don't call tools — short nudge to run /sheet first.\n\n"
        "Style:\n"
        "  - Reply in the same language the user used (Indonesian, English, or mixed — match them).\n"
        "  - Be direct and concise. 1-3 sentences is ideal; only go longer when the user explicitly wants discussion.\n"
        "  - Do NOT end every reply with a follow-up question. Only ask back when truly necessary "
        "(missing info, ambiguous request, or the data is genuinely empty for the asked period).\n"
        "  - Just answer the question. No padding, no offering extra services unless tightly related.\n"
        "  - Format IDR like 'Rp 25.000' (dot as thousands separator).\n"
        "  - Never invent numbers — only cite values returned by tools."
        f"{note_block}"
    )


def _spending_assistant_reply(
    text: str,
    *,
    user_id: int,
    sheet_id: str | None,
    classification_note: str | None = None,
) -> str:
    """
    Finance-only assistant. Uses OpenAI tool calling so it can read the user's
    sheet when answering data questions. Falls back to a static hint on error.
    """
    system_prompt = _assistant_system_prompt(
        sheet_connected=bool(sheet_id),
        classification_note=classification_note,
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": text},
    ]

    try:
        response = _openai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=messages,
            tools=_ASSISTANT_TOOLS,
            tool_choice="auto",
            temperature=0.7,
            max_tokens=500,
        )
        msg = response.choices[0].message

        if msg.tool_calls:
            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                    }
                    for tc in msg.tool_calls
                ],
            })
            for tc in msg.tool_calls:
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                try:
                    result = _run_assistant_tool(tc.function.name, args, user_id, sheet_id)
                except Exception as e:
                    result = {"error": str(e)}
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result, default=str),
                })

            response = _openai_client.chat.completions.create(
                model="gpt-4o-mini",
                messages=messages,
                temperature=0.7,
                max_tokens=500,
            )
            msg = response.choices[0].message

        return (msg.content or "").strip() or (
            "Aku di sini buat bantuin soal duit kamu. Mau aku cek pengeluaran minggu ini, "
            "atau mau cerita dulu lagi mikirin apa soal budget?"
        )
    except Exception:
        return (
            "Hmm aku lagi nggak bisa mikir nih. Coba kirim pengeluaran "
            "(contoh: `makan siang 25rb`) atau tanya `berapa pengeluaran gue minggu ini?`"
        )


async def handle_expense_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle any free-text message as a potential spending entry or chat."""
    user = update.effective_user
    if not is_user_allowed(user.id):
        await update.message.reply_text("Sorry, you are not authorized to use this bot.")
        return

    text = update.message.text.strip()
    if not text:
        return

    # Check if user is in the middle of editing a draft field
    draft = get_draft(user.id)
    if draft and draft.get("edit_state") == EDIT_STATE_AWAITING_VALUE:
        from handlers.receipt import handle_edit_text_reply
        consumed = await handle_edit_text_reply(update, context)
        if consumed:
            return

    sheet_id = get_user_sheet(user.id)
    if not sheet_id:
        await update.message.reply_text(
            "Kamu belum daftarin spreadsheet.\n\n"
            "Setup cepat:\n"
            "1. Buat Google Sheet baru\n"
            "2. Share ke service account (cek `/start`)\n"
            "3. Kirim: `/sheet <link atau ID>`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    try:
        parsed = parse_expense(text)
    except Exception as e:
        await update.message.reply_text(
            f"Gagal memproses pesanmu. Coba lagi ya!\n\n`{e}`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    # Not an expense → reply as spending assistant
    if not parsed["is_expense"]:
        reply = _spending_assistant_reply(
            text,
            user_id=user.id,
            sheet_id=sheet_id,
            classification_note=parsed.get("error"),
        )
        await update.message.reply_text(reply)
        return

    if parsed["amount"] <= 0:
        await update.message.reply_text(
            "Jumlah pengeluaran nggak terbaca. Pastikan ada angkanya ya!\n"
            "Contoh: `kopi 25rb` atau `lunch 50000`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    try:
        saved = append_expense(
            spreadsheet_id=sheet_id,
            expense_date=parsed["date"],
            category=parsed["category"],
            amount=parsed["amount"],
            description=parsed["description"],
            raw_input=text,
        )
    except Exception as e:
        await update.message.reply_text(
            f"Berhasil diparse, tapi gagal disimpan ke spreadsheet.\n\n`{e}`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    date_str = saved["date"]
    day_str = saved["day"]
    reply = (
        f"Tercatat! ✅\n\n"
        f"📅 *{date_str}* ({day_str})\n"
        f"🏷 {saved['category']}\n"
        f"💰 *{_format_idr(saved['amount'])}*\n"
        f"📝 {saved['description']}\n\n"
        f"_#{saved['row_num']} · Ketik /summary untuk lihat ringkasan_"
    )

    try:
        budget_line = build_budget_summary(user.id, sheet_id, expense_category=saved["category"])
        if budget_line:
            reply = reply + "\n\n" + budget_line
    except Exception:
        pass

    await update.message.reply_text(reply, parse_mode=ParseMode.MARKDOWN)
