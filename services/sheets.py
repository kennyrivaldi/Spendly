from __future__ import annotations

import gspread
from google.oauth2.service_account import Credentials
from datetime import datetime, date, timedelta
from collections import defaultdict
from typing import Optional, List, Dict
from gspread.exceptions import APIError, SpreadsheetNotFound

from config import (
    GOOGLE_SERVICE_ACCOUNT_FILE,
    GOOGLE_SHEET_NAME,
    SHEET_HEADERS,
    CATEGORIES,
)

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

DASHBOARD_TAB_NAME = "Dashboard"


def _get_client() -> gspread.Client:
    creds = Credentials.from_service_account_file(GOOGLE_SERVICE_ACCOUNT_FILE, scopes=SCOPES)
    return gspread.authorize(creds)


def _get_spreadsheet(spreadsheet_id: str) -> gspread.Spreadsheet:
    return _get_client().open_by_key(spreadsheet_id)


def _get_worksheet(spreadsheet_id: str) -> gspread.Worksheet:
    spreadsheet = _get_spreadsheet(spreadsheet_id)
    try:
        worksheet = spreadsheet.worksheet(GOOGLE_SHEET_NAME)
    except gspread.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(title=GOOGLE_SHEET_NAME, rows=1000, cols=len(SHEET_HEADERS))
        worksheet.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")
    return worksheet


def _ensure_header(worksheet: gspread.Worksheet) -> None:
    """Add header row if the sheet is empty."""
    if worksheet.row_count == 0 or not worksheet.row_values(1):
        worksheet.append_row(SHEET_HEADERS, value_input_option="USER_ENTERED")


def _get_all_rows(worksheet: gspread.Worksheet) -> list:
    """Get all rows where numeric cols are unformatted (int) but dates stay as strings."""
    return worksheet.get_all_values(
        value_render_option="UNFORMATTED_VALUE",
        date_time_render_option="FORMATTED_STRING",
    )


def _get_data_rows(worksheet: gspread.Worksheet) -> list:
    """Get data rows (skipping header), with raw numeric values and string dates."""
    return [r for r in _get_all_rows(worksheet) if r and str(r[0]).isdigit()]


def _to_int(value) -> int:
    """Best-effort coercion of a cell value to integer IDR amount."""
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip()
    digits = "".join(ch for ch in s if ch.isdigit())
    return int(digits) if digits else 0


def _next_row_number(worksheet: gspread.Worksheet) -> int:
    """Return the next sequential expense number (ignoring header row)."""
    return len(_get_data_rows(worksheet)) + 1


# ── Validation ──────────────────────────────────────────────────────────────

def validate_sheet_access(spreadsheet_id: str) -> tuple[bool, str]:
    """
    Verify the service account can open the given spreadsheet.
    Returns (ok, message). Message is a human-readable error if not ok.
    """
    try:
        _get_spreadsheet(spreadsheet_id)
        return True, ""
    except SpreadsheetNotFound:
        return False, "Spreadsheet tidak ditemukan. Pastikan ID-nya benar."
    except APIError as e:
        msg = str(e)
        if "PERMISSION_DENIED" in msg or "does not have permission" in msg.lower():
            return False, "Bot belum punya akses. Share spreadsheet ke service account dengan role Editor."
        return False, f"Gagal akses spreadsheet: {msg}"
    except Exception as e:
        return False, f"Error: {e}"


# ── Expense CRUD ────────────────────────────────────────────────────────────

def append_expense(
    spreadsheet_id: str,
    expense_date: date,
    category: str,
    amount: int,
    description: str,
    raw_input: str,
) -> dict:
    """Append a new expense row. Returns a dict with the appended data."""
    worksheet = _get_worksheet(spreadsheet_id)
    _ensure_header(worksheet)

    row_num = _next_row_number(worksheet)
    day_name = expense_date.strftime("%A")
    date_str = expense_date.strftime("%Y-%m-%d")
    logged_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    row = [row_num, date_str, day_name, category, amount, description, raw_input, logged_at]
    worksheet.append_row(row, value_input_option="USER_ENTERED")

    return {
        "row_num": row_num,
        "date": date_str,
        "day": day_name,
        "category": category,
        "amount": amount,
        "description": description,
    }


