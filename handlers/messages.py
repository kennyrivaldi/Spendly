from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes
from telegram.constants import ParseMode
from openai import OpenAI

from config import is_user_allowed, OPENAI_API_KEY, CATEGORIES
from services.parser import parse_expense
from services.sheets import append_expense
from services.user_config import get_user_sheet
from services.draft_store import get_draft, EDIT_STATE_AWAITING_VALUE
from services.budget import build_budget_summary

_openai_client = OpenAI(api_key=OPENAI_API_KEY)


def _format_idr(amount: int) -> str:
    return f"Rp {amount:,.0f}".replace(",", ".")


def _spending_assistant_reply(text: str) -> str:
    """
    Call OpenAI with a spending-assistant persona for non-expense chat.
    Falls back to a static hint if the API fails.
    """
    categories_str = ", ".join(CATEGORIES)
    try:
        response = _openai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a friendly spending assistant. "
                        "You help users track expenses, understand spending habits, "
                        "suggest budgeting tips, and explain categories. "
                        f"Available categories: {categories_str}. "
                        "Keep replies concise (max 3 sentences). "
                        "If the user asks something completely unrelated to money or spending, "
                        "politely steer back to spending topics. "
                        "Reply in the same language the user used (Indonesian or English)."
                    ),
                },
                {"role": "user", "content": text},
            ],
            temperature=0.7,
            max_tokens=200,
        )
        return response.choices[0].message.content.strip()
    except Exception:
        return (
            "Aku adalah asisten pencatat pengeluaran. "
            "Ketik pengeluaranmu (contoh: `makan siang 25rb`) atau upload foto struk untuk mencatat."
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
        reply = _spending_assistant_reply(text)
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
