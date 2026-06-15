"""Orchestrator — wires the two-tier extraction flow.

ingest → OCR → Tier 1 (HF text) → gate → Tier 2 (Claude vision) if needed →
validation + bounded repair → envelope. The single entrypoint the CLI and API call.
"""

from __future__ import annotations

from pydantic import BaseModel

from ..config import Settings
from ..extraction.llm import extract_tier1_text, extract_tier2_vision
from ..ingestion import load_image
from ..observability import Metrics, log_stage, mask, new_trace_id
from ..ocr import OCREngine, TesseractEngine
from ..schema import Invoice
from ..validation import accounting_warnings, repair_loop
from . import display_score, needs_escalation


class ExtractionEnvelope(BaseModel):
    """Pipeline output: the validated Invoice plus how we got it."""

    invoice: Invoice
    path_taken: str  # "tier1-text" | "tier2-vision"
    score: float
    status: str  # "clean" | "repaired" | "needs_review"
    warnings: list[str] = []  # accounting identities that didn't hold (informational only)
    provenance: dict = {}
    metrics: dict = {}


def extract_invoice(file_path: str, ocr_engine: OCREngine | None = None) -> ExtractionEnvelope:
    """Run the two-tier flow on an invoice image and return an envelope.

    ``ocr_engine`` is injectable (defaults to Tesseract) so callers/tests can swap the
    OCR implementation; real CLI/API calls omit it.
    """
    settings = Settings()
    metrics = Metrics(trace_id=new_trace_id())

    doc = load_image(file_path)
    with metrics.stage("ocr"):
        ocr = (ocr_engine or TesseractEngine()).run(doc.image)
    log_stage(metrics.trace_id, "ocr", words=len(ocr.words))

    # Tier 1 — cheap text model over the OCR text. A failure here (bad/garbled JSON,
    # validation error, network) is NOT fatal — it's a signal to escalate to Tier 2.
    invoice: Invoice | None = None
    with metrics.stage("tier1"):
        try:
            invoice = extract_tier1_text(ocr.full_text)
        except Exception as exc:  # noqa: BLE001 — any tier-1 failure -> escalate
            log_stage(metrics.trace_id, "tier1_error", error=type(exc).__name__)
    path = "tier1-text"
    if invoice is not None:
        log_stage(metrics.trace_id, "tier1", invoice_number=mask(invoice.invoice_number))

    # Gate — escalate to vision when Tier 1 failed or STRUCTURAL checks fail (missing
    # required fields, or line amounts don't sum to subtotal). Fragile accounting
    # identities (subtotal+tax=total) are NOT used here — they break on correct
    # extractions of discounted/tax-inclusive invoices.
    if invoice is None or needs_escalation(invoice):
        with metrics.stage("tier2"):
            invoice = extract_tier2_vision(file_path, ocr_text=ocr.full_text)
        path = "tier2-vision"
        log_stage(metrics.trace_id, "tier2", invoice_number=mask(invoice.invoice_number))

    # Bounded repair — the fixer is the vision tier (reads the image again with errors).
    def _repair_fn(_ocr_text, errors=None):
        return extract_tier2_vision(file_path, ocr_text=ocr.full_text, errors=errors)

    with metrics.stage("repair"):
        invoice, status = repair_loop(
            ocr.full_text, invoice, _repair_fn, settings.max_repair_attempts
        )
    if status == "repaired":
        path = "tier2-vision"
    log_stage(metrics.trace_id, "repair", status=status, path_taken=path)

    score = display_score(invoice)
    metrics.path_taken = path
    metrics.score = score
    metrics.status = status
    return ExtractionEnvelope(
        invoice=invoice,
        path_taken=path,
        score=score,
        status=status,
        warnings=accounting_warnings(invoice),
        provenance={"ocr_words": len(ocr.words)},
        metrics=metrics.summary(),
    )


__all__ = ["ExtractionEnvelope", "extract_invoice"]
