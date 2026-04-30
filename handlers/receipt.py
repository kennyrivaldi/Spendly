from __future__ import annotations

import io
from datetime import date

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
from telegram.constants import ParseMode

from config import is_user_allowed, CATEGORIES
from services.receipt_parser import parse_receipt_image
from services.draft_store import (
    save_draft,
    get_draft,
    clear_draft,
    set_edit_state,
    update_draft_field,
    EDIT_STATE_CHOOSING_FIELD,
    EDIT_STATE_AWAITING_VALUE,
)
from services.sheets import append_expense
from services.user_config import get_user_sheet
from services.budget import build_budget_summary

# Callback data constants
CB_CONFIRM = "draft:confirm"
CB_EDIT = "draft:edit"
CB_CANCEL = "draft:cancel"

# Per-field edit callbacks
EDITABLE_FIELDS = {
    "amount": "Jumlah",
    "category": "Kategori",
    "date": "Tanggal",
    "description": "Deskripsi",
}


def _format_idr(amount: int) -> str:
    return f"Rp {amount:,.0f}".replace(",", ".")


def _review_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ Confirm", callback_data=CB_CONFIRM),
            InlineKeyboardButton("✏️ Edit", callback_data=CB_EDIT),
            InlineKeyboardButton("❌ Cancel", callback_data=CB_CANCEL),
        ]
    ])


def _field_keyboard() -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(label, callback_data=f"edit_field:{key}")
        for key, label in EDITABLE_FIELDS.items()
    ]
    rows = [buttons[:2], buttons[2:], [InlineKeyboardButton("← Kembali", callback_data=CB_EDIT + ":back")]]
    return InlineKeyboardMarkup(rows)


def _category_keyboard() -> InlineKeyboardMarkup:
    buttons = [InlineKeyboardButton(c, callback_data=f"edit_cat:{c}") for c in CATEGORIES]
    rows = [buttons[i:i+3] for i in range(0, len(buttons), 3)]
    rows.append([InlineKeyboardButton("← Kembali", callback_data=CB_EDIT)])
    return InlineKeyboardMarkup(rows)


def _build_review_text(draft: dict) -> str:
    date_str = draft["date"].isoformat() if isinstance(draft["date"], date) else str(draft["date"])
    confidence = draft.get("confidence", "high")
    conf_label = {"high": "tinggi ✅", "medium": "sedang ⚠️", "low": "rendah ❌"}.get(confidence, confidence)
    merchant_line = f"🏪 *{draft['merchant']}*\n" if draft.get("merchant") else ""
    notes_line = f"\n_Catatan: {draft['notes']}_" if draft.get("notes") else ""

    source_label = "📷 Hasil scan struk" if draft.get("source") == "receipt" else "💬 Dari teks"

    return (
        f"{source_label} · Kepercayaan: {conf_label}\n\n"
        f"{merchant_line}"
        f"📅 *{date_str}*\n"
        f"🏷 {draft['category']}\n"
        f"💰 *{_format_idr(draft['amount'])}*\n"
        f"📝 {draft['description']}"
        f"{notes_line}\n\n"
        "_Review pengeluaran ini sebelum disimpan:_"
    )


