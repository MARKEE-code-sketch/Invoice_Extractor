"""Tests for the CLI (DESIGN.md §11). Offline: backend functions monkeypatched."""

from __future__ import annotations

import json

from invoice_extractor import cli
from invoice_extractor.routing import ExtractionEnvelope
from invoice_extractor.schema import Invoice, LineItem


def test_extract_prints_invoice_json(monkeypatch, capsys):
    canned = ExtractionEnvelope(
        invoice=Invoice(invoice_number="INV-1", total=10.0,
                         line_items=[LineItem(description="Widget", amount=10.0)]),
        path_taken="rules",
        score=0.9,
        status="clean",
        metrics={"trace_id": "abc"},
    )
    monkeypatch.setattr(cli, "extract_invoice", lambda path: canned)

    rc = cli.main(["some/image.png"])
    assert rc == 0

    out = json.loads(capsys.readouterr().out)
    assert out["path_taken"] == "rules"
    assert out["invoice"]["invoice_number"] == "INV-1"
    assert out["status"] == "clean"


def test_eval_prints_report(monkeypatch, capsys):
    fake_result = {
        "n": 1,
        "field_accuracy": {"invoice_number": 1.0, "total": 1.0},
        "field_scored": {"invoice_number": 1, "total": 1},
        "field_prf": {
            "invoice_number": {"precision": 1.0, "recall": 1.0, "f1": 1.0, "TP": 1, "FP": 0, "FN": 0},
            "total": {"precision": 1.0, "recall": 1.0, "f1": 1.0, "TP": 1, "FP": 0, "FN": 0},
        },
        "micro_f1": 1.0,
        "micro_precision": 1.0,
        "micro_recall": 1.0,
        "hallucinations": 0,
        "line_item_rate": 1.0,
        "reconciliation_pass_rate": 1.0,
        "escalation_rate": 0.0,
    }
    monkeypatch.setattr(cli, "evaluate", lambda folder: fake_result)

    rc = cli.main(["eval", "data/"])
    assert rc == 0
    assert "precision / recall / F1" in capsys.readouterr().out


def test_no_args_prints_usage(capsys):
    rc = cli.main([])
    assert rc == 0
    assert "usage" in capsys.readouterr().out.lower()
