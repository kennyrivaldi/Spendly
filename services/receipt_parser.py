from __future__ import annotations

import base64
import json
from datetime import date
from openai import OpenAI

from config import OPENAI_API_KEY, CATEGORIES

client = OpenAI(api_key=OPENAI_API_KEY)

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB


def _build_receipt_prompt(today_str: str) -> str:
    categories_str = ", ".join(CATEGORIES)
    return (
        "You are a receipt scanning assistant. Extract spending information from the receipt image.\n\n"
        f"Today's date is {today_str}.\n\n"
        "Rules:\n"
        "- Extract the TOTAL amount paid (not subtotals or tax separately) in IDR.\n"
        "- If the receipt shows a non-IDR currency, convert to IDR using approximate rates "
        "and note the original currency in the description.\n"
        "- Extract the date from the receipt; if not visible, use today.\n"
        "- Extract merchant/store name for the description.\n"
        f"- Choose the most fitting category from: {categories_str}\n"
        "- Set confidence to 'high', 'medium', or 'low' based on how clearly readable the receipt is.\n"
        "- If this is clearly NOT a receipt (e.g. a random photo), set is_receipt to false.\n\n"
        "Respond ONLY with a JSON object with these keys:\n"
        "is_receipt (bool), date (YYYY-MM-DD), amount (integer IDR), "
        "category (string), description (string), merchant (string or null), "
        "confidence (string: high/medium/low), notes (string or null)."
    )


def parse_receipt_image(image_bytes: bytes) -> dict:
    """
    Parse a receipt image using OpenAI Vision.
    Returns structured dict with expense fields + confidence.
    Raises ValueError if image is too large.
    """
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise ValueError(f"Ukuran gambar terlalu besar (max 10 MB).")

    today_str = date.today().isoformat()
    prompt = _build_receipt_prompt(today_str)

    b64_image = base64.b64encode(image_bytes).decode("utf-8")

    response = client.chat.completions.create(
        model="gpt-4o",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{b64_image}",
                            "detail": "high",
                        },
                    },
                ],
            }
        ],
        max_tokens=400,
        response_format={"type": "json_object"},
    )

    raw = response.choices[0].message.content.strip()

    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
        raw = raw.strip()

    data = json.loads(raw)

    try:
        parsed_date = date.fromisoformat(data.get("date", today_str))
    except (ValueError, TypeError):
        parsed_date = date.today()

    return {
        "is_receipt": bool(data.get("is_receipt", True)),
        "date": parsed_date,
        "amount": int(data.get("amount", 0)),
        "category": data.get("category", "Lainnya"),
        "description": data.get("description", ""),
        "merchant": data.get("merchant"),
        "confidence": data.get("confidence", "low"),
        "notes": data.get("notes"),
    }