def get_last_expenses(spreadsheet_id: str, n: int = 5) -> List[Dict]:
    """Return the last n expense rows as a list of dicts."""
    worksheet = _get_worksheet(spreadsheet_id)
    data_rows = _get_data_rows(worksheet)
    recent = data_rows[-n:] if len(data_rows) >= n else data_rows

    result = []
    for row in reversed(recent):
        result.append({
            "row_num": row[0],
            "date": str(row[1]) if len(row) > 1 else "",
            "day": str(row[2]) if len(row) > 2 else "",
            "category": str(row[3]) if len(row) > 3 else "",
            "amount": _to_int(row[4]) if len(row) > 4 else 0,
            "description": str(row[5]) if len(row) > 5 else "",
        })
    return result


def delete_last_expense(spreadsheet_id: str) -> Optional[dict]:
    """Delete the most recent expense row. Returns deleted row data or None."""
    worksheet = _get_worksheet(spreadsheet_id)
    all_values = _get_all_rows(worksheet)

    last_row_idx = None
    for i, row in enumerate(all_values):
        if row and str(row[0]).isdigit():
            last_row_idx = i + 1

    if last_row_idx is None:
        return None

    deleted_row = all_values[last_row_idx - 1]
    worksheet.delete_rows(last_row_idx)

    return {
        "row_num": deleted_row[0],
        "date": str(deleted_row[1]) if len(deleted_row) > 1 else "",
        "category": str(deleted_row[3]) if len(deleted_row) > 3 else "",
        "amount": _to_int(deleted_row[4]) if len(deleted_row) > 4 else 0,
        "description": str(deleted_row[5]) if len(deleted_row) > 5 else "",
    }


def get_daily_summary(
    spreadsheet_id: str,
    target_date: Optional[date] = None,
) -> dict:
    """Return spending summary for a specific day (defaults to today)."""
    if target_date is None:
        target_date = date.today()
    date_str = target_date.strftime("%Y-%m-%d")
    date_label = target_date.strftime("%A, %d %B %Y")

    worksheet = _get_worksheet(spreadsheet_id)
    data_rows = _get_data_rows(worksheet)

    total = 0
    count = 0
    by_category: Dict[str, int] = defaultdict(int)

    for row in data_rows:
        row_date = str(row[1]) if len(row) > 1 else ""
        if row_date != date_str:
            continue
        amount = _to_int(row[4]) if len(row) > 4 else 0
        category = str(row[3]) if len(row) > 3 else "Lainnya"
        total += amount
        by_category[category] += amount
        count += 1

    return {
        "total": total,
        "by_category": dict(by_category),
        "count": count,
        "date_label": date_label,
        "date_str": date_str,
    }


def list_expenses(
    spreadsheet_id: str,
    category: Optional[str] = None,
    keyword: Optional[str] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    limit: int = 20,
) -> dict:
    """Return individual expense entries matching filters (newest first)."""
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 20

    cat_lower = category.strip().lower() if category else None
    kw_lower = keyword.strip().lower() if keyword else None

    worksheet = _get_worksheet(spreadsheet_id)
    data_rows = _get_data_rows(worksheet)

    matches = []
    total = 0
    for row in data_rows:
        row_date_str = str(row[1]) if len(row) > 1 else ""
        try:
            row_date = date.fromisoformat(row_date_str)
        except ValueError:
            continue

        if start_date and row_date < start_date:
            continue
        if end_date and row_date > end_date:
            continue

        row_cat = str(row[3]) if len(row) > 3 else ""
        if cat_lower and row_cat.strip().lower() != cat_lower:
            continue

        row_desc = str(row[5]) if len(row) > 5 else ""
        row_raw = str(row[6]) if len(row) > 6 else ""
        if kw_lower and kw_lower not in row_desc.lower() and kw_lower not in row_raw.lower():
            continue

        amount = _to_int(row[4]) if len(row) > 4 else 0
        matches.append({
            "row_num": row[0],
            "date": row_date_str,
            "category": row_cat,
            "amount": amount,
            "description": row_desc,
        })
        total += amount

    matches.reverse()  # newest first
    truncated = len(matches) > limit
    return {
        "matches": matches[:limit],
        "count": len(matches),
        "total": total,
        "truncated": truncated,
    }


