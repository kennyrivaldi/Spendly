from __future__ import annotations

from datetime import date
from telegram import Update
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from config import is_user_allowed, CATEGORIES, get_service_account_email
from services.sheets import (
    get_last_expenses,
    delete_last_expense,
    get_daily_summary,
    get_monthly_summary,
    validate_sheet_access,
    apply_advanced_template,
    update_category_dropdown,
    update_budget_on_dashboard,
)
from services.user_config import (
    set_user_sheet,
    get_user_sheet,
    normalize_sheet_id,
    mask_sheet_id,
    set_budget,
    get_all_budgets,
    delete_budget,
    OVERALL_BUDGET_KEY,
)
from services.budget import build_full_budget_status


def _format_idr(amount: int) -> str:
    return f"Rp {amount:,.0f}".replace(",", ".")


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
    if not is_user_allowed(update.effective_user.id):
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
        "Ketik pengeluaranmu dalam bahasa apa aja, atau *upload foto struk* — aku catat ke Google Sheet kamu sendiri.\n\n"
        f"{setup_block}"
        "*Contoh input:*\n"
        "• `makan siang di warteg 15rb`\n"
        "• `grab home 45k`\n"
        "• `groceries kemarin 120k`\n"
        "• 📷 Foto struk — aku scan otomatis\n\n"
        "*Tanya juga:* `berapa pengeluaran gue minggu ini?` atau `kategori paling boros bulan ini?`\n\n"
        "*Perintah:*\n"
        "/sheet — Daftarin/ganti spreadsheet kamu\n"
        "/mysheet — Lihat spreadsheet aktif kamu\n"
        "/summary — Ringkasan bulan ini · `/summary today` untuk hari ini\n"
        "/last — 5 pengeluaran terakhir\n"
        "/delete — Hapus pengeluaran terakhir\n"
        "/budget — Set & lihat budget bulanan\n"
        "/categories — Daftar kategori\n"
        "/sync — Perbarui dropdown kategori di spreadsheet\n"
        "/help — Bantuan\n\n"
        "Punya pertanyaan? Hubungi @kennyrivaldi."
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)


# ── /help ───────────────────────────────────────────────────────────────────

async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_user_allowed(update.effective_user.id):
        return

    text = (
        "*Cara pakai:*\n\n"
        "Ketik pengeluaranmu secara bebas, contoh:\n"
        "• `kopi 25rb`\n"
        "• `lunch with team 150k`\n"
        "• `bensin kemarin 80000`\n\n"
        "Bot otomatis mendeteksi jumlah, kategori, tanggal, dan deskripsi.\n\n"
        "*Tanya finansial:* `berapa pengeluaran gue minggu ini?`, `kategori paling boros bulan ini?`, `tips hemat dong`.\n\n"
        "*Perintah:*\n"
        "/sheet `<link>` — Daftarin/ganti spreadsheet kamu\n"
        "/mysheet — Lihat spreadsheet aktif\n"
        "/summary — Ringkasan bulan ini\n"
        "/summary today — Ringkasan pengeluaran hari ini\n"
        "/last `[n]` — n pengeluaran terakhir\n"
        "/delete — Hapus entri terakhir\n"
        "/categories — Daftar kategori\n\n"
        "*Budget:*\n"
        "/budget — Lihat status budget bulan ini\n"
        "/budget set `2000000` — Set budget total bulanan\n"
        "/budget set `makanan 500000` — Set budget per kategori\n"
        "/budget clear — Hapus semua budget\n"
        "/budget clear `makanan` — Hapus budget kategori\n\n"
        "*Lainnya:*\n"
        "/sync — Perbarui dropdown kategori di spreadsheet\n\n"
        "Punya pertanyaan? Hubungi @kennyrivaldi."
    )
    await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)


# ── /sheet ──────────────────────────────────────────────────────────────────

