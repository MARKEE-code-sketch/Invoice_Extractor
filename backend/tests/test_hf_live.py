"""Real Hugging Face Tier-1 integration test.

Guarded behind RUN_HF_TEST=1 so the everyday suite stays offline and free (the HF free
tier is only $0.10/month). Run explicitly with:

    RUN_HF_TEST=1 LLM_MOCK=false pytest backend/tests/test_hf_live.py -q
"""

from __future__ import annotations

import os

import pytest

from invoice_extractor.schema import Invoice

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_HF_TEST") != "1",
    reason="real HF call disabled; set RUN_HF_TEST=1 to run",
)


def test_real_hf_tier1(monkeypatch):
    monkeypatch.setenv("LLM_MOCK", "false")
    from invoice_extractor.extraction.llm import extract_tier1_text

    ocr = ("Invoice no: INV-2012-001\nDate: 10/15/2012\n"
           "Widget 2 7,50 15,00\nSubtotal 15,00\nVAT 1,50\nTotal 16,50")
    inv = extract_tier1_text(ocr)
    assert isinstance(inv, Invoice)
    # Qwen should at least recover the invoice number and total from clean text.
    assert inv.invoice_number is not None
    assert inv.total is not None