def get_weekly_summary(
    spreadsheet_id: str,
    end_date: Optional[date] = None,
    days: int = 7,
) -> dict:
    """Return spending summary for the last `days` days (default 7), inclusive of end_date."""
    if end_date is None:
        end_date = date.today()
    start_date = end_date - timedelta(days=days - 1)

    worksheet = _get_worksheet(spreadsheet_id)
    data_rows = _get_data_rows(worksheet)

    total = 0
    count = 0
    by_category: Dict[str, int] = defaultdict(int)

    for row in data_rows:
        row_date_str = str(row[1]) if len(row) > 1 else ""
        try:
            row_date = date.fromisoformat(row_date_str)
        except ValueError:
            continue
        if not (start_date <= row_date <= end_date):
            continue
        amount = _to_int(row[4]) if len(row) > 4 else 0
        category = str(row[3]) if len(row) > 3 else "Lainnya"
        total += amount
        by_category[category] += amount
        count += 1

    return {
        "total": total,
        "by_category": dict(by_category),
        "count": count,
        "start_date": start_date.strftime("%Y-%m-%d"),
        "end_date": end_date.strftime("%Y-%m-%d"),
        "days": days,
    }


def get_monthly_summary(
    spreadsheet_id: str,
    year: Optional[int] = None,
    month: Optional[int] = None,
) -> dict:
    """Return spending summary for a given month (defaults to current month)."""
    today = date.today()
    if year is None:
        year = today.year
    if month is None:
        month = today.month

    month_prefix = f"{year}-{month:02d}"
    month_label = datetime(year, month, 1).strftime("%B %Y")

    worksheet = _get_worksheet(spreadsheet_id)
    data_rows = _get_data_rows(worksheet)

    total = 0
    count = 0
    by_category: Dict[str, int] = defaultdict(int)

    for row in data_rows:
        row_date = str(row[1]) if len(row) > 1 else ""
        if not row_date.startswith(month_prefix):
            continue
        amount = _to_int(row[4]) if len(row) > 4 else 0
        category = str(row[3]) if len(row) > 3 else "Lainnya"
        total += amount
        by_category[category] += amount
        count += 1

    return {
        "total": total,
        "by_category": dict(by_category),
        "count": count,
        "month_label": month_label,
    }


# ── Advanced Template ──────────────────────────────────────────────────────

def apply_advanced_template(spreadsheet_id: str) -> None:
    """
    Apply advanced styling to the Expenses tab and create/refresh the Dashboard tab.
    Idempotent: safe to call multiple times.
    """
    spreadsheet = _get_spreadsheet(spreadsheet_id)
    expenses_ws = _ensure_expenses_tab(spreadsheet)
    _format_expenses_tab(spreadsheet, expenses_ws)
    _ensure_dashboard_tab(spreadsheet, expenses_ws)


def update_category_dropdown(spreadsheet_id: str) -> None:
    """
    Update only the category dropdown on the Expenses tab to reflect current CATEGORIES.
    Safe to call without touching any data or the Dashboard tab.
    """
    spreadsheet = _get_spreadsheet(spreadsheet_id)
    expenses_ws = _ensure_expenses_tab(spreadsheet)
    sheet_id = expenses_ws.id

    spreadsheet.batch_update({
        "requests": [
            {
                "setDataValidation": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 1,
                        "endRowIndex": 1000,
                        "startColumnIndex": 3,
                        "endColumnIndex": 4,
                    },
                    "rule": {
                        "condition": {
                            "type": "ONE_OF_LIST",
                            "values": [{"userEnteredValue": c} for c in CATEGORIES],
                        },
                        "showCustomUi": True,
                        "strict": False,
                    },
                }
            }
        ]
    })


