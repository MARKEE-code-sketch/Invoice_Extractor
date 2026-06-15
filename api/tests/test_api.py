"""Tests for the FastAPI layer (DESIGN.md §4, §12). Offline: backend monkeypatched."""

from __future__ import annotations

import io
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

# Make the api package importable when running pytest from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as api_app  # noqa: E402
from invoice_extractor.routing import ExtractionEnvelope  # noqa: E402
from invoice_extractor.schema import Invoice, LineItem  # noqa: E402

client = TestClient(api_app.app)


def test_health():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buf, format="PNG")
    return buf.getvalue()


def test_extract_returns_envelope(monkeypatch):
    canned = ExtractionEnvelope(
        invoice=Invoice(invoice_number="INV-API", total=12.0,
                        line_items=[LineItem(description="Widget", amount=12.0)]),
        path_taken="rules",
        score=0.85,
        status="clean",
    )
    monkeypatch.setattr(api_app, "extract_invoice", lambda path: canned)

    resp = client.post(
        "/extract",
        files={"file": ("invoice.png", _png_bytes(), "image/png")},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["path_taken"] == "rules"
    assert body["score"] == 0.85
    assert body["status"] == "clean"
    assert body["invoice"]["invoice_number"] == "INV-API"
