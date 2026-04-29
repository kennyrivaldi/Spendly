from __future__ import annotations

from datetime import date
from telegram import Update
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from config import ALLOWED_USER_IDS, CATEGORIES, get_service_account_email
from services.sheets import (
    get_last_expenses,
    delete_last_expense,
    get_monthly_summary,
    validate_sheet_access,
    apply_advanced_template,
)
from services.user_config import (
    set_user_sheet,
    get_user_sheet,
    normalize_sheet_id,
    mask_sheet_id,
)


def _format_idr(amount: int) -> str:
    return f"Rp {amount:,.0f}".replace(",", ".")


def _is_allowed(user_id: int) -> bool:
    if not ALLOWED_USER_IDS:
        return True
    return user_id in ALLOWED_USER_IDS


async def _require_sheet(update: Update) -> str | None:
    """
    Return the user's configured sheet ID, or None after replying with setup hint.
    """
    user_id = update.effective_user.id
    sheet_id = get_user_sheet(user_id)
    if not sheet_id:
        await update.message.reply_text(
            "Kamu belum daftarin spreadsheet kamu.\n\n"
            "Setup cepat:\n"
            "1. Buat Google Sheet baru\n"
            "2. Share ke service account (cek `/start`)\n"
            "3. Kirim: `/sheet <link atau ID spreadsheet>`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return None
    return sheet_id


# ── /start ──────────────────────────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return

    first_name = update.effective_user.first_name or "there"
    sa_email = get_service_account_email() or "(service account email tidak ditemukan)"
    user_id = update.effective_user.id
    current_sheet = get_user_sheet(user_id)

    setup_block = (
        "*Setup awal (sekali aja):*\n"
        "1. Buat Google Sheet baru di [sheets.new](https://sheets.new)\n"
        f"2. Share sheet itu ke email berikut sebagai *Editor*:\n   `{sa_email}`\n"
        "3. Kirim ke aku: `/sheet <link atau ID spreadsheet>`\n\n"
    ) if not current_sheet else (
        f"*Spreadsheet kamu:* `{mask_sheet_id(current_sheet)}` ✅\n"
        "Ganti dengan: `/sheet <link>` kapan aja.\n\n"
    )

    text = (
        f"Halo, *{first_name}!* 👋\n\n"
        "Aku adalah bot pencatat pengeluaran. "
        "Ketik pengeluaranmu dalam bahasa apa aja — aku catat ke Google Sheet kamu sendiri.\n\n"
        f"{setup_block}"
        "*Contoh input:*\n"
        "• `makan siang di warteg 15rb`\n"
        "• `grab home 45k`\n"
        "• `groceries kemarin 120k`\n\n"
        "*Perintah:*\n"
        "/sheet — Daftarin/ganti spreadsheet kamu\n"
        "/mysheet — Lihat spreadsheet aktif kamu\n"
        "/summary — Ringkasan bulan ini\n"
        "/last — 5 pengeluaran terakhir\n"
        "/delete — Hapus pengeluaran terakhir\n"
        "/categories — Daftar kategori\n"
        "/help — Bantuan"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)


# ── /help ───────────────────────────────────────────────────────────────────

async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return

    text = (
        "*Cara pakai:*\n\n"
        "Ketik pengeluaranmu secara bebas, contoh:\n"
        "• `kopi 25rb`\n"
        "• `lunch with team 150k`\n"
        "• `bensin kemarin 80000`\n\n"
        "Bot otomatis mendeteksi jumlah, kategori, tanggal, dan deskripsi.\n\n"
        "*Perintah:*\n"
        "/sheet `<link>` — Daftarin/ganti spreadsheet kamu\n"
        "/mysheet — Lihat spreadsheet aktif\n"
        "/summary — Ringkasan bulan ini\n"
        "/last `[n]` — n pengeluaran terakhir\n"
        "/delete — Hapus entri terakhir\n"
        "/categories — Daftar kategori"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


# ── /sheet ──────────────────────────────────────────────────────────────────

async def cmd_sheet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return

    if not context.args:
        sa_email = get_service_account_email() or "(service account)"
        await update.message.reply_text(
            "Cara daftarin spreadsheet:\n\n"
            "1. Buat Google Sheet baru\n"
            f"2. Share ke `{sa_email}` sebagai Editor\n"
            "3. Kirim: `/sheet <link atau ID>`\n\n"
            "Contoh:\n"
            "`/sheet https://docs.google.com/spreadsheets/d/abc123/edit`\n"
            "atau\n"
            "`/sheet abc123`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    raw_input = " ".join(context.args).strip()
    sheet_id = normalize_sheet_id(raw_input)
    if not sheet_id:
        await update.message.reply_text(
            "Format spreadsheet ID/link kurang tepat. Pastikan kamu paste link Google Sheet atau ID-nya."
        )
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    ok, err = validate_sheet_access(sheet_id)
    if not ok:
        await update.message.reply_text(
            f"Gagal akses spreadsheet.\n\n_{err}_",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    try:
        apply_advanced_template(sheet_id)
    except Exception as e:
        await update.message.reply_text(
            f"Spreadsheet bisa diakses tapi gagal apply template.\n\n`{e}`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    set_user_sheet(update.effective_user.id, sheet_id)

    await update.message.reply_text(
        f"Spreadsheet kamu udah didaftarin! ✅\n\n"
        f"ID: `{mask_sheet_id(sheet_id)}`\n"
        f"Tab `Expenses` & `Dashboard` udah disiapin sama charts juga.\n\n"
        f"Sekarang coba kirim: `makan siang 25rb`",
        parse_mode=ParseMode.MARKDOWN,
    )


# ── /mysheet ────────────────────────────────────────────────────────────────

async def cmd_mysheet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return

    sheet_id = get_user_sheet(update.effective_user.id)
    if not sheet_id:
        await update.message.reply_text(
            "Belum ada spreadsheet aktif. Daftarin pakai `/sheet <link>`.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"
    await update.message.reply_text(
        f"Spreadsheet aktif kamu:\n\n"
        f"ID: `{mask_sheet_id(sheet_id)}`\n"
        f"[Buka di Google Sheets]({url})",
        parse_mode=ParseMode.MARKDOWN,
        disable_web_page_preview=True,
    )


# ── /categories ─────────────────────────────────────────────────────────────

async def cmd_categories(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return

    lines = "\n".join(f"• {c}" for c in CATEGORIES)
    await update.message.reply_text(
        f"*Kategori yang tersedia:*\n\n{lines}",
        parse_mode=ParseMode.MARKDOWN,
    )


# ── /last ───────────────────────────────────────────────────────────────────

async def cmd_last(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return

    sheet_id = await _require_sheet(update)
    if not sheet_id:
        return

    n = 5
    if context.args:
        try:
            n = max(1, min(int(context.args[0]), 20))
        except ValueError:
            pass

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    try:
        expenses = get_last_expenses(sheet_id, n)
    except Exception as e:
        await update.message.reply_text(f"Gagal mengambil data.\n\n`{e}`", parse_mode=ParseMode.MARKDOWN)
        return

    if not expenses:
        await update.message.reply_text("Belum ada pengeluaran yang tercatat.")
        return

    lines = [f"*{n} Pengeluaran Terakhir:*\n"]
    for e in expenses:
        lines.append(
            f"#{e['row_num']} · {e['date']} · {e['category']}\n"
            f"   *{_format_idr(e['amount'])}* — {e['description']}"
        )
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)


# ── /delete ─────────────────────────────────────────────────────────────────

async def cmd_delete(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return

    sheet_id = await _require_sheet(update)
    if not sheet_id:
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    try:
        deleted = delete_last_expense(sheet_id)
    except Exception as e:
        await update.message.reply_text(f"Gagal menghapus data.\n\n`{e}`", parse_mode=ParseMode.MARKDOWN)
        return

    if deleted is None:
        await update.message.reply_text("Tidak ada pengeluaran yang bisa dihapus.")
        return

    await update.message.reply_text(
        f"Dihapus! 🗑\n\n"
        f"#{deleted['row_num']} · {deleted['date']} · {deleted['category']}\n"
        f"*{_format_idr(deleted['amount'])}* — {deleted['description']}",
        parse_mode=ParseMode.MARKDOWN,
    )


# ── /summary ────────────────────────────────────────────────────────────────

async def cmd_summary(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update.effective_user.id):
        return

    sheet_id = await _require_sheet(update)
    if not sheet_id:
        return

    today = date.today()
    year, month = today.year, today.month

    if len(context.args) == 2:
        try:
            month = int(context.args[0])
            year = int(context.args[1])
        except ValueError:
            pass
    elif len(context.args) == 1:
        try:
            month = int(context.args[0])
        except ValueError:
            pass

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    try:
        summary = get_monthly_summary(sheet_id, year=year, month=month)
    except Exception as e:
        await update.message.reply_text(f"Gagal mengambil ringkasan.\n\n`{e}`", parse_mode=ParseMode.MARKDOWN)
        return

    if summary["count"] == 0:
        await update.message.reply_text(
            f"Tidak ada pengeluaran yang tercatat untuk *{summary['month_label']}*.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    by_cat = summary["by_category"]
    sorted_cats = sorted(by_cat.items(), key=lambda x: x[1], reverse=True)

    cat_lines = "\n".join(
        f"  {cat}: *{_format_idr(amt)}*" for cat, amt in sorted_cats
    )

    text = (
        f"*Ringkasan {summary['month_label']}*\n\n"
        f"{cat_lines}\n\n"
        f"───────────────\n"
        f"Total: *{_format_idr(summary['total'])}*\n"
        f"_{summary['count']} transaksi_"
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
