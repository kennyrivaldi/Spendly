from __future__ import annotations

import logging
from telegram import Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from config import TELEGRAM_BOT_TOKEN
from handlers.commands import (
    cmd_start,
    cmd_help,
    cmd_summary,
    cmd_last,
    cmd_delete,
    cmd_categories,
    cmd_sheet,
    cmd_mysheet,
    cmd_budget,
    cmd_sync,
)
from handlers.messages import handle_expense_message
from handlers.receipt import handle_photo, handle_draft_callback
from services.user_config import init_db

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


def main() -> None:
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set. Check your .env file.")

    init_db()
    logger.info("User config DB initialized.")

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()

    # Command handlers
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("sheet", cmd_sheet))
    app.add_handler(CommandHandler("mysheet", cmd_mysheet))
    app.add_handler(CommandHandler("summary", cmd_summary))
    app.add_handler(CommandHandler("last", cmd_last))
    app.add_handler(CommandHandler("delete", cmd_delete))
    app.add_handler(CommandHandler("categories", cmd_categories))
    app.add_handler(CommandHandler("budget", cmd_budget))
    app.add_handler(CommandHandler("sync", cmd_sync))

    # Receipt photo handler
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))

    # Inline keyboard callback handler (Confirm / Edit / Cancel + field callbacks)
    app.add_handler(CallbackQueryHandler(handle_draft_callback))

    # Free-text message handler (expense logging + AI chat guardrail)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_expense_message))

    logger.info("Bot is running. Press Ctrl+C to stop.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