def _ensure_expenses_tab(spreadsheet: gspread.Spreadsheet) -> gspread.Worksheet:
    try:
        ws = spreadsheet.worksheet(GOOGLE_SHEET_NAME)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=GOOGLE_SHEET_NAME, rows=1000, cols=len(SHEET_HEADERS))

    existing_header = ws.row_values(1)
    if existing_header != SHEET_HEADERS:
        ws.update(values=[SHEET_HEADERS], range_name="A1:H1", value_input_option="USER_ENTERED")
    return ws


def _format_expenses_tab(spreadsheet: gspread.Spreadsheet, ws: gspread.Worksheet) -> None:
    sheet_id = ws.id

    requests = [
        # Bold + colored header
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1},
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.20, "green": 0.29, "blue": 0.37},
                        "horizontalAlignment": "CENTER",
                        "textFormat": {
                            "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                            "bold": True,
                            "fontSize": 11,
                        },
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
            }
        },
        {
            "updateSheetProperties": {
                "properties": {"sheetId": sheet_id, "gridProperties": {"frozenRowCount": 1}},
                "fields": "gridProperties.frozenRowCount",
            }
        },
        {
            "setBasicFilter": {
                "filter": {
                    "range": {
                        "sheetId": sheet_id,
                        "startRowIndex": 0,
                        "startColumnIndex": 0,
                        "endColumnIndex": len(SHEET_HEADERS),
                    }
                }
            }
        },
        # Date column format (col B = index 1)
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 1, "startColumnIndex": 1, "endColumnIndex": 2},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "DATE", "pattern": "yyyy-mm-dd"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        # Amount column format (col E = index 4)
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 1, "startColumnIndex": 4, "endColumnIndex": 5},
                "cell": {
                    "userEnteredFormat": {
                        "numberFormat": {"type": "NUMBER", "pattern": "\"Rp \"#,##0"}
                    }
                },
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        # Column widths
        _column_width(sheet_id, 0, 1, 50),    # #
        _column_width(sheet_id, 1, 2, 110),   # Date
        _column_width(sheet_id, 2, 3, 90),    # Day
        _column_width(sheet_id, 3, 4, 120),   # Category
        _column_width(sheet_id, 4, 5, 130),   # Amount
        _column_width(sheet_id, 5, 6, 280),   # Description
        _column_width(sheet_id, 6, 7, 240),   # Raw input
        _column_width(sheet_id, 7, 8, 170),   # Logged at
        # Category dropdown (col D = index 3, rows 2..1000)
        {
            "setDataValidation": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 1,
                    "endRowIndex": 1000,
                    "startColumnIndex": 3,
                    "endColumnIndex": 4,
                },
                "rule": {
                    "condition": {
                        "type": "ONE_OF_LIST",
                        "values": [{"userEnteredValue": c} for c in CATEGORIES],
                    },
                    "showCustomUi": True,
                    "strict": False,
                },
            }
        },
    ]

    spreadsheet.batch_update({"requests": requests})


def _column_width(sheet_id: int, start: int, end: int, pixels: int) -> dict:
    return {
        "updateDimensionProperties": {
            "range": {
                "sheetId": sheet_id,
                "dimension": "COLUMNS",
                "startIndex": start,
                "endIndex": end,
            },
            "properties": {"pixelSize": pixels},
            "fields": "pixelSize",
        }
    }


