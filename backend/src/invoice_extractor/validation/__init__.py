"""Validation & bounded auto-repair (DESIGN.md §7).

Pydantic already enforces the schema shape; this module adds the BUSINESS-rule
checks (reconciliation) and the bounded repair loop that re-asks the LLM to fix
failures. Errors are returned as plain strings so they can be both logged and fed
back into the LLM prompt.
"""

from __future__ import annotations

from typing import Callable

from ..schema import Invoice


def _close(a: float, b: float) -> bool:
    """True when a ≈ b within ~2% / rounding tolerance."""
    return abs(a - b) <= 0.02 * max(1.0, abs(b))


def _vat_rate(vat: str | None) -> float | None:
    """Parse a VAT rate label like '10%' into 0.10. Returns None if unparseable."""
    if not vat:
        return None
    try:
        return float(vat.strip().rstrip("%")) / 100.0
    except ValueError:
        return None


def structural_errors(invoice: Invoice) -> list[str]:
    """Robust 'did we extract correctly?' checks — the ONLY thing that gates/repairs.

    These depend only on field presence and the one arithmetic identity that holds for
    every invoice regardless of discounts/tax style: the line amounts add up to the
    subtotal. We deliberately do NOT check subtotal+tax=total or qty*unit_price=amount
    here — those break on real invoices (discounts, tax-inclusive totals, missing
    unit-price columns) and would flag a CORRECT extraction as bad. Missing optional
    fields are never errors.
    """
    errors: list[str] = []

    if not invoice.invoice_number:
        errors.append("missing invoice_number")
    if invoice.total is None:
        errors.append("missing total")
    if not invoice.line_items:
        errors.append("no line items")
    elif any(li.amount is None for li in invoice.line_items):
        errors.append("a line item is missing its amount")

    # The one robust reconciliation: the table's amounts add up to the subtotal,
    # allowing for a stated invoice-level discount.
    amounts = [li.amount for li in invoice.line_items if li.amount is not None]
    if amounts and invoice.subtotal is not None:
        with_discount = invoice.subtotal + (invoice.discount or 0.0)
        if not _close(sum(amounts), invoice.subtotal) and not _close(sum(amounts), with_discount):
            errors.append(
                f"sum(line amounts)={sum(amounts):.2f} does not match subtotal={invoice.subtotal:.2f}"
            )

    return errors


def accounting_warnings(invoice: Invoice) -> list[str]:
    """Fragile identity checks — INFORMATIONAL ONLY, never gate or trigger repair.

    These often fail on perfectly-correct extractions (discounts, shipping, rounding,
    tax-inclusive totals), so they live in the output envelope for human insight but
    must not drive escalation. Each runs only when its inputs are present.
    """
    warnings: list[str] = []

    if invoice.subtotal is not None and invoice.tax is not None and invoice.total is not None:
        expected = invoice.subtotal + invoice.tax - (invoice.discount or 0.0)
        if not _close(expected, invoice.total):
            warnings.append(
                f"subtotal+tax-discount={expected:.2f} != total={invoice.total:.2f} "
                f"(possibly a discount/shipping/rounding line not modeled)"
            )

    for i, li in enumerate(invoice.line_items):
        rate = _vat_rate(li.vat)
        if rate is not None and li.amount is not None and li.gross is not None:
            if not _close(li.amount * (1 + rate), li.gross):
                warnings.append(
                    f"line {i} ({li.description}): net*(1+vat)={li.amount * (1 + rate):.2f} "
                    f"!= gross={li.gross:.2f}"
                )

    return warnings


def validate(invoice: Invoice) -> list[str]:
    """Extraction-quality errors used by the gate, repair loop, and status.

    This is exactly the structural checks — the fragile accounting identities are
    excluded on purpose (see accounting_warnings). Kept as a stable name because the
    gate, repair loop, and eval all call it.
    """
    return structural_errors(invoice)


def repair_loop(
    ocr_text: str,
    invoice: Invoice,
    extract_llm_fn: Callable[..., Invoice],
    max_attempts: int,
) -> tuple[Invoice, str]:
    """Validate and, on failure, re-extract via the LLM up to ``max_attempts`` times.

    ``extract_llm_fn(ocr_text, errors=...)`` is injected (the orchestrator passes the
    real LLM extractor; tests pass a fake). Returns the best Invoice and a status:
    "clean" (valid first try), "repaired" (valid after ≥1 retry), or "needs_review".
    """
    errors = validate(invoice)
    if not errors:
        return invoice, "clean"

    best = invoice
    for _ in range(max_attempts):
        best = extract_llm_fn(ocr_text, errors=errors)
        errors = validate(best)
        if not errors:
            return best, "repaired"

    return best, "needs_review"


__all__ = ["validate", "structural_errors", "accounting_warnings", "repair_loop"]
