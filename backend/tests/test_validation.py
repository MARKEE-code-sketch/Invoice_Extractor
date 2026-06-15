"""Tests for validation & auto-repair (DESIGN.md §7).

Validation is split: STRUCTURAL checks (presence + line-amounts-sum-to-subtotal) drive
the gate/repair/status; ACCOUNTING checks (subtotal+tax=total, net*(1+vat)=gross) are
informational only and must NOT make an invoice "invalid". This split is what lets a
correct extraction of a discounted/tax-inclusive invoice pass without escalating.
"""

from __future__ import annotations

from invoice_extractor.schema import Invoice, LineItem
from invoice_extractor.validation import (
    accounting_warnings,
    repair_loop,
    structural_errors,
    validate,
)


def _reconciling() -> Invoice:
    return Invoice(
        invoice_number="INV-1",
        subtotal=25.0,
        tax=2.5,
        total=27.5,
        line_items=[
            LineItem(description="Widget", amount=15.0, vat="10%", gross=16.5),
            LineItem(description="Gadget", amount=10.0, vat="10%", gross=11.0),
        ],
    )


def _structurally_broken() -> Invoice:
    # Line amounts (40) do NOT sum to subtotal (25) -> genuine extraction problem.
    return Invoice(invoice_number="INV-1", subtotal=25.0, total=27.5,
                   line_items=[LineItem(description="Widget", amount=40.0)])


def _discounted_but_correct() -> Invoice:
    # Like the screenshot: line amounts sum to subtotal, but subtotal+tax != total
    # because a discount lives in the total (here ~58, clearly beyond rounding tolerance).
    # Extraction is CORRECT -> must be structurally valid, with only an informational warning.
    return Invoice(
        invoice_number="48", subtotal=735.29, tax=22.77, total=700.00,
        line_items=[
            LineItem(description="Heart why compare.", amount=55.93),
            LineItem(description="Generation task.", amount=110.80),
            LineItem(description="Most indeed.", amount=568.56),
        ],
    )


def test_validate_clean():
    assert validate(_reconciling()) == []


def test_discounted_invoice_is_structurally_valid():
    # subtotal+tax (758.06) != total (744.38), but it must NOT be a structural error.
    inv = _discounted_but_correct()
    assert structural_errors(inv) == []
    assert validate(inv) == []


def test_total_mismatch_is_a_warning_not_an_error():
    inv = _discounted_but_correct()
    warnings = accounting_warnings(inv)
    assert any("total" in w for w in warnings)  # surfaced, but informational only


def test_structural_error_on_bad_line_sum():
    errors = structural_errors(_structurally_broken())
    assert any("subtotal" in e for e in errors)


def test_vat_mismatch_is_a_warning():
    inv = Invoice(invoice_number="X", total=99.0,
                  line_items=[LineItem(description="X", amount=10.0, vat="10%", gross=99.0)])
    assert structural_errors(inv) == []  # not an extraction error
    assert any("net*(1+vat)" in w for w in accounting_warnings(inv))


def test_repair_loop_clean_skips_llm():
    calls = []

    def fake_llm(ocr_text, errors=None):
        calls.append(errors)
        return _reconciling()

    inv, status = repair_loop("ocr", _reconciling(), fake_llm, max_attempts=2)
    assert status == "clean"
    assert calls == []  # never escalated


def test_repair_loop_repaired():
    def fake_llm(ocr_text, errors=None):
        return _reconciling()  # the "fix"

    inv, status = repair_loop("ocr", _structurally_broken(), fake_llm, max_attempts=2)
    assert status == "repaired"
    assert validate(inv) == []


def test_repair_loop_needs_review_after_max_attempts():
    calls = []

    def fake_llm(ocr_text, errors=None):
        calls.append(errors)
        return _structurally_broken()  # never fixes it

    inv, status = repair_loop("ocr", _structurally_broken(), fake_llm, max_attempts=2)
    assert status == "needs_review"
    assert len(calls) == 2  # exactly max_attempts retries
