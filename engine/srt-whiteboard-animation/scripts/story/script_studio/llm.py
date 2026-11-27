#!/usr/bin/env python3
"""Script Studio LLM 适配层。

作用:
    在现有 Provider（``StoryProvider.chat()``）之上提供 Script Studio 专用的调用封装：
    能力探测、max_output_tokens 落实校验、JSON 截断检测、重试、调用日志。

设计契约:
    - 只复用 ``provider.chat(system, user, temperature)``，不修改任何 Provider 的实现。
    - 新流程默认要求 4096 output tokens。若 Provider 无法保证该值生效，**明确报错并停止**，
      绝不静默忽略配置。
      能力探测优先级:
        1. ``chat()`` 接受 ``max_output_tokens`` 关键字 → 直接透传（kwarg 模式）。
        2. Provider 自身持有 ``_max_output_tokens`` 实例属性（Gemini 这类在 ``chat()``
           内部读取该属性的实现）→ 临时覆盖该属性、回读校验、调用后还原（attribute 模式）。
        3. 两者都不满足（OpenAI / Zhipu 从不发送该字段）→ 视为 unsupported；
           显式要求 token 预算时抛 ``ScriptLLMCapabilityError``，仅在沿用 Provider
           默认值（未显式要求）时才允许透传。
    - 不负责解析或校验业务 JSON 结构（属于 contracts 层）。

Non-goals:
    - 不创建 Provider、不读 .env、不 import story 包（工厂函数在调用时才延迟导入）。
    - 不改动 Provider 默认的 1024 token 行为：attribute 模式退出时必定还原原值。
"""

from __future__ import annotations

import hashlib
import inspect
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

DEFAULT_MAX_OUTPUT_TOKENS = 4096
DEFAULT_MAX_ATTEMPTS = 2
DEFAULT_TEMPERATURE = 0.0
TEMPERATURE_MIN = 0.0
TEMPERATURE_MAX = 2.0
MAX_OUTPUT_TOKENS_CEILING = 65536
TRUNCATION_CHAR_PER_TOKEN = 4.0
TRUNCATION_TAIL_RATIO = 0.95

CAPABILITY_KWARG = "kwarg"
CAPABILITY_ATTRIBUTE = "attribute"
CAPABILITY_UNSUPPORTED = "unsupported"
CAPABILITY_INHERITED = "inherited"


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


class ScriptLLMError(RuntimeError):
    """Base error for the Script Studio LLM layer."""


class ScriptLLMCapabilityError(ScriptLLMError):
    """The provider cannot honour the requested capability (e.g. max_output_tokens)."""


class ScriptLLMTruncationError(ScriptLLMError):
    """The provider response looks truncated and no retry succeeded."""

    def __init__(self, reasons: tuple[str, ...], attempts: int) -> None:
        self.reasons = reasons
        self.attempts = attempts
        detail = "; ".join(reasons) if reasons else "unknown truncation"
        super().__init__(f"truncated response after {attempts} attempt(s): {detail}")


