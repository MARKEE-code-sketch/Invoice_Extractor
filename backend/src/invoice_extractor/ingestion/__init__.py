"""Ingestion — the pipeline's first stage (DESIGN.md §3).

Turns a file on disk into an in-memory ``Document`` the OCR stage can read. The
dataset is image-only, so we only implement image loading; the born-digital PDF-text
path is reserved for the future (DESIGN.md §10) as a clearly-marked stub.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from pydantic import BaseModel, ConfigDict


class Document(BaseModel):
    """A loaded invoice ready for OCR: the image plus minimal metadata."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    image: Image.Image
    path: str
    page_count: int = 1


def load_image(path: str | Path) -> Document:
    """Load an invoice image (png/jpg/tiff) into a ``Document``.

    Converts to RGB so OCR always receives a consistent image mode regardless of
    whether the source was grayscale or had an alpha channel.
    """
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Invoice image not found: {p}")
    image = Image.open(p).convert("RGB")
    return Document(image=image, path=str(p), page_count=1)


def load_pdf_text(path: str | Path) -> Document:  # noqa: ARG001
    """Future born-digital PDF-text path (NOT implemented for the image-only dataset).

    When wired (DESIGN.md §10), this will extract embedded text directly from a
    born-digital PDF with pdfplumber and skip OCR entirely. Until then it is an
    explicit stub so the ingestion interface documents the reserved path.
    """
    raise NotImplementedError(
        "PDF-text ingestion is a reserved future path (DESIGN.md §10); "
        "the current dataset is image-only — use load_image()."
    )


__all__ = ["Document", "load_image", "load_pdf_text"]
