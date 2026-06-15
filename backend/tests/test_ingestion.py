"""Tests for ingestion (DESIGN.md §3, §10)."""

from __future__ import annotations

import pytest
from PIL import Image

from invoice_extractor.ingestion import Document, load_image, load_pdf_text


def test_load_image_returns_document(tmp_path):
    img_path = tmp_path / "invoice.png"
    Image.new("RGB", (120, 80), "white").save(img_path)

    doc = load_image(img_path)

    assert isinstance(doc, Document)
    assert doc.page_count == 1
    assert doc.path == str(img_path)
    assert doc.image.size == (120, 80)
    assert doc.image.mode == "RGB"


def test_load_image_converts_to_rgb(tmp_path):
    img_path = tmp_path / "gray.png"
    Image.new("L", (10, 10), 128).save(img_path)  # grayscale source

    doc = load_image(img_path)

    assert doc.image.mode == "RGB"


def test_load_image_missing_file_raises():
    with pytest.raises(FileNotFoundError):
        load_image("/no/such/invoice.png")


def test_load_pdf_text_is_stub(tmp_path):
    with pytest.raises(NotImplementedError):
        load_pdf_text(tmp_path / "anything.pdf")
