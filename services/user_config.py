from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).resolve().parent.parent / "user_config.db"

_SHEET_URL_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")
_SHEET_ID_RE = re.compile(r"^[a-zA-Z0-9-_]{20,}$")


def init_db() -> None:
    """Create the user_sheet_configs table if it doesn't exist."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_sheet_configs (
                user_id INTEGER PRIMARY KEY,
                spreadsheet_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def normalize_sheet_id(raw: str) -> Optional[str]:
    """
    Accept either a full Google Sheets URL or a raw spreadsheet ID.
    Returns the bare ID, or None if it doesn't look like a valid ID/URL.
    """
    if not raw:
        return None
    raw = raw.strip()

    url_match = _SHEET_URL_RE.search(raw)
    if url_match:
        return url_match.group(1)

    if _SHEET_ID_RE.match(raw):
        return raw

    return None


def set_user_sheet(user_id: int, spreadsheet_id: str) -> None:
    """Insert or update the sheet mapping for a user."""
    now = datetime.now().isoformat(timespec="seconds")
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO user_sheet_configs (user_id, spreadsheet_id, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                spreadsheet_id = excluded.spreadsheet_id,
                updated_at = excluded.updated_at
            """,
            (user_id, spreadsheet_id, now, now),
        )
        conn.commit()


def get_user_sheet(user_id: int) -> Optional[str]:
    """Return the configured sheet ID for the user, or None if unset."""
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT spreadsheet_id FROM user_sheet_configs WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    return row[0] if row else None


def mask_sheet_id(spreadsheet_id: str) -> str:
    """Mask the middle of a sheet ID for display."""
    if len(spreadsheet_id) <= 10:
        return spreadsheet_id
    return f"{spreadsheet_id[:6]}...{spreadsheet_id[-4:]}"
