from __future__ import annotations

import time
from datetime import date
from typing import Optional

# Draft TTL: 10 minutes before auto-expiry
DRAFT_TTL_SECONDS = 600

# Editing states
EDIT_STATE_NONE = None
EDIT_STATE_CHOOSING_FIELD = "choosing_field"
EDIT_STATE_AWAITING_VALUE = "awaiting_value"

# In-memory store: user_id -> draft dict
_drafts: dict[int, dict] = {}


def save_draft(user_id: int, draft: dict, source: str = "text") -> None:
    """
    Store a pending expense draft for a user.
    source: 'text' or 'receipt'
    draft must contain: date (date obj), amount (int), category (str), description (str)
    """
    _drafts[user_id] = {
        "date": draft["date"],
        "amount": draft["amount"],
        "category": draft["category"],
        "description": draft["description"],
        "merchant": draft.get("merchant"),
        "source": source,
        "raw_input": draft.get("raw_input", ""),
        "confidence": draft.get("confidence", "high"),
        "notes": draft.get("notes"),
        "edit_state": EDIT_STATE_NONE,
        "edit_field": None,
        "created_at": time.time(),
    }


def get_draft(user_id: int) -> Optional[dict]:
    """Return the pending draft for the user, or None if absent/expired."""
    draft = _drafts.get(user_id)
    if draft is None:
        return None
    if time.time() - draft["created_at"] > DRAFT_TTL_SECONDS:
        del _drafts[user_id]
        return None
    return draft


def update_draft_field(user_id: int, field: str, value) -> bool:
    """Update a single field in the draft. Returns False if no draft exists."""
    draft = get_draft(user_id)
    if draft is None:
        return False
    draft[field] = value
    return True


def set_edit_state(user_id: int, state: Optional[str], field: Optional[str] = None) -> None:
    """Set the current edit state for the user's draft."""
    draft = get_draft(user_id)
    if draft:
        draft["edit_state"] = state
        draft["edit_field"] = field


def clear_draft(user_id: int) -> None:
    """Remove the pending draft for a user."""
    _drafts.pop(user_id, None)


def has_draft(user_id: int) -> bool:
    return get_draft(user_id) is not None


def cleanup_expired() -> int:
    """Remove all expired drafts. Returns number of drafts removed."""
    now = time.time()
    expired = [uid for uid, d in _drafts.items() if now - d["created_at"] > DRAFT_TTL_SECONDS]
    for uid in expired:
        del _drafts[uid]
    return len(expired)
