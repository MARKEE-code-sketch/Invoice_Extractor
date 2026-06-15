"""Routing — the confidence gate + orchestrator.

The gate decides whether Tier 1's result is trustworthy. We escalate to the Tier 2
vision lane when required fields are missing OR the numbers don't reconcile — both are
hard signals (presence + math), not vibes.
"""

from __future__ import annotations

from ..schema import Invoice
from ..validation import validate


def needs_escalation(invoice: Invoice) -> bool:
    """True when Tier 1's result isn't trustworthy and we should escalate to vision.

    Escalate if a required field is missing (invoice_number, total, ≥1 line item) OR
    the business-rule validation (reconciliation) reports any error.
    """
    missing_required = (
        not invoice.invoice_number or invoice.total is None or not invoice.line_items
    )
    return missing_required or bool(validate(invoice))


def display_score(invoice: Invoice) -> float:
    """A 0–1 number for the envelope/UI: 1.0 when clean, lower when something's off.

    Not used for routing (that's needs_escalation) — purely a human-facing confidence.
    """
    score = 1.0
    if not invoice.invoice_number:
        score -= 0.25
    if invoice.total is None:
        score -= 0.25
    if not invoice.line_items:
        score -= 0.20
    if validate(invoice):
        score -= 0.30
    return round(max(score, 0.0), 4)


from .orchestrator import ExtractionEnvelope, extract_invoice  # noqa: E402

__all__ = [
    "needs_escalation",
    "display_score",
    "ExtractionEnvelope",
    "extract_invoice",
]
