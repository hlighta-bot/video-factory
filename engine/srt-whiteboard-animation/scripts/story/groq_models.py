"""Groq Free-Plan model registry (rate limits from console.groq.com).

Purpose:
- Central registry of the 10 Groq models the project may use.
- Preserves the official rate-limit columns (RPM/RPD/TPM/TPD/ASH/ASD) so a
  future client can throttle or warn before calling the API.
- Provides the ``GROQ_MODELS`` list (model IDs) for straightforward reuse.

Source:
- https://console.groq.com/docs/rate-limits (as of 2026-12-06, Free Plan).

Input data:
- None; this is a static, dependency-free registry.

Output data:
- ``GROQ_MODELS``: list of Groq model IDs (text chat / STT / TTS / guard).
- ``GROQ_MODEL_CATALOG``: list of per-model rate-limit dicts.

Usage:
    from story.groq_models import GROQ_MODELS, GROQ_MODEL_CATALOG
"""

from __future__ import annotations

# Groq OpenAI-compatible base URL.
GROQ_BASE_URL = "https://api.groq.com/openai/v1"

# Per-model rate limits copied from the Groq Free Plan page.
# Columns: rpm (requests/min), rpd (requests/day), tpm (tokens/min),
#          tpd (tokens/day), ash (audio seconds/hour), asd (audio seconds/day).
# A "-" in the table is represented as None.
GROQ_MODEL_CATALOG: list[dict[str, object]] = [
    {
        "id": "openai/gpt-oss-120b",
        "purpose": "llm",
        "rpm": 30,
        "rpd": 1000,
        "tpm": 8000,
        "tpd": 200000,
        "ash": None,
        "asd": None,
    },
    {
        "id": "openai/gpt-oss-20b",
        "purpose": "llm",
        "rpm": 30,
        "rpd": 1000,
        "tpm": 8000,
        "tpd": 200000,
        "ash": None,
        "asd": None,
    },
    {
        "id": "qwen/qwen3.8-27b",
        "purpose": "llm",
        "rpm": 30,
        "rpd": 1000,
        "tpm": 8000,
        "tpd": 200000,
        "ash": None,
        "asd": None,
    },
    {
        "id": "openai/gpt-oss-safeguard-20b",
        "purpose": "guard",
        "rpm": 3,
        "rpd": 1000,
        "tpm": 2000,
        "tpd": 200000,
        "ash": None,
        "asd": None,
    },
    {
        "id": "whisper-large-v3",
        "purpose": "stt",
        "rpm": 20,
        "rpd": 2000,
        "tpm": None,
        "tpd": None,
        "ash": 7200,
        "asd": 28800,
    },
    {
        "id": "whisper-large-v3-turbo",
        "purpose": "stt",
        "rpm": 20,
        "rpd": 2000,
        "tpm": None,
        "tpd": None,
        "ash": 7200,
        "asd": 28800,
    },
    {
        "id": "canopylabs/orpheus-v1-english",
        "purpose": "tts",
        "rpm": 10,
        "rpd": 100,
        "tpm": 1200,
        "tpd": 3600,
        "ash": None,
        "asd": None,
    },
    {
        "id": "canopylabs/orpheus-arabic-saudi",
        "purpose": "tts",
        "rpm": 10,
        "rpd": 100,
        "tpm": 1200,
        "tpd": 3600,
        "ash": None,
        "asd": None,
    },
    {
        "id": "meta-llama/llama-prompt-guard-2-22m",
        "purpose": "guard",
        "rpm": 30,
        "rpd": 14400,
        "tpm": 15000,
        "tpd": 500000,
        "ash": None,
        "asd": None,
    },
    {
        "id": "meta-llama/llama-prompt-guard-2-86m",
        "purpose": "guard",
        "rpm": 30,
        "rpd": 14400,
        "tpm": 15000,
        "tpd": 500000,
        "ash": None,
        "asd": None,
    },
]

# Plain model-ID list for direct reuse (e.g. in a GROQ_MODELS assignment).
GROQ_MODELS: list[str] = [entry["id"] for entry in GROQ_MODEL_CATALOG]  # type: ignore[misc]


def models_by_purpose(purpose: str) -> list[str]:
    """Return the model IDs whose purpose matches ``purpose``.

    Args:
        purpose: one of "llm", "stt", "tts", "guard".

    Returns:
        List of matching model IDs (catalog order).
    """
    return [entry["id"] for entry in GROQ_MODEL_CATALOG if entry["purpose"] == purpose]  # type: ignore[misc]