def _ensure_dashboard_tab(spreadsheet: gspread.Spreadsheet, expenses_ws: gspread.Worksheet) -> None:
    """Create or refresh the Dashboard tab. Idempotent: deletes and recreates fresh."""
    try:
        existing = spreadsheet.worksheet(DASHBOARD_TAB_NAME)
        spreadsheet.del_worksheet(existing)
    except gspread.WorksheetNotFound:
        pass

    dash = spreadsheet.add_worksheet(title=DASHBOARD_TAB_NAME, rows=100, cols=10)

    expenses_sheet_name = GOOGLE_SHEET_NAME
    now = datetime.now()
    month_start = f"DATE({now.year},{now.month},1)"
    next_month_start = f"EDATE({month_start},1)"

    # Always-current formulas used in the new dynamic sections
    dyn_month_start = "DATE(YEAR(TODAY()),MONTH(TODAY()),1)"
    dyn_next_month = f"EDATE({dyn_month_start},1)"

    total_formula = (
        f"=SUMIFS('{expenses_sheet_name}'!E:E,"
        f"'{expenses_sheet_name}'!B:B,\">=\"&{month_start},"
        f"'{expenses_sheet_name}'!B:B,\"<\"&{next_month_start})"
    )
    count_formula = (
        f"=COUNTIFS('{expenses_sheet_name}'!B:B,\">=\"&{month_start},"
        f"'{expenses_sheet_name}'!B:B,\"<\"&{next_month_start})"
    )
    avg_formula = "=IFERROR(B4/B5,0)"

    layout = [
        ["Spending Dashboard", "", "", "", ""],
        ["", "", "", "", ""],
        ["Current Month", now.strftime("%B %Y"), "", "", ""],
        ["Total Spent", total_formula, "", "", ""],
        ["Transactions", count_formula, "", "", ""],
        ["Daily Average", avg_formula, "", "", ""],
        ["", "", "", "", ""],
        ["Category Breakdown (This Month)", "", "", "", ""],
        ["Category", "Total", "", "", ""],
    ]

    for cat in CATEGORIES:
        cat_formula = (
            f"=SUMIFS('{expenses_sheet_name}'!E:E,"
            f"'{expenses_sheet_name}'!D:D,\"{cat}\","
            f"'{expenses_sheet_name}'!B:B,\">=\"&{month_start},"
            f"'{expenses_sheet_name}'!B:B,\"<\"&{next_month_start})"
        )
        layout.append([cat, cat_formula, "", "", ""])

    N = len(CATEGORIES)

    # ── Budget Tracker section ──────────────────────────────────────────────
    layout.append(["", "", "", "", ""])
    layout.append(["Budget Tracker (This Month)", "", "", "", ""])
    layout.append(["Category", "Budget", "Spent", "Remaining", "% Used"])

    # Overall row — budget column (B) defaults to 0, updated by update_budget_on_dashboard
    overall_spent = (
        f"=SUMIFS('{expenses_sheet_name}'!E:E,"
        f"'{expenses_sheet_name}'!B:B,\">=\"&{dyn_month_start},"
        f"'{expenses_sheet_name}'!B:B,\"<\"&{dyn_next_month})"
    )
    r = len(layout) + 1
    layout.append(["Overall", 0, overall_spent, f"=IFERROR(B{r}-C{r},0)", f"=IFERROR(C{r}/B{r},0)"])

    # Per-category budget rows
    for cat in CATEGORIES:
        cat_spent = (
            f"=SUMIFS('{expenses_sheet_name}'!E:E,"
            f"'{expenses_sheet_name}'!D:D,\"{cat}\","
            f"'{expenses_sheet_name}'!B:B,\">=\"&{dyn_month_start},"
            f"'{expenses_sheet_name}'!B:B,\"<\"&{dyn_next_month})"
        )
        r = len(layout) + 1
        layout.append([cat, 0, cat_spent, f"=IFERROR(B{r}-C{r},0)", f"=IFERROR(C{r}/B{r},0)"])

    # ── Top 5 Expenses section ──────────────────────────────────────────────
    layout.append(["", "", "", "", ""])
    layout.append(["Top 5 Pengeluaran Bulan Ini", "", "", "", ""])
    top5_formula = (
        f"=IFERROR(QUERY('{expenses_sheet_name}'!A:H,"
        + '"SELECT B,F,D,E WHERE B >= date \'"'
        + '&TEXT(DATE(YEAR(TODAY()),MONTH(TODAY()),1),"yyyy-mm-dd")'
        + '&"\' ORDER BY E DESC LIMIT 5",1),"Belum ada data")'
    )
    layout.append([top5_formula, "", "", "", ""])
    for _ in range(5):
        layout.append(["", "", "", "", ""])

    # ── Daily Spending section ──────────────────────────────────────────────
    layout.append(["", "", "", "", ""])
    layout.append(["Pengeluaran Harian Bulan Ini", "", "", "", ""])
    daily_formula = (
        f"=IFERROR(QUERY('{expenses_sheet_name}'!A:H,"
        + '"SELECT B,SUM(E) WHERE B >= date \'"'
        + '&TEXT(DATE(YEAR(TODAY()),MONTH(TODAY()),1),"yyyy-mm-dd")'
        + '&"\' GROUP BY B ORDER BY B LABEL SUM(E) \'Total\'",1),"Belum ada data")'
    )
    layout.append([daily_formula, "", "", "", ""])

    end_row = len(layout)
    dash.update(values=layout, range_name=f"A1:E{end_row}", value_input_option="USER_ENTERED")

    _format_dashboard_tab(spreadsheet, dash, category_count=N)
    _add_dashboard_charts(spreadsheet, dash, expenses_ws, category_count=N)


