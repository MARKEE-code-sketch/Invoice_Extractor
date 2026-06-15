"""Configuration for the invoice extraction pipeline.

A single env-driven ``Settings`` object is the one place that reads runtime knobs
(AWS region, Claude model id, confidence threshold, repair retries, OCR engine).

``load_dotenv`` runs at import time, pointed at ``docs/.env`` (where credentials
live), BEFORE any environment variable is read — so importing this module is enough
to make the AWS credentials in that file resolvable.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_repo_env() -> Path | None:
    """Locate ``docs/.env`` by walking up from this file to the repo root.

    Returns the path if found, else ``None`` (env vars may be set another way).
    """
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "docs" / ".env"
        if candidate.is_file():
            return candidate
    return None


# Load docs/.env into the process environment BEFORE Settings reads anything.
_ENV_PATH = _find_repo_env()
if _ENV_PATH is not None:
    # override=True so docs/.env is the source of truth — its values win over any
    # pre-existing shell environment variables (e.g. a stray AWS_REGION in the shell).
    load_dotenv(_ENV_PATH, override=True)


class Settings(BaseSettings):
    """Runtime configuration, read from the environment (case-insensitive).

    Field defaults match docs/DESIGN.md. ``llm_mock`` is a computed switch: when
    True the pipeline uses an offline fake LLM (free, deterministic, no network);
    when False it calls real Claude Sonnet 4.6 on Bedrock.
    """

    aws_region: str = "us-east-1"
    claude_model: str = "us.anthropic.claude-sonnet-4-6"  # Tier 2 vision (Bedrock)
    hf_token: str | None = None  # HF_TOKEN — Tier 1 (Hugging Face Inference Providers)
    hf_model: str = "Qwen/Qwen2.5-7B-Instruct:together"  # Tier 1 text model
    confidence_threshold: float = 0.7
    max_repair_attempts: int = 2
    ocr_engine: str = "tesseract"

    # Optional explicit override for mock mode. When unset, defaults to mock ON
    # (see llm_mock below) so tests/CI/demo run offline and free by default.
    llm_mock_override: bool | None = None

    model_config = SettingsConfigDict(
        case_sensitive=False,
        extra="ignore",
        env_prefix="",
        populate_by_name=True,
    )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def llm_mock(self) -> bool:
        """Whether to use the offline mock LLM instead of real Bedrock.

        Resolution order:
        1. If ``LLM_MOCK`` is set in the environment, honour it.
        2. Otherwise default to True (mock ON) — keeps everyday runs and the test
           suite offline and free. Flip with ``LLM_MOCK=false`` for a real call.
        """
        raw = os.environ.get("LLM_MOCK")
        if raw is not None:
            return raw.strip().lower() in {"1", "true", "yes", "on"}
        return True


__all__ = ["Settings"]
