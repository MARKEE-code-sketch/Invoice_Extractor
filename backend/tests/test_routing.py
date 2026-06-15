"""Tests for the escalation gate (two-tier routing)."""

from __future__ import annotations

from invoice_extractor.routing import display_score, needs_escalation
from invoice_extractor.schema import Invoice, LineItem


def _clean() -> Invoice:
    return Invoice(
        invoice_number="INV-1", subtotal=25.0, tax=2.5, total=27.5,
        line_items=[LineItem(description="Widget", amount=15.0),
                    LineItem(description="Gadget", amount=10.0)],
    )


def test_clean_invoice_no_escalation():
    inv = _clean()
    assert needs_escalation(inv) is False
    assert display_score(inv) == 1.0


def test_sparse_invoice_escalates():
    assert needs_escalation(Invoice()) is True
    assert display_score(Invoice()) < 0.7


def test_bad_line_sum_escalates():
    # STRUCTURAL failure: line amounts (40) don't sum to subtotal (25) -> escalate.
    inv = Invoice(invoice_number="INV-2", subtotal=25.0, total=27.5,
                  line_items=[LineItem(description="X", amount=40.0)])
    assert needs_escalation(inv) is True


def test_discounted_total_does_not_escalate():
    # The screenshot case: subtotal+tax != total (discount in total), but the line
    # amounts sum to subtotal -> extraction is correct -> must NOT escalate.
    inv = Invoice(
        invoice_number="48", subtotal=735.29, tax=22.77, total=700.00,
        line_items=[LineItem(description="A", amount=55.93),
                    LineItem(description="B", amount=110.80),
                    LineItem(description="C", amount=568.56)],
    )
    assert needs_escalation(inv) is False
