"""Canonical invoice schema + value normalizers (docs/DESIGN.md §5, §6).

This is the single data shape the whole pipeline speaks. Three strict Pydantic
models (``extra="forbid"`` rejects unknown fields → catches LLM hallucination) plus
pure helper functions that clean the dataset's European-locale numbers and US dates.

The normalizers live beside the models on purpose: extractors clean raw OCR/LLM
strings first, then build the model. Models stay a pure contract with no silent
coercion, which keeps later validation/reconciliation (Prompt 7) honest.
"""

from __future__ import annotations

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict

# --------------------------------------------------------------------------- #
# Normalizers (DESIGN.md §6)
# --------------------------------------------------------------------------- #

# Date formats seen in / expected for the katanaml dataset. US M/D/Y first.
_DATE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%d/%m/%Y")


def normalize_number(value: str | float | int | None) -> float | None:
    """Parse a money/number string in the dataset's European locale to a float.

    Comma is the decimal separator (``"7,50" -> 7.5``); currency symbols and
    whitespace are stripped (``"$7,50" -> 7.5``). Empty/None -> None. Numbers
    already typed as int/float pass through.

    Note: handles the simple ``"1.234,56"`` (thousands dot + decimal comma) case
    by dropping dots when a comma is also present.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = value.strip()
    if not text:
        return None

    # Keep only digits, separators, and a leading sign; drop currency symbols etc.
    text = re.sub(r"[^0-9,.\-]", "", text)
    if not text or text in {"-", ".", ","}:
        return None

    if "," in text:
        # European decimal comma. If a dot is also present it's a thousands sep.
        text = text.replace(".", "").replace(",", ".")
    # else: plain int or US-style decimal dot — leave as-is.

    try:
        return float(text)
    except ValueError:
        return None


def normalize_quantity(value: str | float | int | None) -> float | None:
    """Normalize a quantity. Same locale rules as numbers, plus tolerate ``"1 x"``.

    ``"1,00" -> 1.0``, ``"1 x" -> 1.0``, ``"2 pcs" -> 2.0``. Empty/None -> None.
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = value.strip().lower()
    if not text:
        return None
    # Strip a trailing unit token like "x", "pcs", "units" after the number.
    text = re.sub(r"\s*(x|pcs?|units?|ea)\b.*$", "", text)
    return normalize_number(text)


def normalize_date(value: str | None) -> str | None:
    """Normalize a date to ISO 8601 (YYYY-MM-DD); keep the raw string if unparseable.

    Tries US M/D/Y first (dataset convention). ``"10/15/2012" -> "2012-10-15"``.
    Empty/None -> None. Unrecognized but non-empty -> returned unchanged (don't crash).
    """
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None

    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return text  # keep raw when we can't confidently parse it


# --------------------------------------------------------------------------- #
# Canonical models (DESIGN.md §5)
# --------------------------------------------------------------------------- #


class Party(BaseModel):
    """A company on the invoice (seller or buyer). All fields optional."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    address: str | None = None
    tax_id: str | None = None


class LineItem(BaseModel):
    """One row of the items table. Only ``description`` is required.

    ``amount`` is the net line total; ``gross`` is net + VAT. ``vat`` is kept as a
    rate label string (e.g. "10%") and used later to check net*(1+vat) ≈ gross.
    """

    model_config = ConfigDict(extra="forbid")

    description: str
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = None
    vat: str | None = None
    gross: float | None = None
    discount: float | None = None  # per-line discount amount, when present


class Invoice(BaseModel):
    """The whole invoice — the canonical output shape of the pipeline."""

    model_config = ConfigDict(extra="forbid")

    invoice_number: str | None = None
    issue_date: str | None = None  # ISO 8601 when parseable
    due_date: str | None = None  # ISO 8601 when parseable
    currency: str | None = None  # ISO 4217 or symbol
    seller: Party = Party()
    buyer: Party = Party()
    line_items: list[LineItem] = []
    subtotal: float | None = None  # sum of line net amounts
    discount: float | None = None  # invoice-level discount, when present
    tax: float | None = None  # total VAT
    total: float | None = None  # gross total


__all__ = [
    "Party",
    "LineItem",
    "Invoice",
    "normalize_number",
    "normalize_quantity",
    "normalize_date",
]