# ---------------------------------------------------------------------------
# 请求 / 响应数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChatRequest:
    """One Script Studio LLM call."""

    system: str
    user: str
    temperature: float = DEFAULT_TEMPERATURE
    max_output_tokens: int | None = None
    stage: str = ""

    def __post_init__(self) -> None:
        for name, value in (("system", self.system), ("user", self.user)):
            if not isinstance(value, str):
                raise ScriptLLMError(f"{name}: expected string, got {type(value).__name__}")
            if not value.strip():
                raise ScriptLLMError(f"{name}: expected non-empty prompt")
        if isinstance(self.temperature, bool) or not isinstance(self.temperature, (int, float)):
            raise ScriptLLMError("temperature: expected number")
        if not TEMPERATURE_MIN <= float(self.temperature) <= TEMPERATURE_MAX:
            raise ScriptLLMError(
                f"temperature: must be within [{TEMPERATURE_MIN}, {TEMPERATURE_MAX}], got {self.temperature}"
            )
        if self.max_output_tokens is not None:
            if isinstance(self.max_output_tokens, bool) or not isinstance(self.max_output_tokens, int):
                raise ScriptLLMError("max_output_tokens: expected integer")
            if not 1 <= self.max_output_tokens <= MAX_OUTPUT_TOKENS_CEILING:
                raise ScriptLLMError(
                    f"max_output_tokens: must be within [1, {MAX_OUTPUT_TOKENS_CEILING}], "
                    f"got {self.max_output_tokens}"
                )

    @property
    def prompt_sha1(self) -> str:
        digest = hashlib.sha1()
        digest.update(self.system.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(self.user.encode("utf-8"))
        return digest.hexdigest()


@dataclass(frozen=True)
class TruncationReport:
    """Heuristic verdict on whether a response was cut off."""

    truncated: bool
    reasons: tuple[str, ...]
    json_balanced: bool
    ends_cleanly: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "truncated": self.truncated,
            "reasons": list(self.reasons),
            "json_balanced": self.json_balanced,
            "ends_cleanly": self.ends_cleanly,
        }


@dataclass(frozen=True)
class ProviderCapabilities:
    """What the wrapped provider can actually honour."""

    has_chat: bool
    max_output_tokens: str
    note: str

    @property
    def honours_max_output_tokens(self) -> bool:
        return self.max_output_tokens in (CAPABILITY_KWARG, CAPABILITY_ATTRIBUTE)

    def as_dict(self) -> dict[str, Any]:
        return {
            "has_chat": self.has_chat,
            "max_output_tokens": self.max_output_tokens,
            "note": self.note,
        }


@dataclass(frozen=True)
class CallRecord:
    """Structured log entry for one provider invocation."""

    stage: str
    provider: str
    attempt: int
    temperature: float
    requested_max_output_tokens: int | None
    capability: str
    prompt_sha1: str
    out_chars: int
    elapsed_ms: int
    truncated: bool
    truncation_reasons: tuple[str, ...]
    ok: bool
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "provider": self.provider,
            "attempt": self.attempt,
            "temperature": self.temperature,
            "requested_max_output_tokens": self.requested_max_output_tokens,
            "capability": self.capability,
            "prompt_sha1": self.prompt_sha1,
            "out_chars": self.out_chars,
            "elapsed_ms": self.elapsed_ms,
            "truncated": self.truncated,
            "truncation_reasons": list(self.truncation_reasons),
            "ok": self.ok,
            "error": self.error,
        }


@dataclass(frozen=True)
class ChatOutcome:
    """Result of a (possibly retried) call."""

    text: str
    attempts: int
    truncation: TruncationReport
    records: tuple[CallRecord, ...]

    @property
    def ok(self) -> bool:
        return not self.truncation.truncated

    def as_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "attempts": self.attempts,
            "truncation": self.truncation.as_dict(),
            "records": [record.as_dict() for record in self.records],
        }


# ---------------------------------------------------------------------------
# 调用日志
# ---------------------------------------------------------------------------


class CallLogger(Protocol):
    """Minimal logging interface so callers can persist one record per attempt."""

    def log(self, record: CallRecord) -> None:  # pragma: no cover - protocol
        ...


class NullCallLogger:
    """Discards every record."""

    def log(self, record: CallRecord) -> None:
        return None


class InMemoryCallLogger:
    """Keeps records in memory; used by tests and dry runs."""

    def __init__(self) -> None:
        self._records: list[CallRecord] = []

    def log(self, record: CallRecord) -> None:
        self._records.append(record)

    @property
    def records(self) -> tuple[CallRecord, ...]:
        return tuple(self._records)

    def __len__(self) -> int:
        return len(self._records)

    def as_dicts(self) -> list[dict[str, Any]]:
        return [record.as_dict() for record in self._records]


NULL_LOGGER = NullCallLogger()