def _format_dashboard_tab(spreadsheet: gspread.Spreadsheet, dash: gspread.Worksheet, category_count: int) -> None:
    sheet_id = dash.id

    cat_table_start = 8  # row index 8 = row 9 (1-indexed)
    cat_table_end = cat_table_start + 1 + category_count

    requests = [
        # Title row A1:E1 merged + styled
        {
            "mergeCells": {
                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": 5},
                "mergeType": "MERGE_ALL",
            }
        },
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": 5},
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.20, "green": 0.29, "blue": 0.37},
                        "horizontalAlignment": "CENTER",
                        "verticalAlignment": "MIDDLE",
                        "textFormat": {
                            "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                            "bold": True,
                            "fontSize": 16,
                        },
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment,verticalAlignment)",
            }
        },
        # Summary cards labels (A3:A6)
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 2, "endRowIndex": 6, "startColumnIndex": 0, "endColumnIndex": 1},
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.93, "green": 0.95, "blue": 0.98},
                        "textFormat": {"bold": True},
                        "horizontalAlignment": "LEFT",
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
            }
        },
        # Summary card values (B3:B6)
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 2, "endRowIndex": 6, "startColumnIndex": 1, "endColumnIndex": 2},
                "cell": {
                    "userEnteredFormat": {
                        "horizontalAlignment": "LEFT",
                        "textFormat": {"fontSize": 12},
                    }
                },
                "fields": "userEnteredFormat(horizontalAlignment,textFormat)",
            }
        },
        # Currency format on B4 and B6
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 3, "endRowIndex": 4, "startColumnIndex": 1, "endColumnIndex": 2},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "\"Rp \"#,##0"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 5, "endRowIndex": 6, "startColumnIndex": 1, "endColumnIndex": 2},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "\"Rp \"#,##0"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        # "Category Breakdown" section title
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 7, "endRowIndex": 8, "startColumnIndex": 0, "endColumnIndex": 5},
                "cell": {
                    "userEnteredFormat": {
                        "textFormat": {"bold": True, "fontSize": 12},
                        "backgroundColor": {"red": 0.93, "green": 0.95, "blue": 0.98},
                    }
                },
                "fields": "userEnteredFormat(textFormat,backgroundColor)",
            }
        },
        # Category table header row (row 9 → idx 8)
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 8, "endRowIndex": 9, "startColumnIndex": 0, "endColumnIndex": 2},
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.20, "green": 0.29, "blue": 0.37},
                        "textFormat": {
                            "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                            "bold": True,
                        },
                        "horizontalAlignment": "CENTER",
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
            }
        },
        # Currency format on category totals (column B for category rows)
        {
            "repeatCell": {
                "range": {
                    "sheetId": sheet_id,
                    "startRowIndex": 9,
                    "endRowIndex": 9 + category_count,
                    "startColumnIndex": 1,
                    "endColumnIndex": 2,
                },
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "\"Rp \"#,##0"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        # Column widths
        _column_width(sheet_id, 0, 1, 200),
        _column_width(sheet_id, 1, 2, 160),
        _column_width(sheet_id, 2, 3, 160),
        _column_width(sheet_id, 3, 4, 160),
        _column_width(sheet_id, 4, 5, 120),
        # Row height for title
        {
            "updateDimensionProperties": {
                "range": {"sheetId": sheet_id, "dimension": "ROWS", "startIndex": 0, "endIndex": 1},
                "properties": {"pixelSize": 50},
                "fields": "pixelSize",
            }
        },
    ]

    # ── New section formatting ─────────────────────────────────────────────────
    # Row index offsets for the three new sections (all 0-indexed)
    bgt_header_idx = 10 + category_count   # "Budget Tracker" section title
    bgt_col_hdr_idx = 11 + category_count  # column headers row
    bgt_data_start = 12 + category_count   # first data row (Overall)
    bgt_data_end = 13 + 2 * category_count # exclusive end of budget data rows
    top5_header_idx = 14 + 2 * category_count
    daily_header_idx = 22 + 2 * category_count

    _section_header_style = {
        "textFormat": {"bold": True, "fontSize": 12},
        "backgroundColor": {"red": 0.93, "green": 0.95, "blue": 0.98},
    }

    requests += [
        # ── Budget Tracker section title (merged, light-blue) ─────────────────
        {
            "mergeCells": {
                "range": {"sheetId": sheet_id, "startRowIndex": bgt_header_idx, "endRowIndex": bgt_header_idx + 1, "startColumnIndex": 0, "endColumnIndex": 5},
                "mergeType": "MERGE_ALL",
            }
        },
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": bgt_header_idx, "endRowIndex": bgt_header_idx + 1, "startColumnIndex": 0, "endColumnIndex": 5},
                "cell": {"userEnteredFormat": _section_header_style},
                "fields": "userEnteredFormat(textFormat,backgroundColor)",
            }
        },
        # ── Budget column headers (dark-blue row) ─────────────────────────────
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": bgt_col_hdr_idx, "endRowIndex": bgt_col_hdr_idx + 1, "startColumnIndex": 0, "endColumnIndex": 5},
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": {"red": 0.20, "green": 0.29, "blue": 0.37},
                        "textFormat": {
                            "foregroundColor": {"red": 1.0, "green": 1.0, "blue": 1.0},
                            "bold": True,
                        },
                        "horizontalAlignment": "CENTER",
                    }
                },
                "fields": "userEnteredFormat(backgroundColor,textFormat,horizontalAlignment)",
            }
        },
        # ── Budget data: currency format on Budget/Spent/Remaining (cols B-D) ─
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": bgt_data_start, "endRowIndex": bgt_data_end, "startColumnIndex": 1, "endColumnIndex": 4},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "\"Rp \"#,##0"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        # ── Budget data: percentage format on % Used (col E) ─────────────────
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": bgt_data_start, "endRowIndex": bgt_data_end, "startColumnIndex": 4, "endColumnIndex": 5},
                "cell": {"userEnteredFormat": {"numberFormat": {"type": "NUMBER", "pattern": "0.0%"}}},
                "fields": "userEnteredFormat.numberFormat",
            }
        },
        # ── Top 5 Expenses section title ──────────────────────────────────────
        {
            "mergeCells": {
                "range": {"sheetId": sheet_id, "startRowIndex": top5_header_idx, "endRowIndex": top5_header_idx + 1, "startColumnIndex": 0, "endColumnIndex": 5},
                "mergeType": "MERGE_ALL",
            }
        },
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": top5_header_idx, "endRowIndex": top5_header_idx + 1, "startColumnIndex": 0, "endColumnIndex": 5},
                "cell": {"userEnteredFormat": _section_header_style},
                "fields": "userEnteredFormat(textFormat,backgroundColor)",
            }
        },
        # ── Daily Spending section title ───────────────────────────────────────
        {
            "mergeCells": {
                "range": {"sheetId": sheet_id, "startRowIndex": daily_header_idx, "endRowIndex": daily_header_idx + 1, "startColumnIndex": 0, "endColumnIndex": 5},
                "mergeType": "MERGE_ALL",
            }
        },
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": daily_header_idx, "endRowIndex": daily_header_idx + 1, "startColumnIndex": 0, "endColumnIndex": 5},
                "cell": {"userEnteredFormat": _section_header_style},
                "fields": "userEnteredFormat(textFormat,backgroundColor)",
            }
        },
    ]

    spreadsheet.batch_update({"requests": requests})


