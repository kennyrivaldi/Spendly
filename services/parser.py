from __future__ import annotations

import json
from datetime import date
from openai import OpenAI

from config import OPENAI_API_KEY, CATEGORIES

client = OpenAI(api_key=OPENAI_API_KEY)


def _build_system_prompt(today_str: str) -> str:
    categories_str = ", ".join(CATEGORIES)
    return (
        "You are a spending tracker assistant. Your job is to parse a user's "
        "spending message (written in Indonesian, English, or a mix of both) "
        "into structured JSON.\n\n"
        f"Today's date is {today_str}.\n\n"
        "Rules:\n"
        "- Extract the spending amount in IDR (Indonesian Rupiah).\n"
        "  - \"k\", \"K\", \"rb\", \"ribu\" = x 1,000 (e.g. \"45k\" -> 45000, \"15rb\" -> 15000)\n"
        "  - \"jt\", \"juta\" = x 1,000,000\n"
        "  - If no multiplier, use the number as-is.\n"
        "- Infer the date from context:\n"
        "  - \"tadi\", \"barusan\", \"just now\", \"today\", or no time reference -> today\n"
        "  - \"kemarin\", \"yesterday\" -> yesterday\n"
        "  - \"2 hari lalu\", \"2 days ago\" -> 2 days before today\n"
        "  - If a specific date is mentioned (e.g. \"15 April\"), use it "
        "(assume current year if not given).\n"
        f"- Choose the most fitting category from this list: {categories_str}\n"
        "- Write a clean, short description in the same language the user used "
        "(Indonesian or English).\n"
        "- If the message does not appear to be a spending entry at all, set "
        "\"is_expense\" to false.\n\n"
        "Respond ONLY with a JSON object with these keys: "
        "is_expense (bool), date (YYYY-MM-DD string), amount (integer in IDR), "
        "category (string), description (string), error (string or null).\n\n"
        "If is_expense is false, set amount to 0, category to \"Lainnya\", "
        "date to today, description to \"\", and error to a short explanation."
    )


def parse_expense(text: str) -> dict:
    """Parse a free-text spending message into a structured dict."""
    today_str = date.today().isoformat()
    prompt = _build_system_prompt(today_str)

    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": text},
        ],
        temperature=0,
        max_tokens=200,
        response_format={"type": "json_object"},
    )

    raw = response.choices[0].message.content.strip()

    # Strip markdown code fences if the model wraps it anyway
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

    data = json.loads(raw)

    # Coerce date string → date object
    try:
        parsed_date = date.fromisoformat(data.get("date", today_str))
    except (ValueError, TypeError):
        parsed_date = date.today()

    return {
        "is_expense": bool(data.get("is_expense", True)),
        "date": parsed_date,
        "amount": int(data.get("amount", 0)),
        "category": data.get("category", "Lainnya"),
        "description": data.get("description", ""),
        "error": data.get("error"),
    }
