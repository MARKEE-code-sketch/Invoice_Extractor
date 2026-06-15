"""OCR layer — read text + word positions off the invoice image (DESIGN.md §3).

Swappable by design: ``OCREngine`` is a one-method Protocol, so adding PaddleOCR or
docTR later means writing a new class only. ``TesseractEngine`` is the one real engine.
"""

from __future__ import annotations

from typing import Protocol

from PIL import Image
from pydantic import BaseModel


class Word(BaseModel):
    """One recognized word: its text, pixel bbox [x0,y0,x1,y1], and confidence 0–1."""

    text: str
    bbox: list[int]
    confidence: float


class OCRResult(BaseModel):
    """OCR output for a page: the joined text plus per-word boxes/confidence."""

    full_text: str
    words: list[Word]


class OCREngine(Protocol):
    """Swap contract: any OCR engine turns a PIL image into an ``OCRResult``."""

    def run(self, image: Image.Image) -> OCRResult: ...


class TesseractEngine:
    """OCR via the local Tesseract binary (pytesseract wrapper)."""

    def run(self, image: Image.Image) -> OCRResult:
        import pytesseract
        from pytesseract import Output

        try:
            data = pytesseract.image_to_data(image, output_type=Output.DICT)
        except pytesseract.TesseractNotFoundError as exc:
            raise RuntimeError(
                "Tesseract binary not found. Install it with `brew install tesseract` "
                "(macOS) and ensure it is on PATH."
            ) from exc

        words: list[Word] = []
        for text, conf, left, top, width, height in zip(
            data["text"], data["conf"], data["left"], data["top"], data["width"], data["height"]
        ):
            text = text.strip()
            conf = float(conf)
            if not text or conf < 0:  # tesseract emits blank tokens / conf -1 for non-text
                continue
            words.append(
                Word(
                    text=text,
                    bbox=[left, top, left + width, top + height],
                    confidence=conf / 100.0,
                )
            )

        full_text = " ".join(w.text for w in words)
        return OCRResult(full_text=full_text, words=words)


__all__ = ["Word", "OCRResult", "OCREngine", "TesseractEngine"]
