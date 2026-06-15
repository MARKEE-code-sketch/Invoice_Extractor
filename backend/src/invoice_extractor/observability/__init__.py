"""Observability — trace id, per-stage timing, PII masking, structured logs (DESIGN.md §8).

A minimal toolkit: a per-document trace id, a ``Metrics`` collector that times each
pipeline stage, a ``mask`` helper so identifying numbers don't leak into logs, and
``log_stage`` for one structured record per stage via stdlib logging.
"""

from __future__ import annotations

import logging
import time
import uuid
from contextlib import contextmanager

logger = logging.getLogger("invoice_extractor")


def new_trace_id() -> str:
    """Return a short unique id for one document's run."""
    return uuid.uuid4().hex[:12]


def mask(value: str | None) -> str | None:
    """Mask an identifying string for logs: star all but the last 3 chars.

    ``"INV-2012-001" -> "*********001"``. None passes through; very short values
    are fully starred.
    """
    if value is None:
        return None
    s = str(value)
    if len(s) <= 3:
        return "*" * len(s)
    return "*" * (len(s) - 3) + s[-3:]


def log_stage(trace_id: str, stage: str, **fields) -> None:
    """Emit one structured record for a pipeline stage. Caller masks PII fields."""
    logger.info("stage", extra={"trace_id": trace_id, "stage": stage, **fields})


class Metrics:
    """Collects per-document metrics: trace id, path, score, status, stage latencies, tokens."""

    def __init__(self, trace_id: str):
        self.trace_id = trace_id
        self.path_taken: str | None = None
        self.score: float | None = None
        self.status: str | None = None
        self.stage_ms: dict[str, float] = {}
        self.tokens: int = 0  # set from Bedrock response usage in real mode; 0 in mock

    @contextmanager
    def stage(self, name: str):
        """Time a block and record its duration (ms) under ``name``."""
        start = time.perf_counter()
        try:
            yield
        finally:
            self.stage_ms[name] = (time.perf_counter() - start) * 1000.0

    def summary(self) -> dict:
        return {
            "trace_id": self.trace_id,
            "path_taken": self.path_taken,
            "score": self.score,
            "status": self.status,
            "stage_ms": self.stage_ms,
            "tokens": self.tokens,
        }


__all__ = ["new_trace_id", "mask", "log_stage", "Metrics"]
