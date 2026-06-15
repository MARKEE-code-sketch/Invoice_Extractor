"""Tests for the eval harness (DESIGN.md §5 mapping, §9)."""

from __future__ import annotations

from pathlib import Path

from invoice_extractor.eval import compare, evaluate, format_report, map_ground_truth
from invoice_extractor.ocr import OCRResult, Word
from invoice_extractor.schema import Invoice, LineItem

FIXTURES = Path(__file__).parent / "fixtures" / "eval_data"

_GT_PARSE = {
    "header": {"invoice_no": "INV-2012-001", "invoice_date": "10/15/2012",
               "seller": "Acme GmbH", "client": "Buyer Co"},
    "items": [{"item_desc": "Widget", "item_qty": "2,00", "item_net_price": "7,50",
               "item_net_worth": "15,00", "item_vat": "10%", "item_gross_worth": "16,50"}],
    "summary": {"total_net_worth": "15,00", "total_vat": "1,50", "total_gross_worth": "$16,50"},
}


def test_map_ground_truth():
    inv = map_ground_truth(_GT_PARSE)
    assert inv.invoice_number == "INV-2012-001"
    assert inv.issue_date == "2012-10-15"  # normalized US -> ISO
    assert inv.seller.name == "Acme GmbH"
    assert inv.total == 16.5  # "$16,50" normalized
    assert len(inv.line_items) == 1
    assert inv.line_items[0].amount == 15.0


def test_compare_identical_all_match():
    truth = map_ground_truth(_GT_PARSE)
    result = compare(truth, truth)
    assert all(result["fields"].values())
    assert result["line_item_rate"] == 1.0
    assert result["reconciles"] is True


def test_compare_flags_mismatch():
    truth = map_ground_truth(_GT_PARSE)
    wrong = truth.model_copy(update={"total": 999.0})
    result = compare(wrong, truth)
    assert result["fields"]["total"] is False
    assert result["fields"]["invoice_number"] is True


def _fake_ocr_matching_gt():
    rows = [
        ("Invoice no: INV-2012-001", 10),
        ("Date: 10/15/2012", 40),
        ("Widget 2 7,50 15,00 16,50", 100),
        ("Subtotal 15,00", 200),
        ("VAT 1,50", 230),
        ("Total $16,50", 260),
    ]
    words = []
    for text, y in rows:
        for i, tok in enumerate(text.split()):
            words.append(Word(text=tok, bbox=[i * 100, y, i * 100 + 90, y + 20], confidence=0.9))
    result = OCRResult(full_text=" ".join(w.text for w in words), words=words)
    return type("E", (), {"run": lambda self, img: result})()


def test_evaluate_on_fixtures():
    result = evaluate(FIXTURES, ocr_engine=_fake_ocr_matching_gt())
    assert result["n"] == 1
    assert 0.0 <= result["line_item_rate"] <= 1.0
    assert 0.0 <= result["reconciliation_pass_rate"] <= 1.0
    # invoice_number + total are recoverable by the rules extractor from this OCR.
    assert result["field_accuracy"]["invoice_number"] == 1.0
    assert result["field_accuracy"]["total"] == 1.0

    # P/R/F1 present and no hallucinations on the clean fixture
    assert result["field_prf"]["invoice_number"]["f1"] == 1.0
    assert result["hallucinations"] == 0

    report = format_report(result)
    assert isinstance(report, str)
    assert "precision / recall / F1" in report
