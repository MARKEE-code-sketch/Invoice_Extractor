"""FastAPI service wrapping the backend pipeline (DESIGN.md §4).

Layer contract: frontend -> api -> backend. This layer only receives an uploaded
image, hands it to the backend orchestrator, and returns the envelope. No extraction
logic lives here.
"""

from __future__ import annotations

import os
import tempfile

from fastapi import FastAPI, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from invoice_extractor.routing import extract_invoice

app = FastAPI(title="Invoice Extractor API")

# Permissive CORS so the static frontend (different origin) can call the API.
# Fine for a local demo; tighten allow_origins for production.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/extract")
async def extract(file: UploadFile) -> dict:
    """Extract structured data from an uploaded invoice image."""
    suffix = os.path.splitext(file.filename or "")[1] or ".png"
    data = await file.read()
    tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    try:
        tmp.write(data)
        tmp.close()
        env = extract_invoice(tmp.name)
        return env.model_dump()
    finally:
        os.unlink(tmp.name)
