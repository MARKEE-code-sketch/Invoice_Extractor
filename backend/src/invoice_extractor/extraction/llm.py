"""Two-tier LLM extractor.

Tier 1 — ``extract_tier1_text``: OCR text → Qwen2.5-7B-Instruct via Hugging Face
Inference Providers (cheap, OpenAI-style chat completion).
Tier 2 — ``extract_tier2_vision``: the invoice IMAGE → Claude Sonnet 4.6 on Amazon
Bedrock (multimodal). Used as the fallback when Tier 1 fails the confidence gate —
reading the image directly fixes cases where OCR garbled the text.

Both honor ``settings.llm_mock`` (default True): in mock mode they return a deterministic
Invoice parsed from the OCR text with a trivial heuristic, so the whole pipeline runs
offline / in CI with no HF or AWS calls.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import re

from ..config import Settings
from ..observability import logger
from ..schema import Invoice, LineItem, normalize_date, normalize_number

_INSTRUCTION = (
    "You are an invoice data extractor. Return a single JSON object with EXACTLY these keys "
    "(no others): invoice_number, issue_date (ISO 8601), due_date (ISO 8601), currency "
    "(ISO 4217), seller {name, address, tax_id}, buyer {name, address, tax_id}, "
    "line_items (array of {description, quantity, unit_price, amount, vat, gross, discount}), "
    "subtotal, discount, tax, total. "
    "LINE-ITEM COLUMNS — map each row's columns precisely. Invoices in this domain use the "
    "header row: 'No. | Description | Qty | UM | Net price | Net worth | VAT [%] | Gross worth'. "
    "Map them as: quantity <- Qty; unit_price <- 'Net price' (price of ONE unit); "
    "amount <- 'Net worth' (the line TOTAL = qty x net price); vat <- 'VAT [%]'; "
    "gross <- 'Gross worth'. The two per-row money columns are easy to swap — 'Net price' is "
    "the smaller per-unit number, 'Net worth' is the larger line total. amount is ALWAYS "
    "'Net worth', never 'Net price'. Sanity check: the line amounts (Net worth) must sum to "
    "the subtotal; if your picks don't sum, you chose the wrong column. "
    "If a document uses different headers, apply the same meaning (unit price vs line total). "
    "CRITICAL — GROUNDING: transcribe ONLY values that are literally printed on the "
    "document. If a field is not visibly present, you MUST return null for it. Never guess, "
    "calculate, derive, or infer a value, and never reproduce a typical/placeholder value "
    "from memory. Specifically: if there is no seller/company name printed, seller.name is "
    "null; if there is no unit-price column, unit_price is null (do NOT compute it from "
    "amount/quantity). It is correct and expected for many fields to be null. A null is "
    "always better than a value you cannot point to on the page. "
    "Numbers use European locale in the source (comma = decimal separator); return them as "
    "plain floats (e.g. 7.5). vat is a rate label string like \"10%\". Do not invent fields. "
    "Return ONLY the JSON object — no prose, no code fences."
)


def _build_prompt(body: str, errors: list[str] | None) -> str:
    prompt = _INSTRUCTION + "\n\n" + body
    if errors:
        prompt += "\n\nThe previous attempt failed these validation checks — fix them:\n"
        prompt += "\n".join(f"- {e}" for e in errors)
    return prompt


def _parse_json(text: str) -> dict:
    """Parse the model's reply into a dict.

    Tolerates ```json code fences and prose around the object by falling back to the
    outermost ``{...}`` slice. Raises ValueError if no JSON object is present.
    """
    text = text.strip()
    if text.startswith("```"):
        text = text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError(f"No JSON object found in model reply: {text[:120]!r}")
        return json.loads(text[start : end + 1])


# Numeric fields the model sometimes returns as locale/percent strings ("3,50", "3.25%").
_MONEY_FIELDS = ("subtotal", "tax", "total", "discount")
_ITEM_MONEY_FIELDS = ("quantity", "unit_price", "amount", "gross", "discount")


def _coerce(data: dict) -> dict:
    """Normalize model output so it validates: money strings -> floats.

    LLMs occasionally put a locale or percent string (e.g. "3.25%") in a numeric field.
    We run those through normalize_number before Pydantic sees them. ``vat`` is left as-is
    (it is a rate-label string by design).
    """
    if not isinstance(data, dict):
        return data
    for f in _MONEY_FIELDS:
        if isinstance(data.get(f), str):
            data[f] = normalize_number(data[f])
    items = data.get("line_items")
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict):
                continue
            for f in _ITEM_MONEY_FIELDS:
                if isinstance(it.get(f), str):
                    it[f] = normalize_number(it[f])
    return data