# ---------------------------------------------------------------------------
# 能力探测与截断检测
# ---------------------------------------------------------------------------


def _chat_signature(provider: Any) -> inspect.Signature | None:
    chat = getattr(provider, "chat", None)
    if chat is None or not callable(chat):
        return None
    try:
        return inspect.signature(chat)
    except (TypeError, ValueError):  # builtins or wrapped callables
        return None


def probe_capabilities(provider: Any) -> ProviderCapabilities:
    """Detect how (or whether) a provider accepts an output token budget."""
    signature = _chat_signature(provider)
    if signature is None:
        return ProviderCapabilities(
            has_chat=False,
            max_output_tokens=CAPABILITY_UNSUPPORTED,
            note="provider exposes no callable chat()",
        )
    parameters = signature.parameters
    if "max_output_tokens" in parameters:
        return ProviderCapabilities(
            has_chat=True,
            max_output_tokens=CAPABILITY_KWARG,
            note="chat() accepts max_output_tokens keyword",
        )
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return ProviderCapabilities(
            has_chat=True,
            max_output_tokens=CAPABILITY_KWARG,
            note="chat() accepts **kwargs; max_output_tokens is forwarded",
        )
    if isinstance(getattr(provider, "_max_output_tokens", None), int):
        return ProviderCapabilities(
            has_chat=True,
            max_output_tokens=CAPABILITY_ATTRIBUTE,
            note="chat() reads self._max_output_tokens; overridden per call and restored",
        )
    return ProviderCapabilities(
        has_chat=True,
        max_output_tokens=CAPABILITY_UNSUPPORTED,
        note="chat() neither accepts max_output_tokens nor reads a token attribute",
    )


def _json_balance(text: str) -> tuple[bool, str]:
    stack: list[str] = []
    pair = {"}": "{", "]": "[", ")": "("}
    in_string = False
    escaped = False
    for character in text:
        if in_string:
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                in_string = False
            continue
        if character == '"':
            in_string = True
        elif character in "{[(":
            stack.append(character)
        elif character in "}])":
            if not stack or stack[-1] != pair[character]:
                return False, f"unbalanced {character!r}"
            stack.pop()
    if in_string:
        return False, "unterminated string literal"
    if stack:
        return False, f"unclosed {stack[-1]!r}"
    return True, ""


def detect_truncation(text: str, *, max_output_tokens: int | None = None) -> TruncationReport:
    """Heuristically decide whether a response was cut off mid-generation."""
    if not isinstance(text, str):
        raise ScriptLLMError(f"text: expected string, got {type(text).__name__}")
    reasons: list[str] = []
    stripped = text.rstrip()
    balanced, detail = _json_balance(text)
    if not balanced:
        reasons.append(detail)
    if not stripped:
        reasons.append("empty response")
        ends_cleanly = False
    else:
        ends_cleanly = stripped[-1] not in ',:{([' and stripped[-1] != "\\"
        if not ends_cleanly:
            reasons.append(f"response ends with dangling {stripped[-1]!r}")
    if max_output_tokens:
        budget_chars = int(max_output_tokens * TRUNCATION_CHAR_PER_TOKEN * TRUNCATION_TAIL_RATIO)
        if len(text) >= budget_chars:
            reasons.append(
                f"length {len(text)} chars reached the {budget_chars}-char budget "
                f"implied by max_output_tokens={max_output_tokens}"
            )
    return TruncationReport(
        truncated=bool(reasons),
        reasons=tuple(reasons),
        json_balanced=balanced,
        ends_cleanly=ends_cleanly,
    )


# ---------------------------------------------------------------------------
# ScriptLLM
# ---------------------------------------------------------------------------


