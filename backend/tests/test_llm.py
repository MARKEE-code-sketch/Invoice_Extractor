"""Tests for the two-tier LLM extractor. Offline by default; no real HF/Bedrock calls."""

from __future__ import annotations

import json

from invoice_extractor.schema import Invoice


# --- mock mode (default) ----------------------------------------------------


def test_tier1_mock_returns_valid_invoice(monkeypatch):
    monkeypatch.setenv("LLM_MOCK", "true")
    from invoice_extractor.extraction.llm import extract_tier1_text

    inv = extract_tier1_text("Invoice no: INV-9 Total $10,00")
    assert isinstance(inv, Invoice)
    assert inv.invoice_number == "INV-9"
    assert inv.total == 10.0


def test_tier2_mock_returns_valid_invoice(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MOCK", "true")
    from invoice_extractor.extraction.llm import extract_tier2_vision

    img = tmp_path / "x.png"
    img.write_bytes(b"not really read in mock")
    inv = extract_tier2_vision(str(img), ocr_text="Invoice no: INV-2 Total 5,00")
    assert isinstance(inv, Invoice)
    assert inv.invoice_number == "INV-2"


# --- Tier 1 real wiring (HF), monkeypatched --------------------------------


class _FakeChatCompletions:
    def __init__(self, rec):
        self._rec = rec

    def create(self, **kwargs):
        self._rec.update(kwargs)
        payload = json.dumps({"invoice_number": "INV-HF", "total": 7.0})
        msg = type("M", (), {"content": payload})()
        choice = type("C", (), {"message": msg})()
        return type("R", (), {"choices": [choice]})()


class _FakeHFClient:
    def __init__(self, rec, **kwargs):
        self.chat = type("Chat", (), {"completions": _FakeChatCompletions(rec)})()


def test_tier1_real_wiring(monkeypatch):
    monkeypatch.setenv("LLM_MOCK", "false")
    rec, ctor = {}, {}
    import huggingface_hub

    def fake_ctor(**kwargs):
        ctor.update(kwargs)
        return _FakeHFClient(rec)

    monkeypatch.setattr(huggingface_hub, "InferenceClient", fake_ctor)

    from invoice_extractor.extraction.llm import extract_tier1_text

    inv = extract_tier1_text("some ocr text")
    assert rec["model"] == "Qwen/Qwen2.5-7B-Instruct:together"
    assert rec["temperature"] == 0
    assert "JSON" in rec["messages"][0]["content"]
    assert inv.invoice_number == "INV-HF"


# --- Tier 2 real wiring (Bedrock vision), monkeypatched --------------------


class _Block:
    def __init__(self, text):
        self.text = text


class _FakeMessages:
    def __init__(self, rec):
        self._rec = rec

    def create(self, **kwargs):
        self._rec.update(kwargs)
        payload = json.dumps({"invoice_number": "INV-VIS", "total": 9.0})
        return type("R", (), {"content": [_Block(payload)]})()


class _FakeBedrock:
    def __init__(self, rec, **kwargs):
        self.messages = _FakeMessages(rec)


def test_tier2_vision_real_wiring(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_MOCK", "false")
    img = tmp_path / "inv.png"
    img.write_bytes(b"\x89PNG fake bytes")

    rec = {}
    import anthropic

    monkeypatch.setattr(anthropic, "AnthropicBedrock", lambda **kw: _FakeBedrock(rec))

    from invoice_extractor.extraction.llm import extract_tier2_vision

    inv = extract_tier2_vision(str(img))
    assert rec["model"] == "us.anthropic.claude-sonnet-4-6"
    assert rec["temperature"] == 0
    assert rec["thinking"] == {"type": "disabled"}
    # the image must be sent as a base64 image content block
    content = rec["messages"][0]["content"]
    assert any(b.get("type") == "image" for b in content)
    assert inv.invoice_number == "INV-VIS"


# --- parser ----------------------------------------------------------------


def test_parse_json_strips_code_fences():
    from invoice_extractor.extraction.llm import _parse_json

    fenced = '```json\n{"invoice_number": "INV-7", "total": 1.0}\n```'
    assert _parse_json(fenced)["invoice_number"] == "INV-7"
    assert _parse_json('here you go: {"total": 2.0} done')["total"] == 2.0


def test_build_invoice_coerces_money_strings():
    """Model sometimes returns numeric fields as locale/percent strings — coerce them."""
    from invoice_extractor.extraction.llm import _build_invoice

    text = json.dumps({
        "invoice_number": "INV-1",
        "tax": "3.25%",          # percent string in a numeric field (the real crash)
        "total": "1.234,56",     # European locale
        "line_items": [{"description": "X", "amount": "75,10", "vat": "10%"}],
    })
    inv = _build_invoice(text)
    assert inv.tax == 3.25
    assert inv.total == 1234.56
    assert inv.line_items[0].amount == 75.10
    assert inv.line_items[0].vat == "10%"   # vat stays a rate-label string