async def cmd_sheet(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_user_allowed(update.effective_user.id):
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
    if not is_user_allowed(update.effective_user.id):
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
    if not is_user_allowed(update.effective_user.id):
        return

    lines = "\n".join(f"• {c}" for c in CATEGORIES)
    await update.message.reply_text(
        f"*Kategori yang tersedia:*\n\n{lines}",
        parse_mode=ParseMode.MARKDOWN,
    )


# ── /last ───────────────────────────────────────────────────────────────────

async def cmd_last(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_user_allowed(update.effective_user.id):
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
    if not is_user_allowed(update.effective_user.id):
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
    if not is_user_allowed(update.effective_user.id):
        return

    sheet_id = await _require_sheet(update)
    if not sheet_id:
        return

    today = date.today()

    # /summary today — daily breakdown
    if context.args and context.args[0].lower() == "today":
        await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")
        try:
            summary = get_daily_summary(sheet_id)
        except Exception as e:
            await update.message.reply_text(f"Gagal mengambil ringkasan.\n\n`{e}`", parse_mode=ParseMode.MARKDOWN)
            return

        if summary["count"] == 0:
            await update.message.reply_text(
                f"Belum ada pengeluaran yang tercatat hari ini ({summary['date_str']})."
            )
            return

        by_cat = summary["by_category"]
        sorted_cats = sorted(by_cat.items(), key=lambda x: x[1], reverse=True)
        cat_lines = "\n".join(f"  {cat}: *{_format_idr(amt)}*" for cat, amt in sorted_cats)

        text = (
            f"*Pengeluaran Hari Ini — {summary['date_label']}*\n\n"
            f"{cat_lines}\n\n"
            f"───────────────\n"
            f"Total: *{_format_idr(summary['total'])}*\n"
            f"_{summary['count']} transaksi_"
        )
        await update.message.reply_text(text, parse_mode=ParseMode.MARKDOWN)
        return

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


# ── /budget ──────────────────────────────────────────────────────────────────

def _parse_amount_arg(raw: str) -> int | None:
    """Parse a human-friendly amount string into an integer IDR value."""
    s = raw.lower().replace(",", "").replace(".", "")
    multiplier = 1
    for suffix, mult in [
        ("juta", 1_000_000), ("jt", 1_000_000),
        ("ribu", 1_000), ("rb", 1_000), ("k", 1_000),
    ]:
        if s.endswith(suffix):
            s = s[: -len(suffix)]
            multiplier = mult
            break
    try:
        return int(float(s) * multiplier)
    except ValueError:
        return None


def _match_category(raw: str) -> str | None:
    """Case-insensitive match of user input against the CATEGORIES list."""
    lower = raw.strip().lower()
    for cat in CATEGORIES:
        if cat.lower() == lower:
            return cat
    return None


async def cmd_budget(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_user_allowed(update.effective_user.id):
        return

    user_id = update.effective_user.id
    args = context.args or []

    # ── /budget (no args) — show current status ──────────────────────────────
    if not args:
        sheet_id = await _require_sheet(update)
        if not sheet_id:
            return

        budgets = get_all_budgets(user_id)
        if not budgets:
            await update.message.reply_text(
                "Kamu belum set budget.\n\n"
                "Cara set budget:\n"
                "• `/budget set 2000000` — budget total Rp 2.000.000\n"
                "• `/budget set makanan 500000` — budget per kategori",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")
        try:
            status = build_full_budget_status(user_id, sheet_id)
        except Exception as e:
            await update.message.reply_text(
                f"Gagal mengambil data budget.\n\n`{e}`",
                parse_mode=ParseMode.MARKDOWN,
            )
            return

        await update.message.reply_text(status or "Belum ada data bulan ini.", parse_mode=ParseMode.MARKDOWN)
        return

    subcommand = args[0].lower()

    def _sync_budget_to_sheet() -> None:
        """Push current budget values to the Dashboard tab (best-effort)."""
        sid = get_user_sheet(user_id)
        if not sid:
            return
        try:
            update_budget_on_dashboard(sid, get_all_budgets(user_id))
        except Exception:
            pass

    # ── /budget set <amount> or /budget set <category> <amount> ──────────────
    if subcommand == "set":
        if len(args) == 2:
            # /budget set 2000000
            amount = _parse_amount_arg(args[1])
            if amount is None or amount <= 0:
                await update.message.reply_text(
                    "Format jumlah tidak valid. Contoh: `/budget set 2000000` atau `/budget set 2jt`",
                    parse_mode=ParseMode.MARKDOWN,
                )
                return
            set_budget(user_id, amount, OVERALL_BUDGET_KEY)
            _sync_budget_to_sheet()
            await update.message.reply_text(
                f"Budget bulanan kamu diset ke *{_format_idr(amount)}* ✅\n\n"
                "_Budget otomatis reset setiap awal bulan._",
                parse_mode=ParseMode.MARKDOWN,
            )

        elif len(args) == 3:
            # /budget set makanan 500000
            cat = _match_category(args[1])
            if cat is None:
                cat_list = ", ".join(CATEGORIES)
                await update.message.reply_text(
                    f"Kategori tidak dikenal: `{args[1]}`\n\nKategori yang tersedia: {cat_list}",
                    parse_mode=ParseMode.MARKDOWN,
                )
                return
            amount = _parse_amount_arg(args[2])
            if amount is None or amount <= 0:
                await update.message.reply_text(
                    "Format jumlah tidak valid. Contoh: `/budget set makanan 500000`",
                    parse_mode=ParseMode.MARKDOWN,
                )
                return
            set_budget(user_id, amount, cat)
            _sync_budget_to_sheet()
            await update.message.reply_text(
                f"Budget *{cat}* diset ke *{_format_idr(amount)}* ✅",
                parse_mode=ParseMode.MARKDOWN,
            )

        else:
            await update.message.reply_text(
                "Cara pakai:\n"
                "• `/budget set 2000000` — set budget total\n"
                "• `/budget set makanan 500000` — set budget per kategori",
                parse_mode=ParseMode.MARKDOWN,
            )
        return

    # ── /budget clear or /budget clear <category> ────────────────────────────
    if subcommand == "clear":
        if len(args) == 1:
            deleted = delete_budget(user_id, category=None)
            if deleted == 0:
                await update.message.reply_text("Tidak ada budget yang perlu dihapus.")
            else:
                _sync_budget_to_sheet()
                await update.message.reply_text("Semua budget dihapus. ✅")

        elif len(args) == 2:
            target = args[1].lower()
            if target == "total":
                key = OVERALL_BUDGET_KEY
                label = "Budget total"
            else:
                cat = _match_category(args[1])
                if cat is None:
                    cat_list = ", ".join(CATEGORIES)
                    await update.message.reply_text(
                        f"Kategori tidak dikenal: `{args[1]}`\n\nKategori: {cat_list}",
                        parse_mode=ParseMode.MARKDOWN,
                    )
                    return
                key = cat
                label = f"Budget {cat}"
            deleted = delete_budget(user_id, category=key)
            if deleted == 0:
                await update.message.reply_text(f"{label} tidak ditemukan.")
            else:
                _sync_budget_to_sheet()
                await update.message.reply_text(f"{label} dihapus. ✅")
        else:
            await update.message.reply_text(
                "Cara pakai:\n"
                "• `/budget clear` — hapus semua budget\n"
                "• `/budget clear makanan` — hapus budget kategori",
                parse_mode=ParseMode.MARKDOWN,
            )
        return

    # ── Unknown subcommand ────────────────────────────────────────────────────
    await update.message.reply_text(
        "*Perintah /budget:*\n\n"
        "• `/budget` — lihat status budget bulan ini\n"
        "• `/budget set 2000000` — set budget total Rp 2.000.000\n"
        "• `/budget set makanan 500000` — set budget per kategori\n"
        "• `/budget clear` — hapus semua budget\n"
        "• `/budget clear makanan` — hapus budget kategori",
        parse_mode=ParseMode.MARKDOWN,
    )


# ── /sync ────────────────────────────────────────────────────────────────────

async def cmd_sync(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Update the category dropdown on the user's sheet without touching any data."""
    if not is_user_allowed(update.effective_user.id):
        return

    sheet_id = await _require_sheet(update)
    if not sheet_id:
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    try:
        update_category_dropdown(sheet_id)
    except Exception as e:
        await update.message.reply_text(
            f"Gagal update dropdown.\n\n`{e}`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    categories_str = " · ".join(f"`{c}`" for c in CATEGORIES)
    await update.message.reply_text(
        f"Dropdown kategori di spreadsheet kamu udah diperbarui! ✅\n\n"
        f"Kategori sekarang: {categories_str}",
        parse_mode=ParseMode.MARKDOWN,
    )
