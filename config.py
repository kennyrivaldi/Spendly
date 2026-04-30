import json
import os
from typing import List, Optional
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
GOOGLE_SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")
GOOGLE_SHEET_NAME = os.getenv("GOOGLE_SHEET_NAME", "Expenses")


def _parse_user_ids(raw: str) -> List[int]:
    return [int(x.strip()) for x in raw.split(",") if x.strip().isdigit()]


# Multi-user allowlist. Empty list = open to anyone.
# Backward-compatible: also accept legacy single ALLOWED_USER_ID.
_legacy_single = os.getenv("ALLOWED_USER_ID", "").strip()
_multi_csv = os.getenv("ALLOWED_USER_IDS", "").strip()

ALLOWED_USER_IDS: List[int] = []
if _multi_csv:
    ALLOWED_USER_IDS = _parse_user_ids(_multi_csv)
elif _legacy_single.isdigit():
    ALLOWED_USER_IDS = [int(_legacy_single)]

# When True, only ALLOWED_USER_IDS may use the bot.
# Unset: enforce iff ALLOWED_USER_IDS is non-empty (backward compatible).
# Explicit false: allow everyone even if ALLOWED_USER_IDS is set (public bot).
_raw_enforce = os.getenv("ENFORCE_ALLOWLIST", "").strip().lower()
_truthy = {"1", "true", "yes", "on"}
_falsy = {"0", "false", "no", "off"}
if _raw_enforce in _truthy:
    ENFORCE_ALLOWLIST = True
elif _raw_enforce in _falsy:
    ENFORCE_ALLOWLIST = False
else:
    ENFORCE_ALLOWLIST = bool(ALLOWED_USER_IDS)


def is_user_allowed(user_id: int) -> bool:
    """Return False only when allowlist enforcement is on and user_id is not listed."""
    if not ENFORCE_ALLOWLIST:
        return True
    return user_id in ALLOWED_USER_IDS


def get_service_account_email() -> Optional[str]:
    """Return the service account email from the credentials file, if available."""
    try:
        with open(GOOGLE_SERVICE_ACCOUNT_FILE, "r") as f:
            data = json.load(f)
        return data.get("client_email")
    except Exception:
        return None


CATEGORIES = [
    "Makanan",
    "Transport",
    "Belanja",
    "Hiburan",
    "Kesehatan",
    "Tagihan",
    "Langganan",
    "Lainnya",
]

SHEET_HEADERS = ["#", "Date", "Day", "Category", "Amount (IDR)", "Description", "Raw Input", "Logged At"]
