"""Tests for observability (DESIGN.md §8)."""

from __future__ import annotations

import logging

from PIL import Image

from invoice_extractor.observability import Metrics, log_stage, mask, new_trace_id
from invoice_extractor.ocr import OCRResult, Word
from invoice_extractor.routing import extract_invoice


def test_trace_id_unique():
    a, b = new_trace_id(), new_trace_id()
    assert a and b and a != b


def test_mask_hides_leading_chars():
    masked = mask("INV-2012-001")
    assert masked is not None
    assert "INV-2012" not in masked
    assert masked.endswith("001")
    assert mask(None) is None
    assert mask("ab") == "**"


def test_log_stage_does_not_leak_masked_value(caplog):
    with caplog.at_level(logging.INFO, logger="invoice_extractor"):
        log_stage("trace1", "rules", invoice_number=mask("INV-2012-001"))
    record = caplog.records[-1]
    assert getattr(record, "trace_id") == "trace1"
    assert "INV-2012-001" not in str(getattr(record, "invoice_number"))


def test_metrics_times_stage_and_summarizes():
    m = Metrics(trace_id="t")
    with m.stage("ocr"):
        pass
    assert "ocr" in m.stage_ms
    assert m.stage_ms["ocr"] >= 0.0
    s = m.summary()
    assert s["trace_id"] == "t"
    assert "stage_ms" in s and "tokens" in s and "path_taken" in s


def _fake_ocr_engine():
    rows = [Word(text=t, bbox=[i * 100, 10, i * 100 + 90, 30], confidence=0.9)
            for i, t in enumerate(["Invoice", "no:", "INV-5", "Total", "10,00"])]
    result = OCRResult(full_text=" ".join(w.text for w in rows), words=rows)
    return type("E", (), {"run": lambda self, img: result})()


def test_orchestrator_populates_metrics(tmp_path):
    p = tmp_path / "i.png"
    Image.new("RGB", (30, 30), "white").save(p)

    env = extract_invoice(str(p), ocr_engine=_fake_ocr_engine())

    assert env.metrics["trace_id"]
    assert "stage_ms" in env.metrics
    assert env.provenance["ocr_words"] == 5
