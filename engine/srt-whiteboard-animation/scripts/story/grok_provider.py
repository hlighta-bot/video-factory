"""Grok (xAI) OpenAI-compatible Story Provider.

Reads its own environment block so the project can keep an existing
OpenAI-compatible provider (e.g. SenseNova) configured at the same time.

Input data (project .env or exported shell vars):
- GROK_API_KEY        required, xAI API key
- GROK_BASE_URL       default https://api.x.ai/v1
- GROK_TEXT_MODEL     default grok-3
- GROK_TIMEOUT        default follows OPENAI_TIMEOUT (300s)
- GROK_RETRIES        default follows OPENAI_RETRIES (2)

Output data:
- OpenAIChatProvider-compatible instance pointed at the Grok chat endpoint.
"""

from __future__ import annotations

import os

from .config import load_project_env
from .openai_provider import DEFAULT_RETRIES, DEFAULT_TIMEOUT, OpenAIChatProvider

DEFAULT_GROK_BASE_URL = "https://api.x.ai/v1"
DEFAULT_GROK_TEXT_MODEL = "grok-3"


class GrokChatProvider(OpenAIChatProvider):
    """Grok chat provider, wire-compatible with the OpenAI chat schema."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float | str | None = None,
        retries: int | str | None = None,
        load_env: bool = True,
    ):
        # Load the shared .env first so OPENAI_* defaults stay available.
        if load_env:
            load_project_env()
        super().__init__(
            api_key=api_key if api_key is not None else os.getenv("GROK_API_KEY", ""),
            base_url=(
                base_url
                if base_url is not None
                else os.getenv("GROK_BASE_URL", DEFAULT_GROK_BASE_URL)
            ),
            model=(
                model
                if model is not None
                else os.getenv("GROK_TEXT_MODEL", DEFAULT_GROK_TEXT_MODEL)
            ),
            timeout=(
                timeout
                if timeout is not None
                else os.getenv(
                    "GROK_TIMEOUT", os.getenv("OPENAI_TIMEOUT", DEFAULT_TIMEOUT)
                )
            ),
            retries=(
                retries
                if retries is not None
                else os.getenv(
                    "GROK_RETRIES", os.getenv("OPENAI_RETRIES", DEFAULT_RETRIES)
                )
            ),
            load_env=False,
        )

    @property
    def name(self) -> str:
        return "grok"

    def _request(self, system_prompt: str, user_prompt: str, temperature: float = 0.0) -> str:
        """Fail with a Grok-specific message before delegating to the base class."""
        if not self._api_key:
            raise RuntimeError("GROK_API_KEY is required for grok story provider")
        return super()._request(system_prompt, user_prompt, temperature)