def update_budget_on_dashboard(spreadsheet_id: str, budgets: dict) -> None:
    """Write budget amounts into the Budget Tracker section of the Dashboard tab.

    budgets: mapping of category name (or "__overall__" for the overall budget)
             to integer IDR amount.  Missing keys default to 0.
    Row layout (1-indexed, N = len(CATEGORIES)):
        Overall  → row 13 + N
        cat[i]   → row 14 + N + i
    """
    N = len(CATEGORIES)
    overall_row = 13 + N
    cat_start_row = 14 + N

    spreadsheet = _get_spreadsheet(spreadsheet_id)
    try:
        dash = spreadsheet.worksheet(DASHBOARD_TAB_NAME)
    except gspread.WorksheetNotFound:
        return

    cell_updates = [
        {"range": f"B{overall_row}", "values": [[budgets.get("__overall__", 0)]]},
    ]
    for i, cat in enumerate(CATEGORIES):
        cell_updates.append({
            "range": f"B{cat_start_row + i}",
            "values": [[budgets.get(cat, 0)]],
        })

    dash.batch_update(cell_updates, value_input_option="USER_ENTERED")


def _add_dashboard_charts(
    spreadsheet: gspread.Spreadsheet,
    dash: gspread.Worksheet,
    expenses_ws: gspread.Worksheet,
    category_count: int,
) -> None:
    """Add a category pie chart and a daily spending column chart."""
    dash_id = dash.id
    expenses_id = expenses_ws.id

    # Pie chart: category breakdown table on Dashboard
    cat_header_row = 8  # 0-indexed
    cat_data_start = cat_header_row + 1
    cat_data_end = cat_data_start + category_count

    pie_chart = {
        "addChart": {
            "chart": {
                "spec": {
                    "title": "Category Distribution (This Month)",
                    "pieChart": {
                        "legendPosition": "RIGHT_LEGEND",
                        "domain": {
                            "sourceRange": {
                                "sources": [{
                                    "sheetId": dash_id,
                                    "startRowIndex": cat_data_start,
                                    "endRowIndex": cat_data_end,
                                    "startColumnIndex": 0,
                                    "endColumnIndex": 1,
                                }]
                            }
                        },
                        "series": {
                            "sourceRange": {
                                "sources": [{
                                    "sheetId": dash_id,
                                    "startRowIndex": cat_data_start,
                                    "endRowIndex": cat_data_end,
                                    "startColumnIndex": 1,
                                    "endColumnIndex": 2,
                                }]
                            }
                        },
                    },
                },
                "position": {
                    "overlayPosition": {
                        "anchorCell": {"sheetId": dash_id, "rowIndex": 2, "columnIndex": 3},
                        "widthPixels": 480,
                        "heightPixels": 320,
                    }
                },
            }
        }
    }

    # Column chart: daily spending trend from Expenses tab (date vs amount)
    trend_chart = {
        "addChart": {
            "chart": {
                "spec": {
                    "title": "Spending Trend",
                    "basicChart": {
                        "chartType": "COLUMN",
                        "legendPosition": "NO_LEGEND",
                        "axis": [
                            {"position": "BOTTOM_AXIS", "title": "Date"},
                            {"position": "LEFT_AXIS", "title": "Amount (IDR)"},
                        ],
                        "domains": [{
                            "domain": {
                                "sourceRange": {
                                    "sources": [{
                                        "sheetId": expenses_id,
                                        "startRowIndex": 0,
                                        "endRowIndex": 1000,
                                        "startColumnIndex": 1,
                                        "endColumnIndex": 2,
                                    }]
                                }
                            }
                        }],
                        "series": [{
                            "series": {
                                "sourceRange": {
                                    "sources": [{
                                        "sheetId": expenses_id,
                                        "startRowIndex": 0,
                                        "endRowIndex": 1000,
                                        "startColumnIndex": 4,
                                        "endColumnIndex": 5,
                                    }]
                                }
                            },
                            "targetAxis": "LEFT_AXIS",
                        }],
                        "headerCount": 1,
                    },
                },
                "position": {
                    "overlayPosition": {
                        "anchorCell": {"sheetId": dash_id, "rowIndex": 18, "columnIndex": 3},
                        "widthPixels": 480,
                        "heightPixels": 320,
                    }
                },
            }
        }
    }

    spreadsheet.batch_update({"requests": [pie_chart, trend_chart]})
