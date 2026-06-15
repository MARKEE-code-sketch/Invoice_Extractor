"""Tests for the canonical schema and value normalizers (DESIGN.md §5, §6)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from invoice_extractor.schema import (
    Invoice,
    LineItem,
    Party,
    normalize_date,
    normalize_number,
    normalize_quantity,
)


# --- normalize_number -------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("7,50", 7.5),
        ("1,00", 1.0),
        ("$7,50", 7.5),
        ("1.234,56", 1234.56),  # thousands dot + decimal comma
        ("42", 42.0),
        (7.5, 7.5),
        (3, 3.0),
        ("", None),
        ("   ", None),
        (None, None),
        ("abc", None),
    ],
)
def test_normalize_number(raw, expected):
    assert normalize_number(raw) == expected


# --- normalize_quantity -----------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1,00", 1.0),
        ("1 x", 1.0),
        ("2 pcs", 2.0),
        ("3", 3.0),
        ("", None),
        (None, None),
    ],
)
def test_normalize_quantity(raw, expected):
    assert normalize_quantity(raw) == expected


# --- normalize_date ---------------------------------------------------------


def test_normalize_date_us_to_iso():
    assert normalize_date("10/15/2012") == "2012-10-15"


def test_normalize_date_already_iso():
    assert normalize_date("2012-10-15") == "2012-10-15"


def test_normalize_date_unparseable_kept_raw():
    assert normalize_date("not a date") == "not a date"


def test_normalize_date_empty_and_none():
    assert normalize_date("") is None
    assert normalize_date(None) is None


# --- models: valid construction --------------------------------------------


def test_build_valid_invoice():
    inv = Invoice(
        invoice_number="INV-001",
        issue_date="2012-10-15",
        currency="$",
        seller=Party(name="Acme GmbH", tax_id="DE123"),
        buyer=Party(name="Buyer Co"),
        line_items=[
            LineItem(description="Widget", quantity=2.0, unit_price=7.5, amount=15.0, vat="10%", gross=16.5),
        ],
        subtotal=15.0,
        tax=1.5,
        total=16.5,
    )
    assert inv.invoice_number == "INV-001"
    assert inv.seller.name == "Acme GmbH"
    assert inv.line_items[0].description == "Widget"
    assert inv.total == 16.5


def test_invoice_defaults_are_independent():
    """Mutable defaults must not be shared between instances."""
    a = Invoice()
    b = Invoice()
    a.line_items.append(LineItem(description="x"))
    assert b.line_items == []
    assert a.seller is not b.seller


# --- models: required fields ------------------------------------------------


def test_line_item_requires_description():
    with pytest.raises(ValidationError):
        LineItem(quantity=1.0)  # type: ignore[call-arg]


# --- models: extra fields rejected (anti-hallucination) ---------------------


def test_invoice_rejects_unknown_field():
    with pytest.raises(ValidationError):
        Invoice(invoice_number="INV-1", hallucinated="oops")  # type: ignore[call-arg]


def test_party_rejects_unknown_field():
    with pytest.raises(ValidationError):
        Party(name="X", phone="555")  # type: ignore[call-arg]


def test_line_item_rejects_unknown_field():
    with pytest.raises(ValidationError):
        LineItem(description="X", color="red")  # type: ignore[call-arg]
