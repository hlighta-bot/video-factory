"""Grok (xAI) Story Provider unit tests.

Purpose:
- Verify the "grok" route builds a provider with sane defaults.
- Verify env precedence for GROK_* keys without touching the project .env.
- Verify the provider reuses the shared OpenAI-compatible wire format.
- Keep every assertion offline: no network calls are made.

Input data:
- None (environment variables are injected and restored per test).

Output data:
- Assertion-only test module, compatible with pytest and `python tests/<file>`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from story.openai_provider import SYSTEM_PROMPT
from story.router import create_story_provider
from story.grok_provider import (
    DEFAULT_GROK_BASE_URL,
    DEFAULT_GROK_TEXT_MODEL,
    GrokChatProvider,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
GROK_ENV_KEYS = (
    "GROK_API_KEY",
    "GROK_BASE_URL",
    "GROK_TEXT_MODEL",
    "GROK_TIMEOUT",
    "GROK_RETRIES",
)


def _patched_env(values: dict[str, str]):
    """Context manager that swaps GROK_* env vars and restores them after."""

    class _Ctx:
        def __enter__(self):
            self._saved = {key: os.environ.get(key) for key in GROK_ENV_KEYS}
            for key in GROK_ENV_KEYS:
                os.environ.pop(key, None)
            os.environ.update(values)
            return self

        def __exit__(self, *exc_info):
            for key in GROK_ENV_KEYS:
                value = self._saved[key]
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            return False

    return _Ctx()


def test_router_builds_grok_provider():
    with _patched_env({"GROK_API_KEY": "unit-key"}):
        provider = create_story_provider("grok")
    assert isinstance(provider, GrokChatProvider)
    assert provider.name == "grok"
    assert provider.base_url == DEFAULT_GROK_BASE_URL
    assert provider.model == DEFAULT_GROK_TEXT_MODEL
    assert provider.request_url == f"{DEFAULT_GROK_BASE_URL}/chat/completions"


def test_env_overrides_defaults():
    with _patched_env(
        {
            "GROK_API_KEY": "unit-key",
            "GROK_BASE_URL": "https://example.invalid/v1/",
            "GROK_TEXT_MODEL": "grok-test",
            "GROK_TIMEOUT": "42",
            "GROK_RETRIES": "1",
        }
    ):
        provider = create_story_provider("grok")
    assert provider.base_url == "https://example.invalid/v1"
    assert provider.model == "grok-test"
    assert provider.timeout == 42.0
    # request_url must not double up on slashes after the trailing-slash input
    assert provider.request_url == "https://example.invalid/v1/chat/completions"


def test_explicit_arguments_win():
    provider = create_story_provider(
        "grok",
        api_key="explicit-key",
        base_url="https://explicit.invalid/v1",
        model="grok-explicit",
        timeout=5,
        retries=0,
        load_env=False,
    )
    assert provider._api_key == "explicit-key"
    assert provider.base_url == "https://explicit.invalid/v1"
    assert provider.model == "grok-explicit"
    assert provider.timeout == 5.0


def test_chat_uses_openai_wire_format(monkeypatch):
    provider = create_story_provider(
        "grok", api_key="unit-key", model="grok-test", load_env=False
    )
    captured = {}

    def fake_request(system_prompt, user_prompt, temperature=0.0):
        captured["system_prompt"] = system_prompt
        captured["user_prompt"] = user_prompt
        captured["temperature"] = temperature
        return json.dumps({"choices": [{"message": {"content": "{\"version\": \"1.0\"}"}}]})

    monkeypatch.setattr(provider, "_request", fake_request)
    out = provider.chat(SYSTEM_PROMPT, "small topic", temperature=0.0)
    assert json.loads(out)["version"] == "1.0"
    assert captured["system_prompt"] == SYSTEM_PROMPT
    assert captured["user_prompt"] == "small topic"


def test_missing_key_raises():
    with _patched_env({}):
        # load_env=False keeps the project .env out of the picture so this test
        # stays hermetic even when a real GROK_API_KEY is configured.
        provider = create_story_provider("grok", load_env=False)
    assert provider._api_key == ""
    try:
        provider._request("s", "u")
    except RuntimeError as exc:
        assert "GROK_API_KEY" in str(exc)
    else:  # pragma: no cover - defensive
        raise AssertionError("expected RuntimeError when GROK_API_KEY is missing")


def main() -> int:
    class _Monkey:
        def __init__(self):
            self._undo = []

        def setattr(self, obj, name, value):
            self._undo.append((obj, name, getattr(obj, name)))
            setattr(obj, name, value)

        def undo(self):
            for obj, name, value in reversed(self._undo):
                setattr(obj, name, value)

    cases = [
        test_router_builds_grok_provider,
        test_env_overrides_defaults,
        test_explicit_arguments_win,
    ]
    for case in cases:
        case()
