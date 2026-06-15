"""End-to-end orchestrator test (two-tier). Offline: fake OCR + mock tiers."""

from __future__ import annotations

import pytest
from PIL import Image

from invoice_extractor.ocr import OCRResult, Word
from invoice_extractor.routing import ExtractionEnvelope, extract_invoice


class _FakeOCR:
    def __init__(self, result: OCRResult):
        self._result = result

    def run(self, image) -> OCRResult:  # noqa: ARG002
        return self._result


def _row(words, y):
    return [Word(text=t, bbox=[i * 100, y, i * 100 + 90, y + 20], confidence=0.95)
            for i, t in enumerate(words)]


def _good_ocr() -> OCRResult:
    rows = [_row(["Invoice", "no:", "INV-77"], 10), _row(["Total", "$10,00"], 60)]
    words = [w for r in rows for w in r]
    return OCRResult(full_text=" ".join(w.text for w in words), words=words)


@pytest.fixture
def image_path(tmp_path):
    p = tmp_path / "invoice.png"
    Image.new("RGB", (50, 50), "white").save(p)
    return str(p)


def test_end_to_end_envelope(image_path):
    env = extract_invoice(image_path, ocr_engine=_FakeOCR(_good_ocr()))
    assert isinstance(env, ExtractionEnvelope)
    assert env.invoice.invoice_number == "INV-77"
    assert env.path_taken in {"tier1-text", "tier2-vision"}
    assert isinstance(env.score, float)
    assert env.status in {"clean", "repaired", "needs_review"}
    assert env.metrics["trace_id"]


def test_sparse_ocr_escalates_to_vision(image_path):
    sparse = OCRResult(full_text="random text with no invoice fields", words=[])
    env = extract_invoice(image_path, ocr_engine=_FakeOCR(sparse))
    # mock tier1 finds nothing -> gate escalates -> path becomes tier2-vision
    assert env.path_taken == "tier2-vision"