# ── Photo handler ─────────────────────────────────────────────────────────


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle incoming receipt photo."""
    user = update.effective_user
    if not is_user_allowed(user.id):
        return

    sheet_id = get_user_sheet(user.id)
    if not sheet_id:
        await update.message.reply_text(
            "Kamu belum daftarin spreadsheet.\n"
            "Setup dulu pakai `/sheet <link>`.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="upload_photo")

    # Get highest-resolution version of the photo
    photo = update.message.photo[-1]
    file = await context.bot.get_file(photo.file_id)

    buf = io.BytesIO()
    await file.download_to_memory(buf)
    image_bytes = buf.getvalue()

    if len(image_bytes) > 10 * 1024 * 1024:
        await update.message.reply_text("Gambar terlalu besar (max 10 MB). Coba kompres dulu ya.")
        return

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    try:
        parsed = parse_receipt_image(image_bytes)
    except Exception as e:
        await update.message.reply_text(
            f"Gagal membaca struk. Coba foto lebih jelas ya!\n\n`{e}`",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    if not parsed["is_receipt"]:
        await update.message.reply_text(
            "Hmm, ini kelihatannya bukan foto struk. Coba upload foto struk belanja/pembayaran ya!"
        )
        return

    if parsed["amount"] <= 0:
        await update.message.reply_text(
            "Aku bisa lihat striknya tapi nggak bisa baca totalnya. "
            "Coba foto lebih dekat atau lebih terang!"
        )
        return

    save_draft(user.id, parsed, source="receipt")

    await update.message.reply_text(
        _build_review_text(parsed),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_review_keyboard(),
    )


# ── Callback query handler ────────────────────────────────────────────────


async def handle_draft_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Confirm / Edit / Cancel inline button presses."""
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id
    draft = get_draft(user_id)
    data = query.data

    if draft is None:
        await query.edit_message_text("Draft sudah kadaluarsa atau dibatalkan.")
        return

    # ── Confirm ──────────────────────────────────────────────
    if data == CB_CONFIRM:
        sheet_id = get_user_sheet(user_id)
        if not sheet_id:
            await query.edit_message_text(
                "Spreadsheet belum terdaftar. Pakai /sheet dulu.",
            )
            clear_draft(user_id)
            return

        try:
            saved = append_expense(
                spreadsheet_id=sheet_id,
                expense_date=draft["date"],
                category=draft["category"],
                amount=draft["amount"],
                description=draft["description"],
                raw_input=draft.get("raw_input") or f"[receipt] {draft['description']}",
            )
        except Exception as e:
            await query.edit_message_text(f"Gagal menyimpan ke spreadsheet.\n\n{e}")
            return

        clear_draft(user_id)
        date_str = saved["date"]
        day_str = saved["day"]
        confirm_text = (
            f"Tercatat! ✅\n\n"
            f"📅 *{date_str}* ({day_str})\n"
            f"🏷 {saved['category']}\n"
            f"💰 *{_format_idr(saved['amount'])}*\n"
            f"📝 {saved['description']}\n\n"
            f"_#{saved['row_num']} · Ketik /summary untuk lihat ringkasan_"
        )

        try:
            budget_line = build_budget_summary(user_id, sheet_id, expense_category=saved["category"])
            if budget_line:
                confirm_text = confirm_text + "\n\n" + budget_line
        except Exception:
            pass

        await query.edit_message_text(confirm_text, parse_mode=ParseMode.MARKDOWN)

    # ── Cancel ───────────────────────────────────────────────
    elif data == CB_CANCEL:
        clear_draft(user_id)
        await query.edit_message_text("Dibatalkan. Draft dihapus.")

    # ── Edit — show field chooser ─────────────────────────────
    elif data == CB_EDIT or data == CB_EDIT + ":back":
        set_edit_state(user_id, EDIT_STATE_CHOOSING_FIELD)
        await query.edit_message_text(
            _build_review_text(draft) + "\n\n*Pilih field yang mau diubah:*",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_field_keyboard(),
        )

    # ── Edit — field selected ─────────────────────────────────
    elif data.startswith("edit_field:"):
        field = data.split(":", 1)[1]
        set_edit_state(user_id, EDIT_STATE_AWAITING_VALUE, field=field)

        if field == "category":
            await query.edit_message_text(
                f"*Pilih kategori baru:*\n\n(Sekarang: {draft['category']})",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=_category_keyboard(),
            )
        else:
            field_labels = {
                "amount": "Jumlah baru (angka saja, e.g. 45000 atau 45k)",
                "date": "Tanggal baru (format YYYY-MM-DD, e.g. 2026-04-29)",
                "description": "Deskripsi baru",
            }
            hint = field_labels.get(field, f"Nilai baru untuk {field}")
            current_val = draft.get(field, "")
            if field == "amount":
                current_val = _format_idr(current_val)
            elif field == "date":
                current_val = current_val.isoformat() if isinstance(current_val, date) else str(current_val)
            await query.edit_message_text(
                f"*{hint}*\n\n(Sekarang: {current_val})\n\n_Ketik nilai baru:_",
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("← Kembali", callback_data=CB_EDIT)
                ]]),
            )

    # ── Edit — category chosen via inline button ──────────────
    elif data.startswith("edit_cat:"):
        new_cat = data.split(":", 1)[1]
        update_draft_field(user_id, "category", new_cat)
        set_edit_state(user_id, None)
        draft = get_draft(user_id)
        await query.edit_message_text(
            _build_review_text(draft),
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=_review_keyboard(),
        )


async def handle_edit_text_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle text typed by user during an active field-edit session."""
    user_id = update.effective_user.id
    draft = get_draft(user_id)

    if draft is None or draft.get("edit_state") != EDIT_STATE_AWAITING_VALUE:
        return False  # signal: not consumed

    field = draft.get("edit_field")
    raw_text = update.message.text.strip()

    # Parse and validate the new value
    new_value, error = _parse_field_value(field, raw_text)
    if error:
        await update.message.reply_text(
            f"Nilai tidak valid: {error}\nCoba lagi:",
            parse_mode=ParseMode.MARKDOWN,
        )
        return True

    update_draft_field(user_id, field, new_value)
    set_edit_state(user_id, None)
    draft = get_draft(user_id)

    await update.message.reply_text(
        _build_review_text(draft),
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=_review_keyboard(),
    )
    return True


def _parse_field_value(field: str, raw: str):
    """Parse and validate a field value. Returns (value, error_msg)."""
    if field == "amount":
        raw_clean = raw.lower().replace(",", "").replace(".", "")
        multiplier = 1
        for suffix, mult in [("juta", 1_000_000), ("jt", 1_000_000), ("ribu", 1_000), ("rb", 1_000), ("k", 1_000)]:
            if raw_clean.endswith(suffix):
                raw_clean = raw_clean[:-len(suffix)]
                multiplier = mult
                break
        try:
            return int(float(raw_clean) * multiplier), None
        except ValueError:
            return None, "Jumlah harus berupa angka (e.g. 45000, 45k, 45rb)"

    if field == "date":
        try:
            return date.fromisoformat(raw), None
        except ValueError:
            return None, "Format tanggal harus YYYY-MM-DD (e.g. 2026-04-29)"

    if field == "description":
        if not raw:
            return None, "Deskripsi tidak boleh kosong"
        return raw, None

    return raw, None
