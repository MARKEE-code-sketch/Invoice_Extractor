"""Tests for the OCR layer. Skips gracefully when the tesseract binary is absent."""

from __future__ import annotations

import shutil

import pytest
from PIL import Image, ImageDraw

from invoice_extractor.ocr import OCRResult, TesseractEngine

pytestmark = pytest.mark.skipif(
    shutil.which("tesseract") is None,
    reason="tesseract binary not installed (brew install tesseract)",
)


def _render_text(text: str) -> Image.Image:
    img = Image.new("RGB", (400, 100), "white")
    draw = ImageDraw.Draw(img)
    # Default PIL font is tiny; scale up so tesseract reads it reliably.
    draw.text((20, 30), text, fill="black")
    return img.resize((1200, 300))


def test_tesseract_recovers_known_text():
    img = _render_text("INVOICE 12345")
    result = TesseractEngine().run(img)

    assert isinstance(result, OCRResult)
    assert "12345" in result.full_text
    assert "INVOICE" in result.full_text.upper()
    assert result.words, "expected at least one recognized word"
    assert all(0.0 <= w.confidence <= 1.0 for w in result.words)
    assert all(len(w.bbox) == 4 for w in result.words)