def _drop_unknown(data: dict) -> dict:
    """Strip keys the canonical schema doesn't define, logging what was dropped.

    The Invoice schema is strict (``extra="forbid"``) so hallucinated fields are
    caught everywhere. But the LLM boundary is the one place untrusted model output
    enters: a stray key the model invents (e.g. ``shipping``) should degrade
    gracefully, not 500 the request. We drop unknowns here and log them so the
    hallucination is still visible. Known fields are kept verbatim for Pydantic.
    """
    if not isinstance(data, dict):
        return data
    allowed = set(Invoice.model_fields)
    item_allowed = set(LineItem.model_fields)
    dropped = [k for k in data if k not in allowed]
    if dropped:
        logger.warning("LLM returned unknown invoice fields, dropping: %s", dropped)
    clean = {k: v for k, v in data.items() if k in allowed}

    items = clean.get("line_items")
    if isinstance(items, list):
        cleaned_items = []
        for it in items:
            if not isinstance(it, dict):
                cleaned_items.append(it)
                continue
            extra = [k for k in it if k not in item_allowed]
            if extra:
                logger.warning("LLM returned unknown line-item fields, dropping: %s", extra)
            cleaned_items.append({k: v for k, v in it.items() if k in item_allowed})
        clean["line_items"] = cleaned_items
    return clean


def _build_invoice(text: str) -> Invoice:
    """Parse a model reply -> coerce numbers -> drop unknown keys -> validated Invoice."""
    return Invoice(**_drop_unknown(_coerce(_parse_json(text))))


# --------------------------------------------------------------------------- #
# Offline mock (default) — tiny heuristic so the pipeline runs with no network
# --------------------------------------------------------------------------- #

_INV_NO = re.compile(r"invoice\s*(?:no\.?|number|#)\s*[:#]?\s*(\S+)", re.IGNORECASE)
_DATE = re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{1,2}-\d{1,2})\b")
_TOTAL = re.compile(r"\btotal\b[^0-9]*(-?\d[\d.,]*)", re.IGNORECASE)


def _mock_extract(ocr_text: str) -> Invoice:
    """Deterministic offline stand-in: pull a few obvious fields from the OCR text."""
    inv_no = _INV_NO.search(ocr_text)
    date = _DATE.search(ocr_text)
    total = _TOTAL.search(ocr_text)
    return Invoice(
        invoice_number=inv_no.group(1) if inv_no else None,
        issue_date=normalize_date(date.group(1)) if date else None,
        total=normalize_number(total.group(1)) if total else None,
        line_items=[LineItem(description="mock item", amount=normalize_number(total.group(1)))]
        if total
        else [],
    )


# --------------------------------------------------------------------------- #
# Tier 1 — Hugging Face (Qwen text)
# --------------------------------------------------------------------------- #


def extract_tier1_text(ocr_text: str, errors: list[str] | None = None) -> Invoice:
    """Extract an Invoice from OCR text via the HF Tier-1 model (or the offline mock)."""
    settings = Settings()
    if settings.llm_mock:
        return _mock_extract(ocr_text)

    from huggingface_hub import InferenceClient

    client = InferenceClient(api_key=settings.hf_token)
    completion = client.chat.completions.create(
        model=settings.hf_model,
        temperature=0,
        messages=[{"role": "user", "content": _build_prompt("OCR TEXT:\n" + ocr_text, errors)}],
    )
    return _build_invoice(completion.choices[0].message.content)


# --------------------------------------------------------------------------- #
# Tier 2 — Claude vision (Bedrock) on the image
# --------------------------------------------------------------------------- #


def extract_tier2_vision(
    image_path: str, ocr_text: str = "", errors: list[str] | None = None
) -> Invoice:
    """Extract an Invoice by sending the IMAGE to Claude Sonnet 4.6 on Bedrock.

    The vision fallback reads the picture directly, so it can recover fields that OCR
    garbled. ``ocr_text`` is only used by the offline mock; the real call sends the image.
    """
    settings = Settings()
    if settings.llm_mock:
        return _mock_extract(ocr_text)

    from anthropic import AnthropicBedrock

    with open(image_path, "rb") as f:
        b64 = base64.standard_b64encode(f.read()).decode("utf-8")
    media_type = mimetypes.guess_type(image_path)[0] or "image/png"

    client = AnthropicBedrock(aws_region=settings.aws_region)
    response = client.messages.create(
        model=settings.claude_model,
        max_tokens=4096,
        temperature=0,
        thinking={"type": "disabled"},
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": media_type, "data": b64},
                    },
                    {"type": "text", "text": _build_prompt(
                        "Extract the invoice in the image above.", errors)},
                ],
            }
        ],
    )
    return _build_invoice(response.content[0].text)


__all__ = ["extract_tier1_text", "extract_tier2_vision"]
