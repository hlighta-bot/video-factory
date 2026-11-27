"""Ollama Story Provider talking to the Ollama service on the Windows host.

Purpose:
- Let the story stage run against a fully local model instead of a cloud API.
- Target the Ollama process that already runs on the Windows host: this machine
  has little RAM, so starting a second Ollama inside WSL would only double the
  resident model footprint.

Protocol:
- Uses Ollama's native ``/api/chat`` endpoint (not the OpenAI compatibility
  layer), because only the native endpoint exposes the ``think`` switch, and
  qwen3 "thinking" models return an empty ``content`` unless thinking is
  explicitly disabled.

Input data (explicit kwarg wins, then project .env, then exported shell vars):
- OLLAMA_BASE_URL    full base URL, e.g. ``http://192.0.2.10:11434``
- OLLAMA_HOST_URL    alias of OLLAMA_BASE_URL
- OLLAMA_PORT        port used when the host comes from auto-detection (11434)
- OLLAMA_MODEL       default ``qwen3:4b-instruct-2507-q4_K_M``
- OLLAMA_TIMEOUT     default 180 seconds
- OLLAMA_RETRIES     default 1 retry after the first attempt
- OLLAMA_THINK       default ``false``; must stay false for qwen3 instruct models
- OLLAMA_NUM_CTX     optional ``num_ctx`` override; unset means "server default"

Host resolution order (the WSL gateway is resolved at runtime, never hardcoded,
because WSL hands out a new gateway IP after every restart):
1. explicit ``base_url`` / ``host`` argument
2. OLLAMA_BASE_URL / OLLAMA_HOST_URL
3. inside WSL: default gateway parsed from ``ip route show default``
4. 127.0.0.1

Note:
- ``OLLAMA_HOST`` (the server-side bind address, e.g. ``0.0.0.0:11434``) is
  deliberately ignored: a bind address is not a usable client target and the
  Windows-side value points at the wildcard address.

Output data:
- ``chat()`` returns the assistant message text, honouring an optional
  ``max_output_tokens`` keyword through ``options.num_predict`` so the
  Script Studio capability probe reports the ``kwarg`` mode.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .base import StoryProvider
from .config import load_project_env
from .openai_provider import SYSTEM_PROMPT

DEFAULT_OLLAMA_PORT = 11434
DEFAULT_OLLAMA_MODEL = "qwen3:4b-instruct-2507-q4_K_M"
DEFAULT_OLLAMA_TIMEOUT = 180.0
DEFAULT_OLLAMA_RETRIES = 1
DEFAULT_OLLAMA_THINK = False

CHAT_PATH = "/api/chat"
TAGS_PATH = "/api/tags"

_VIA_RE = re.compile(r"\bvia\s+(\d{1,3}(?:\.\d{1,3}){3})")
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


# ---------------------------------------------------------------------------
# Host / base URL resolution
# ---------------------------------------------------------------------------


def is_wsl() -> bool:
    """Return True when running inside WSL (the Windows host is then the gateway)."""

    try:
        version = Path("/proc/version").read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return False
    return "microsoft" in version or "wsl" in version


def default_wsl_gateway(timeout: float = 3.0) -> str | None:
    """Parse the WSL default gateway IPv4 address from ``ip route``.

    Returns ``None`` when the route table is unavailable, so callers can fall
    back instead of raising.
    """

    try:
        completed = subprocess.run(
            ["ip", "route", "show", "default"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    match = _VIA_RE.search(completed.stdout or "")
    return match.group(1) if match else None


def normalize_base_url(value: str, port: int = DEFAULT_OLLAMA_PORT) -> str:
    """Turn ``host``, ``host:port`` or a full URL into a scheme-qualified base URL."""

    candidate = (value or "").strip()
    if not candidate:
        raise ValueError("ollama base_url must be a non-empty string")
    if "://" not in candidate:
        candidate = f"http://{candidate}"
    parsed = urllib.parse.urlsplit(candidate)
    if not parsed.hostname:
        raise ValueError(f"ollama base_url has no host: {value!r}")
    if parsed.port:
        netloc = f"{parsed.hostname}:{parsed.port}"
    else:
        netloc = f"{parsed.hostname}:{port}"
    return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path.rstrip("/"), "", ""))


def resolve_base_url(base_url: str | None = None, port: int = DEFAULT_OLLAMA_PORT) -> str:
    """Resolve the Ollama base URL without ever hardcoding the gateway IP."""

    if base_url:
        return normalize_base_url(base_url, port)

    for key in ("OLLAMA_BASE_URL", "OLLAMA_HOST_URL"):
        value = os.getenv(key, "").strip()
        if value:
            return normalize_base_url(value, port)

    if is_wsl():
        gateway = default_wsl_gateway()
        if gateway:
            return f"http://{gateway}:{port}"

    return f"http://127.0.0.1:{port}"


# ---------------------------------------------------------------------------
# Provider
# ---------------------------------------------------------------------------


class OllamaChatProvider(StoryProvider):
    """Local Ollama chat provider with the same shape as the cloud providers."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        host: str | None = None,
        port: int | str | None = None,
        model: str | None = None,
        timeout: float | str | None = None,
        retries: int | str | None = None,
        think: bool | str | None = None,
        num_ctx: int | str | None = None,
        load_env: bool = True,
    ):
        if load_env:
            load_project_env()

        resolved_port = self._parse_port(
            port if port is not None else os.getenv("OLLAMA_PORT", DEFAULT_OLLAMA_PORT)
        )
        explicit_url = base_url if base_url is not None else host
        self._base_url = resolve_base_url(explicit_url, resolved_port)
        self._model = model if model is not None else os.getenv("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL)
        self._timeout = self._parse_timeout(
            timeout if timeout is not None else os.getenv("OLLAMA_TIMEOUT", DEFAULT_OLLAMA_TIMEOUT)
        )
        self._retries = self._parse_retries(
            retries if retries is not None else os.getenv("OLLAMA_RETRIES", DEFAULT_OLLAMA_RETRIES)
        )
        self._think = self._parse_think(
            think if think is not None else os.getenv("OLLAMA_THINK", DEFAULT_OLLAMA_THINK)
        )
        self._num_ctx = self._parse_optional_int(
            num_ctx if num_ctx is not None else os.getenv("OLLAMA_NUM_CTX", ""),
            "OLLAMA_NUM_CTX",
        )

    # -- parsing helpers ---------------------------------------------------

    @staticmethod
    def _parse_port(value: int | str) -> int:
        try:
            port = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"OLLAMA_PORT must be an integer port, got: {value!r}") from exc
        if not 1 <= port <= 65535:
            raise ValueError(f"OLLAMA_PORT must be within [1, 65535], got: {value!r}")
        return port

    @staticmethod
    def _parse_timeout(value: float | str | int) -> float:
        try:
            timeout = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"OLLAMA_TIMEOUT must be a positive number of seconds, got: {value!r}"
            ) from exc
        if timeout <= 0:
            raise ValueError(
                f"OLLAMA_TIMEOUT must be a positive number of seconds, got: {value!r}"
            )
        return timeout

    @staticmethod
    def _parse_retries(value: int | str) -> int:
        try:
            retries = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"OLLAMA_RETRIES must be an integer in [0, 5], got: {value!r}"
            ) from exc
        if not 0 <= retries <= 5:
            raise ValueError(f"OLLAMA_RETRIES must be an integer in [0, 5], got: {value!r}")
        return retries

    @staticmethod
    def _parse_think(value: bool | str) -> bool:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in {"1", "true", "yes", "on"}:
            return True
        if text in {"0", "false", "no", "off", ""}:
            return False
        raise ValueError(f"OLLAMA_THINK must be a boolean-like value, got: {value!r}")

    @staticmethod
    def _parse_optional_int(value: int | str | None, name: str) -> int | None:
        if value is None or value == "":
            return None
        try:
            parsed = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} must be an integer, got: {value!r}") from exc
        if parsed <= 0:
            raise ValueError(f"{name} must be positive, got: {value!r}")
        return parsed

    # -- identity ----------------------------------------------------------

    @property
    def name(self) -> str:
        return "ollama"

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def model(self) -> str:
        return self._model

    @property
    def timeout(self) -> float:
        return self._timeout

    @property
    def think(self) -> bool:
        return self._think

    @property
    def request_url(self) -> str:
        return f"{self._base_url}{CHAT_PATH}"

    # -- payload / transport ----------------------------------------------

    def build_payload(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
    ) -> dict:
        """Build the ``/api/chat`` payload.

        ``think`` is always sent explicitly: qwen3 reasoning models otherwise
        return an empty ``content`` field while they burn tokens on thinking.
        """

        options: dict[str, object] = {"temperature": float(temperature)}
        if max_output_tokens is not None:
            options["num_predict"] = int(max_output_tokens)
        if self._num_ctx is not None:
            options["num_ctx"] = int(self._num_ctx)

        return {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "think": bool(self._think),
            "options": options,
        }

    def _send(self, payload: dict | None, path: str = CHAT_PATH) -> str:
        """Perform one HTTP round trip with bounded retries and return the raw body."""

        request = urllib.request.Request(
            f"{self._base_url}{path}",
            data=None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="GET" if payload is None else "POST",
        )

        last_error: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as response:
                    return response.read().decode("utf-8")
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                if exc.code not in _RETRYABLE_STATUS or attempt >= self._retries:
                    raise RuntimeError(
                        f"ollama provider HTTP error {exc.code} at {request.full_url}: {detail[:500]}"
                    ) from exc
                last_error = exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt >= self._retries:
                    raise RuntimeError(
                        "ollama provider request failed after "
                        f"{attempt + 1} attempt(s) at {request.full_url} "
                        f"(timeout={self._timeout:g}s): {exc}"
                    ) from exc
                last_error = exc

            delay = min(2 ** attempt, 8)
            print(
                "[warn] Ollama request failed; retrying in "
                f"{delay}s ({attempt + 1}/{self._retries}): {last_error}"
            )
            time.sleep(delay)

        raise RuntimeError(f"ollama provider request failed: {last_error}")

    def _chat_json(self, payload: dict) -> dict:
        raw = self._send(payload)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"ollama provider returned non-JSON response: {raw[:300]}"
            ) from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"ollama provider returned unexpected JSON: {raw[:300]}")
        if data.get("error"):
            raise RuntimeError(f"ollama provider error: {data['error']}")
        return data

    def list_models(self) -> list[str]:
        """Return the model names served by the resolved Ollama host."""

        raw = self._send(None, path=TAGS_PATH)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"ollama provider returned non-JSON /api/tags: {raw[:300]}") from exc
        if data.get("error"):
            raise RuntimeError(f"ollama provider error: {data['error']}")
        models = data.get("models") or []
        names: list[str] = []
        for entry in models:
            if isinstance(entry, dict):
                label = entry.get("name") or entry.get("model")
                if label:
                    names.append(str(label))
        return names

    # -- StoryProvider surface --------------------------------------------

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
    ) -> str:
        """Chat call; ``max_output_tokens`` maps to Ollama's ``options.num_predict``."""

        payload = self.build_payload(system_prompt, user_prompt, temperature, max_output_tokens)
        try:
            data = self._chat_json(payload)
        except RuntimeError as exc:
            # Older servers reject the ``think`` field; the fallback keeps the
            # provider usable there because those models never think anyway.
            if "think" in str(exc).lower() and "think" in payload:
                print("[warn] Ollama server rejected the 'think' field; retrying without it")
                payload.pop("think", None)
                data = self._chat_json(payload)
            else:
                raise

        message = data.get("message") or {}
        content = message.get("content") or ""
        if not content.strip():
            thinking = message.get("thinking") or ""
            if thinking:
                raise RuntimeError(
                    "ollama provider returned empty content with non-empty thinking; "
                    "disable thinking (think=false / OLLAMA_THINK=false) for this model"
                )
            raise RuntimeError(
                f"ollama provider returned empty content: {json.dumps(data, ensure_ascii=False)[:500]}"
            )
        return content

    def generate(self, topic: str) -> str:
        return self.chat(SYSTEM_PROMPT, topic, temperature=0.0)
