from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

DB_PATH = Path(__file__).resolve().parent.parent / "user_config.db"

_SHEET_URL_RE = re.compile(r"/spreadsheets/d/([a-zA-Z0-9-_]+)")
_SHEET_ID_RE = re.compile(r"^[a-zA-Z0-9-_]{20,}$")

OVERALL_BUDGET_KEY = "__overall__"


def init_db() -> None:
    """Create required tables if they don't exist."""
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
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_budgets (
                user_id  INTEGER NOT NULL,
                category TEXT NOT NULL DEFAULT '__overall__',
                amount   INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (user_id, category)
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


# ── Budget CRUD ──────────────────────────────────────────────────────────────

def set_budget(user_id: int, amount: int, category: str = OVERALL_BUDGET_KEY) -> None:
    """Insert or update a budget for the user. Use OVERALL_BUDGET_KEY for total budget."""
    now = datetime.now().isoformat(timespec="seconds")
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            INSERT INTO user_budgets (user_id, category, amount, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, category) DO UPDATE SET
                amount = excluded.amount,
                updated_at = excluded.updated_at
            """,
            (user_id, category, amount, now),
        )
        conn.commit()


def get_budget(user_id: int, category: str = OVERALL_BUDGET_KEY) -> Optional[int]:
    """Return the budget amount for the given user and category, or None if not set."""
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT amount FROM user_budgets WHERE user_id = ? AND category = ?",
            (user_id, category),
        ).fetchone()
    return row[0] if row else None


def get_all_budgets(user_id: int) -> Dict[str, int]:
    """Return all budgets for the user as {category: amount}."""
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            "SELECT category, amount FROM user_budgets WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    return {row[0]: row[1] for row in rows}


def delete_budget(user_id: int, category: Optional[str] = None) -> int:
    """
    Delete a budget for the user.
    If category is None, deletes all budgets for the user.
    Returns the number of rows deleted.
    """
    with sqlite3.connect(DB_PATH) as conn:
        if category is None:
            cur = conn.execute(
                "DELETE FROM user_budgets WHERE user_id = ?",
                (user_id,),
            )
        else:
            cur = conn.execute(
                "DELETE FROM user_budgets WHERE user_id = ? AND category = ?",
                (user_id, category),
            )
        conn.commit()
        return cur.rowcount