class ScriptLLM:
    """Thin adapter around an existing provider instance."""

    def __init__(
        self,
        provider: Any,
        *,
        max_output_tokens: int | None = DEFAULT_MAX_OUTPUT_TOKENS,
        logger: CallLogger | None = None,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
        provider_name: str = "",
    ) -> None:
        if max_output_tokens is not None:
            if isinstance(max_output_tokens, bool) or not isinstance(max_output_tokens, int):
                raise ScriptLLMError("max_output_tokens: expected integer or None")
            if not 1 <= max_output_tokens <= MAX_OUTPUT_TOKENS_CEILING:
                raise ScriptLLMError(
                    f"max_output_tokens: must be within [1, {MAX_OUTPUT_TOKENS_CEILING}], "
                    f"got {max_output_tokens}"
                )
        self._provider = provider
        self._max_output_tokens = max_output_tokens
        self._logger: CallLogger = logger if logger is not None else NULL_LOGGER
        self._sleep = sleep if sleep is not None else time.sleep
        self._clock = clock if clock is not None else time.perf_counter
        self._provider_name = provider_name or type(provider).__name__
        self._capabilities = probe_capabilities(provider)
        if not self._capabilities.has_chat:
            raise ScriptLLMCapabilityError(
                f"provider {self._provider_name!r} exposes no callable chat(); "
                "Script Studio requires chat(system, user, temperature)"
            )

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    @property
    def default_max_output_tokens(self) -> int | None:
        return self._max_output_tokens

    def assert_can_honour(self, max_output_tokens: int | None) -> str:
        """Return the capability to be used, or raise when the budget cannot be honoured."""
        if max_output_tokens is None:
            return CAPABILITY_INHERITED
        if self._capabilities.honours_max_output_tokens:
            return self._capabilities.max_output_tokens
        raise ScriptLLMCapabilityError(
            f"provider {self._provider_name!r} cannot honour max_output_tokens="
            f"{max_output_tokens} ({self._capabilities.note}); refusing to silently drop the budget"
        )

    # -- 内部调用 --------------------------------------------------------

    def _invoke(self, request: ChatRequest, budget: int | None, capability: str) -> str:
        if capability == CAPABILITY_KWARG and budget is not None:
            result = self._provider.chat(
                request.system,
                request.user,
                temperature=float(request.temperature),
                max_output_tokens=budget,
            )
        elif capability == CAPABILITY_ATTRIBUTE and budget is not None:
            original = getattr(self._provider, "_max_output_tokens")
            setattr(self._provider, "_max_output_tokens", budget)
            try:
                applied = getattr(self._provider, "_max_output_tokens")
                if applied != budget:
                    raise ScriptLLMCapabilityError(
                        f"provider {self._provider_name!r} ignored max_output_tokens="
                        f"{budget}; the attribute does not survive assignment"
                    )
                result = self._provider.chat(
                    request.system, request.user, temperature=float(request.temperature)
                )
            finally:
                setattr(self._provider, "_max_output_tokens", original)
        else:
            result = self._provider.chat(
                request.system, request.user, temperature=float(request.temperature)
            )
        if not isinstance(result, str):
            raise ScriptLLMError(
                f"provider {self._provider_name!r} returned {type(result).__name__}, expected str"
            )
        return result

    # -- 公开接口 --------------------------------------------------------

    def chat(self, request: ChatRequest, *, attempt: int = 1) -> tuple[str, CallRecord]:
        """Perform exactly one provider call and log it."""
        if not isinstance(request, ChatRequest):
            raise ScriptLLMError(f"request: expected ChatRequest, got {type(request).__name__}")
        budget = request.max_output_tokens
        if budget is None:
            budget = self._max_output_tokens
        capability = self.assert_can_honour(budget)
        started = self._clock()
        try:
            text = self._invoke(request, budget, capability)
        except Exception as error:  # noqa: BLE001 - log then re-raise unchanged
            elapsed_ms = int((self._clock() - started) * 1000)
            self._logger.log(
                CallRecord(
                    stage=request.stage,
                    provider=self._provider_name,
                    attempt=attempt,
                    temperature=float(request.temperature),
                    requested_max_output_tokens=budget,
                    capability=capability,
                    prompt_sha1=request.prompt_sha1,
                    out_chars=0,
                    elapsed_ms=elapsed_ms,
                    truncated=False,
                    truncation_reasons=(),
                    ok=False,
                    error=f"{type(error).__name__}: {error}",
                )
            )
            raise
        elapsed_ms = int((self._clock() - started) * 1000)
        report = detect_truncation(text, max_output_tokens=budget)
        record = CallRecord(
            stage=request.stage,
            provider=self._provider_name,
            attempt=attempt,
            temperature=float(request.temperature),
            requested_max_output_tokens=budget,
            capability=capability,
            prompt_sha1=request.prompt_sha1,
            out_chars=len(text),
            elapsed_ms=elapsed_ms,
            truncated=report.truncated,
            truncation_reasons=report.reasons,
            ok=not report.truncated,
        )
        self._logger.log(record)
        return text, record

    def chat_with_retries(
        self,
        request: ChatRequest,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        retry_on_truncation: bool = True,
        retry_backoff_sec: float = 0.0,
        raise_on_exhausted: bool = False,
    ) -> ChatOutcome:
        """Retry only when the response looks truncated.

        Provider exceptions are not retried here: transport retries stay the
        responsibility of the provider layer.
        """
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) or max_attempts < 1:
            raise ScriptLLMError("max_attempts: expected integer >= 1")
        if retry_backoff_sec < 0:
            raise ScriptLLMError("retry_backoff_sec: must be >= 0")
        records: list[CallRecord] = []
        text = ""
        report = TruncationReport(truncated=True, reasons=("no attempt executed",), json_balanced=False, ends_cleanly=False)
        attempt = 1
        while attempt <= max_attempts:
            text, record = self.chat(request, attempt=attempt)
            records.append(record)
            report = detect_truncation(
                text, max_output_tokens=record.requested_max_output_tokens
            )
            if not report.truncated or not retry_on_truncation:
                break
            if attempt < max_attempts and retry_backoff_sec:
                self._sleep(retry_backoff_sec)
            attempt += 1
        outcome = ChatOutcome(text=text, attempts=len(records), truncation=report, records=tuple(records))
        if raise_on_exhausted and outcome.truncation.truncated:
            raise ScriptLLMTruncationError(outcome.truncation.reasons, outcome.attempts)
        return outcome


