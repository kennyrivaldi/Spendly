from __future__ import annotations

from typing import Optional

from services.user_config import OVERALL_BUDGET_KEY, get_budget, get_all_budgets
from services.sheets import get_monthly_summary


def _format_idr(amount: int) -> str:
    return f"Rp {amount:,.0f}".replace(",", ".")


def _progress_bar(percent: float, width: int = 12) -> str:
    filled = min(int(percent / 100 * width), width)
    return "[" + "█" * filled + "░" * (width - filled) + "]"


def _overall_line(budget: int, used: int, month_label: str) -> str:
    remaining = budget - used
    percent = (used / budget * 100) if budget > 0 else 0
    bar = _progress_bar(percent)
    if percent >= 100:
        over = used - budget
        return (
            f"🚨 *Budget {month_label} sudah terlewati!*\n"
            f"{bar} {percent:.0f}% · Lebih {_format_idr(over)}"
        )
    elif percent >= 80:
        return (
            f"⚠️ *Budget {month_label} hampir habis!*\n"
            f"{bar} {percent:.0f}% · Sisa {_format_idr(remaining)}"
        )
    else:
        return (
            f"💰 Budget {month_label}: {_format_idr(budget)}\n"
            f"{bar} {percent:.0f}% · Sisa {_format_idr(remaining)}"
        )


def _category_line(budget: int, used: int, category: str) -> str:
    remaining = budget - used
    percent = (used / budget * 100) if budget > 0 else 0
    if percent >= 100:
        over = used - budget
        return f"🏷 Budget {category}: 🚨 Lebih {_format_idr(over)}"
    elif percent >= 80:
        return f"🏷 Budget {category}: ⚠️ Sisa {_format_idr(remaining)} ({percent:.0f}% terpakai)"
    else:
        return f"🏷 Budget {category}: Sisa {_format_idr(remaining)} ({percent:.0f}% terpakai)"


def build_budget_summary(
    user_id: int,
    spreadsheet_id: str,
    expense_category: Optional[str] = None,
) -> Optional[str]:
    """
    Build a budget status string to append to transaction confirmations.
    Shows overall budget and, if the expense has a matching per-category budget,
    the category budget as well. Returns None if no budgets are configured.
    """
    overall_budget = get_budget(user_id, OVERALL_BUDGET_KEY)
    category_budget = get_budget(user_id, expense_category) if expense_category else None

    if overall_budget is None and category_budget is None:
        return None

    try:
        summary = get_monthly_summary(spreadsheet_id)
    except Exception:
        return None

    month_label = summary["month_label"]
    total_used = summary["total"]
    by_category = summary["by_category"]

    parts = ["──────────────"]

    if overall_budget is not None:
        parts.append(_overall_line(overall_budget, total_used, month_label))

    if category_budget is not None and expense_category:
        cat_used = by_category.get(expense_category, 0)
        parts.append(_category_line(category_budget, cat_used, expense_category))

    return "\n".join(parts)


def build_full_budget_status(user_id: int, spreadsheet_id: str) -> Optional[str]:
    """
    Build a complete budget status message for the /budget command.
    Shows all configured budgets with current month usage.
    Returns None if no budgets are configured.
    """
    budgets = get_all_budgets(user_id)
    if not budgets:
        return None

    try:
        summary = get_monthly_summary(spreadsheet_id)
    except Exception:
        return None

    month_label = summary["month_label"]
    total_used = summary["total"]
    by_category = summary["by_category"]

    lines = [f"*📊 Budget Status — {month_label}*\n"]

    if OVERALL_BUDGET_KEY in budgets:
        budget = budgets[OVERALL_BUDGET_KEY]
        remaining = budget - total_used
        percent = (total_used / budget * 100) if budget > 0 else 0
        bar = _progress_bar(percent)
        if percent >= 100:
            over = total_used - budget
            lines.append(
                f"💰 *Total*: {_format_idr(total_used)} / {_format_idr(budget)}\n"
                f"{bar} {percent:.0f}% · 🚨 Lebih {_format_idr(over)}"
            )
        elif percent >= 80:
            lines.append(
                f"💰 *Total*: {_format_idr(total_used)} / {_format_idr(budget)}\n"
                f"{bar} {percent:.0f}% · ⚠️ Sisa {_format_idr(remaining)}"
            )
        else:
            lines.append(
                f"💰 *Total*: {_format_idr(total_used)} / {_format_idr(budget)}\n"
                f"{bar} {percent:.0f}% · Sisa {_format_idr(remaining)}"
            )

    cat_budgets = {k: v for k, v in budgets.items() if k != OVERALL_BUDGET_KEY}
    if cat_budgets:
        lines.append("")
        for cat, budget in sorted(cat_budgets.items()):
            used = by_category.get(cat, 0)
            remaining = budget - used
            percent = (used / budget * 100) if budget > 0 else 0
            bar = _progress_bar(percent)
            if percent >= 100:
                over = used - budget
                lines.append(
                    f"🏷 *{cat}*: {_format_idr(used)} / {_format_idr(budget)}\n"
                    f"   {bar} {percent:.0f}% · 🚨 Lebih {_format_idr(over)}"
                )
            elif percent >= 80:
                lines.append(
                    f"🏷 *{cat}*: {_format_idr(used)} / {_format_idr(budget)}\n"
                    f"   {bar} {percent:.0f}% · ⚠️ Sisa {_format_idr(remaining)}"
                )
            else:
                lines.append(
                    f"🏷 *{cat}*: {_format_idr(used)} / {_format_idr(budget)}\n"
                    f"   {bar} {percent:.0f}% · Sisa {_format_idr(remaining)}"
                )

    return "\n".join(lines)