def build_script_llm(
    provider_name: str = "gemini",
    *,
    max_output_tokens: int | None = DEFAULT_MAX_OUTPUT_TOKENS,
    logger: CallLogger | None = None,
    **provider_kwargs: Any,
) -> ScriptLLM:
    """Create a provider through the existing router and wrap it.

    Imported lazily so that importing this module never touches .env, SDKs or
    the network.
    """
    if not isinstance(provider_name, str) or not provider_name.strip():
        raise ScriptLLMError("provider_name: expected non-empty string")
    from story.router import create_story_provider  # local import by design

    provider = create_story_provider(provider_name.strip(), **provider_kwargs)
    return ScriptLLM(
        provider,
        max_output_tokens=max_output_tokens,
        logger=logger,
        provider_name=provider_name.strip(),
    )


__all__ = [
    "DEFAULT_MAX_OUTPUT_TOKENS",
    "DEFAULT_MAX_ATTEMPTS",
    "CAPABILITY_KWARG",
    "CAPABILITY_ATTRIBUTE",
    "CAPABILITY_UNSUPPORTED",
    "CAPABILITY_INHERITED",
    "ScriptLLMError",
    "ScriptLLMCapabilityError",
    "ScriptLLMTruncationError",
    "ChatRequest",
    "ChatOutcome",
    "CallRecord",
    "TruncationReport",
    "ProviderCapabilities",
    "CallLogger",
    "NullCallLogger",
    "InMemoryCallLogger",
    "ScriptLLM",
    "build_script_llm",
    "detect_truncation",
    "probe_capabilities",
]
