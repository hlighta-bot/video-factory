#!/usr/bin/env python3
"""Script Studio 六阶段数据契约与确定性校验。

Purpose:
    定义「原典分析 → 故事设计 → 故事初稿 → 审核 → 重写记录 → 最终校验」六个阶段的
    数据结构与校验规则，供后续编排层复用。

Canonical stages:
    SourceAnalysis  (01-source.json)
    StoryDesign     (02-design.json)
    StoryDraft      (03-draft.json)
    StoryReview     (04-review.json)
    RewriteLog      (rewrite-log.json)
    FinalValidation (06-validation.json)

Responsibilities:
    - 必需字段缺失、字段类型错误、数值越界时抛出带精确定位的明确异常。
    - 未知字段宽松容忍（便于人工改稿后重跑），必需字段缺失即硬失败。
    - 提供评分总分计算与通过判定（80 分门槛 + 开头/冲突/逻辑三维度各自 70% 下限）。
    - 提供英文旁白的时长与场景数量估算（不使用面向中文的 5 字符/秒口径）。

Non-goals:
    - 不调用 LLM 或网络，不读写仓库文件。
    - 不修改 story_schema.py，不产生或改写 story.json。
    - 不实现重试、编排、落盘（分别属于 llm / orchestrator 层）。
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

SUPPORTED_CONTRACT_VERSION = "1.0"

# ---------------------------------------------------------------------------
# 评分契约
# ---------------------------------------------------------------------------

DIMENSION_MAX_SCORES: dict[str, int] = {
    "hook": 15,
    "character": 15,
    "conflict": 20,
    "logic": 15,
    "emotion": 15,
    "climax": 10,
    "ending": 10,
}
DIMENSION_ORDER: tuple[str, ...] = tuple(DIMENSION_MAX_SCORES)
MANDATORY_DIMENSIONS: tuple[str, ...] = ("hook", "conflict", "logic")
PASS_TOTAL_SCORE = 80
MANDATORY_MIN_RATIO = 0.7
MAX_REWRITE_ROUNDS = 2

# ---------------------------------------------------------------------------
# 字数 / 段数 / 时长契约（英文旁白）
# ---------------------------------------------------------------------------

TARGET_WORDS_MIN = 450
TARGET_WORDS_MAX = 650
SEGMENT_WORDS_MIN = 8
SEGMENT_WORDS_MAX = 14
SEGMENT_COUNT_MIN = 40
SEGMENT_COUNT_MAX = 60
DURATION_MIN_SEC = 180.0
DURATION_MAX_SEC = 300.0
DESIGN_ACT_TARGET_WORDS_MIN = 60
DESIGN_ACT_TARGET_WORDS_MAX = 200
DESIGN_ACT_COUNT = 6
DRAFT_WORD_COUNT_TOLERANCE = 0.05
WORDS_PER_MINUTE_ASSUMED = 155.0
SEGMENT_PAUSE_SEC = 0.25
DEFAULT_SCENE_TARGET_MS = 8000

# ---------------------------------------------------------------------------
# 枚举契约
# ---------------------------------------------------------------------------

CHARACTER_ROLES: tuple[str, ...] = ("protagonist", "antagonist", "ally", "mentor", "other")
PLOT_BEAT_SOURCES: tuple[str, ...] = ("canonical", "invented")
PLOT_ACTS: tuple[str, ...] = ("setup", "inciting", "rising", "climax", "resolution")
DESIGN_ACT_NAMES: tuple[str, ...] = ("hook", "inciting", "rising-1", "rising-2", "climax", "resolution")
FIX_SEVERITIES: tuple[str, ...] = ("high", "med", "low")
FACT_CATEGORIES: tuple[str, ...] = ("confirmed", "version_dependent", "uncertain")
CHECK_KEYS: tuple[str, ...] = (
    "schema",
    "word_range",
    "segment_range",
    "logic",
    "canon_coverage",
    "format",
)
CHECK_STATES: tuple[str, ...] = ("pass", "fail", "warn")


# ---------------------------------------------------------------------------
# 异常
# ---------------------------------------------------------------------------


class ScriptContractError(ValueError):
    """Base error for every Script Studio contract violation."""

    def __init__(self, location: str, problem: str) -> None:
        self.location = location
        self.problem = problem
        super().__init__(f"{location}: {problem}")


class MissingFieldError(ScriptContractError):
    """A required field is absent."""


class FieldTypeError(ScriptContractError):
    """A field carries the wrong Python type."""


class FieldRangeError(ScriptContractError):
    """A numeric or enumerated field falls outside its allowed range."""


class InconsistentDataError(ScriptContractError):
    """Two fields that must agree contradict each other."""


# ---------------------------------------------------------------------------
# 基础校验工具
# ---------------------------------------------------------------------------


def _mapping(value: Any, location: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise FieldTypeError(location, f"expected object, got {type(value).__name__}")
    return value


def _required(mapping: Mapping[str, Any], key: str, location: str) -> Any:
    if key not in mapping:
        raise MissingFieldError(f"{location}.{key}", "required")
    return mapping[key]


def _text(value: Any, location: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise FieldTypeError(location, f"expected string, got {type(value).__name__}")
    stripped = value.strip()
    if not stripped and not allow_empty:
        raise FieldRangeError(location, "expected non-empty string")
    return stripped


def _integer(
    value: Any,
    location: str,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise FieldTypeError(location, f"expected integer, got {type(value).__name__}")
    if minimum is not None and value < minimum:
        raise FieldRangeError(location, f"must be >= {minimum}, got {value}")
    if maximum is not None and value > maximum:
        raise FieldRangeError(location, f"must be <= {maximum}, got {value}")
    return value


def _number(
    value: Any,
    location: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FieldTypeError(location, f"expected number, got {type(value).__name__}")
    result = float(value)
    if minimum is not None and result < minimum:
        raise FieldRangeError(location, f"must be >= {minimum}, got {result}")
    if maximum is not None and result > maximum:
        raise FieldRangeError(location, f"must be <= {maximum}, got {result}")
    return result


def _boolean(value: Any, location: str) -> bool:
    if not isinstance(value, bool):
        raise FieldTypeError(location, f"expected boolean, got {type(value).__name__}")
    return value


def _sequence(
    value: Any,
    location: str,
    *,
    min_items: int = 0,
    max_items: int | None = None,
) -> list[Any]:
    if not isinstance(value, (list, tuple)):
        raise FieldTypeError(location, f"expected array, got {type(value).__name__}")
    items = list(value)
    if len(items) < min_items:
        raise FieldRangeError(location, f"expected at least {min_items} item(s), got {len(items)}")
    if max_items is not None and len(items) > max_items:
        raise FieldRangeError(location, f"expected at most {max_items} item(s), got {len(items)}")
    return items


def _text_list(
    value: Any,
    location: str,
    *,
    min_items: int = 0,
    allow_empty_items: bool = False,
) -> tuple[str, ...]:
    items = _sequence(value, location, min_items=min_items)
    result: list[str] = []
    for index, item in enumerate(items):
        result.append(_text(item, f"{location}[{index}]", allow_empty=allow_empty_items))
    return tuple(result)


def _enum(value: Any, location: str, allowed: Iterable[str]) -> str:
    allowed_tuple = tuple(allowed)
    text = _text(value, location)
    if text not in allowed_tuple:
        raise FieldRangeError(location, f"expected one of {list(allowed_tuple)}, got {text!r}")
    return text


def _check_version(mapping: Mapping[str, Any], location: str) -> str:
    raw = _required(mapping, "version", location)
    version = _text(raw, f"{location}.version")
    if version != SUPPORTED_CONTRACT_VERSION:
        raise FieldRangeError(
            f"{location}.version",
            f"unsupported contract version {version!r}, expected {SUPPORTED_CONTRACT_VERSION!r}",
        )
    return version


def count_words(text: str) -> int:
    """Count words using whitespace tokenization (English narration)."""
    if not isinstance(text, str):
        raise FieldTypeError("text", f"expected string, got {type(text).__name__}")
    return len([word for word in text.split() if word.strip()])


# ---------------------------------------------------------------------------
# 评分：总分、维度下限、通过判定
# ---------------------------------------------------------------------------


def compute_total_score(scores: Mapping[str, int]) -> int:
    """Sum dimension scores, requiring every canonical dimension exactly once."""
    if not isinstance(scores, Mapping):
        raise FieldTypeError("scores", f"expected object, got {type(scores).__name__}")
    missing = [name for name in DIMENSION_ORDER if name not in scores]
    if missing:
        raise MissingFieldError("scores." + ",".join(missing), "required dimension score(s)")
    unknown = [name for name in scores if name not in DIMENSION_MAX_SCORES]
    if unknown:
        raise FieldRangeError("scores." + ",".join(sorted(unknown)), "unknown dimension(s)")
    total = 0
    for name in DIMENSION_ORDER:
        maximum = DIMENSION_MAX_SCORES[name]
        total += _integer(scores[name], f"scores.{name}", minimum=0, maximum=maximum)
    return total


def dimension_ratio_ok(score: int, maximum: int, threshold: float = MANDATORY_MIN_RATIO) -> bool:
    """True when ``score / maximum`` reaches ``threshold`` (default 70%)."""
    maximum_int = _integer(maximum, "maximum", minimum=1)
    score_int = _integer(score, "score", minimum=0, maximum=maximum_int)
    if not 0.0 <= threshold <= 1.0:
        raise FieldRangeError("threshold", f"must be within [0, 1], got {threshold}")
    return (score_int / maximum_int) >= (threshold - 1e-9)


@dataclass(frozen=True)
class PassEvaluation:
    """Deterministic verdict for a review result."""

    total_score: int
    passed: bool
    failing_dimensions: tuple[str, ...]
    hard_fail: bool
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_score": self.total_score,
            "passed": self.passed,
            "failing_dimensions": list(self.failing_dimensions),
            "hard_fail": self.hard_fail,
            "reasons": list(self.reasons),
        }


def evaluate_pass(scores: Mapping[str, int], *, hard_fail: bool = False) -> PassEvaluation:
    """Apply the 80-point gate plus the 70% floor on hook/conflict/logic."""
    if not isinstance(hard_fail, bool):
        raise FieldTypeError("hard_fail", f"expected boolean, got {type(hard_fail).__name__}")
    total = compute_total_score(scores)
    failing = tuple(
        name
        for name in MANDATORY_DIMENSIONS
        if not dimension_ratio_ok(scores[name], DIMENSION_MAX_SCORES[name])
    )
    reasons: list[str] = []
    if total < PASS_TOTAL_SCORE:
        reasons.append(f"total_score {total} below pass threshold {PASS_TOTAL_SCORE}")
    for name in failing:
        reasons.append(
            f"mandatory dimension {name!r} below {int(MANDATORY_MIN_RATIO * 100)}% "
            f"({scores[name]}/{DIMENSION_MAX_SCORES[name]})"
        )
    if hard_fail:
        reasons.append("hard_fail raised: severe canon violation or logical contradiction")
    return PassEvaluation(
        total_score=total,
        passed=not reasons,
        failing_dimensions=failing,
        hard_fail=hard_fail,
        reasons=tuple(reasons),
    )


# ---------------------------------------------------------------------------
# 时长 / 场景数量估算（英文口径）
# ---------------------------------------------------------------------------


def estimate_duration_seconds(word_count: int, segment_count: int) -> float:
    """Estimate narration duration in seconds for English text.

    Uses the assumed narration rate plus inter-segment pauses. This is a
    planning estimate only; the real timeline is still derived from TTS
    measurements downstream.
    """
    words = _integer(word_count, "word_count", minimum=0)
    segments = _integer(segment_count, "segment_count", minimum=0)
    spoken = words / WORDS_PER_MINUTE_ASSUMED * 60.0
    pauses = max(0, segments - 1) * SEGMENT_PAUSE_SEC
    return round(spoken + pauses, 3)


def estimate_scene_count(duration_sec: float, *, target_scene_ms: int = DEFAULT_SCENE_TARGET_MS) -> int:
    """Estimate how many scenes (and therefore images) a duration implies."""
    seconds = _number(duration_sec, "duration_sec", minimum=0.0)
    target_ms = _integer(target_scene_ms, "target_scene_ms", minimum=1)
    return max(1, math.ceil(seconds * 1000.0 / target_ms))


# ---------------------------------------------------------------------------
# 阶段一：原典分析
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SourceAnalysis:
    """Stage 1 output: what the source material says, separated by evidence level."""

    version: str
    topic: str
    title_candidates: tuple[str, ...]
    facts: dict[str, list[str]]
    culture: dict[str, str]
    characters: tuple[dict[str, Any], ...]
    relationships: tuple[dict[str, Any], ...]
    world: dict[str, Any]
    plot_beats: tuple[dict[str, Any], ...]
    conflict: dict[str, str]
    climax: str
    ending: str
    must_keep: tuple[str, ...]
    may_change: tuple[str, ...]
    forbidden: tuple[str, ...]
    source_notes: str

    @property
    def character_ids(self) -> tuple[str, ...]:
        return tuple(str(character["id"]) for character in self.characters)

    @classmethod
    def from_dict(cls, data: Any, *, location: str = "source") -> "SourceAnalysis":
        mapping = _mapping(data, location)
        version = _check_version(mapping, location)
        topic = _text(_required(mapping, "topic", location), f"{location}.topic")
        title_candidates = _text_list(
            _required(mapping, "title_candidates", location),
            f"{location}.title_candidates",
            min_items=1,
        )

        facts_raw = _mapping(_required(mapping, "facts", location), f"{location}.facts")
        facts: dict[str, list[str]] = {}
        for category in FACT_CATEGORIES:
            facts[category] = list(
                _text_list(
                    _required(facts_raw, category, f"{location}.facts"),
                    f"{location}.facts.{category}",
                )
            )
        if not any(facts[category] for category in FACT_CATEGORIES):
            raise FieldRangeError(
                f"{location}.facts",
                "at least one confirmed / version_dependent / uncertain item is required",
            )

        culture_raw = _mapping(_required(mapping, "culture", location), f"{location}.culture")
        culture: dict[str, str] = {}
        for key in ("setting", "era", "region"):
            culture[key] = _text(
                _required(culture_raw, key, f"{location}.culture"),
                f"{location}.culture.{key}",
                allow_empty=True,
            )

        raw_characters = _sequence(
            _required(mapping, "characters", location), f"{location}.characters", min_items=2
        )
        characters: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for index, entry in enumerate(raw_characters):
            item_location = f"{location}.characters[{index}]"
            item = _mapping(entry, item_location)
            character_id = _text(_required(item, "id", item_location), f"{item_location}.id")
            if character_id in seen_ids:
                raise InconsistentDataError(f"{item_location}.id", f"duplicate character id {character_id!r}")
            seen_ids.add(character_id)
            characters.append(
                {
                    "id": character_id,
                    "name": _text(_required(item, "name", item_location), f"{item_location}.name"),
                    "role": _enum(
                        _required(item, "role", item_location), f"{item_location}.role", CHARACTER_ROLES
                    ),
                    "traits": list(
                        _text_list(_required(item, "traits", item_location), f"{item_location}.traits", min_items=1)
                    ),
                    "goal": _text(_required(item, "goal", item_location), f"{item_location}.goal"),
                    "fear": _text(
                        _required(item, "fear", item_location), f"{item_location}.fear", allow_empty=True
                    ),
                }
            )

        raw_relationships = _sequence(
            _required(mapping, "relationships", location), f"{location}.relationships"
        )
        relationships: list[dict[str, str]] = []
        for index, entry in enumerate(raw_relationships):
            item_location = f"{location}.relationships[{index}]"
            item = _mapping(entry, item_location)
            source_id = _text(_required(item, "from", item_location), f"{item_location}.from")
            target_id = _text(_required(item, "to", item_location), f"{item_location}.to")
            for side, reference in (("from", source_id), ("to", target_id)):
                if reference not in seen_ids:
                    raise InconsistentDataError(
                        f"{item_location}.{side}", f"references unknown character id {reference!r}"
                    )
            relationships.append(
                {
                    "from": source_id,
                    "to": target_id,
                    "relation": _text(_required(item, "relation", item_location), f"{item_location}.relation"),
                    "tension": _text(
                        _required(item, "tension", item_location), f"{item_location}.tension", allow_empty=True
                    ),
                }
            )

        world_raw = _mapping(_required(mapping, "world", location), f"{location}.world")
        world = {
            "rules": list(
                _text_list(_required(world_raw, "rules", f"{location}.world"), f"{location}.world.rules", min_items=1)
            ),
            "stakes_global": _text(
                _required(world_raw, "stakes_global", f"{location}.world"), f"{location}.world.stakes_global"
            ),
        }

        raw_beats = _sequence(_required(mapping, "plot_beats", location), f"{location}.plot_beats", min_items=5)
        plot_beats: list[dict[str, Any]] = []
        seen_beat_ids: set[str] = set()
        for index, entry in enumerate(raw_beats):
            item_location = f"{location}.plot_beats[{index}]"
            item = _mapping(entry, item_location)
            beat_id = _text(_required(item, "id", item_location), f"{item_location}.id")
            if beat_id in seen_beat_ids:
                raise InconsistentDataError(f"{item_location}.id", f"duplicate plot beat id {beat_id!r}")
            seen_beat_ids.add(beat_id)
            plot_beats.append(
                {
                    "id": beat_id,
                    "act": _enum(_required(item, "act", item_location), f"{item_location}.act", PLOT_ACTS),
                    "summary": _text(_required(item, "summary", item_location), f"{item_location}.summary"),
                    "source": _enum(
                        _required(item, "source", item_location),
                        f"{item_location}.source",
                        PLOT_BEAT_SOURCES,
                    ),
                }
            )

        conflict_raw = _mapping(_required(mapping, "conflict", location), f"{location}.conflict")
        conflict = {
            "external": _text(
                _required(conflict_raw, "external", f"{location}.conflict"), f"{location}.conflict.external"
            ),
            "internal": _text(
                _required(conflict_raw, "internal", f"{location}.conflict"),
                f"{location}.conflict.internal",
                allow_empty=True,
            ),
            "opposing_force": _text(
                _required(conflict_raw, "opposing_force", f"{location}.conflict"),
                f"{location}.conflict.opposing_force",
            ),
        }

        climax = _text(_required(mapping, "climax", location), f"{location}.climax")
        ending = _text(_required(mapping, "ending", location), f"{location}.ending")
        must_keep = _text_list(_required(mapping, "must_keep", location), f"{location}.must_keep", min_items=3)
        may_change = _text_list(_required(mapping, "may_change", location), f"{location}.may_change")
        forbidden = _text_list(_required(mapping, "forbidden", location), f"{location}.forbidden")
        source_notes = _text(
            _required(mapping, "source_notes", location), f"{location}.source_notes", allow_empty=True
        )

        return cls(
            version=version,
            topic=topic,
            title_candidates=title_candidates,
            facts=facts,
            culture=culture,
            characters=tuple(characters),
            relationships=tuple(relationships),
            world=world,
            plot_beats=tuple(plot_beats),
            conflict=conflict,
            climax=climax,
            ending=ending,
            must_keep=must_keep,
            may_change=may_change,
            forbidden=forbidden,
            source_notes=source_notes,
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(
            {
                "version": self.version,
                "topic": self.topic,
                "title_candidates": list(self.title_candidates),
                "facts": {name: list(items) for name, items in self.facts.items()},
                "culture": dict(self.culture),
                "characters": list(self.characters),
                "relationships": list(self.relationships),
                "world": self.world,
                "plot_beats": list(self.plot_beats),
                "conflict": dict(self.conflict),
                "climax": self.climax,
                "ending": self.ending,
                "must_keep": list(self.must_keep),
                "may_change": list(self.may_change),
                "forbidden": list(self.forbidden),
                "source_notes": self.source_notes,
            }
        )


# ---------------------------------------------------------------------------
# 阶段二：故事设计（六幕）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DesignAct:
    """One act of the six-act design skeleton."""

    act: int
    name: str
    goal: str
    beats: tuple[str, ...]
    turn: str
    target_words: int

    @classmethod
    def from_dict(cls, data: Any, *, location: str = "design.acts") -> "DesignAct":
        mapping = _mapping(data, location)
        return cls(
            act=_integer(
                _required(mapping, "act", location),
                f"{location}.act",
                minimum=1,
                maximum=DESIGN_ACT_COUNT,
            ),
            name=_enum(_required(mapping, "name", location), f"{location}.name", DESIGN_ACT_NAMES),
            goal=_text(_required(mapping, "goal", location), f"{location}.goal"),
            beats=_text_list(_required(mapping, "beats", location), f"{location}.beats", min_items=1),
            turn=_text(_required(mapping, "turn", location), f"{location}.turn"),
            target_words=_integer(
                _required(mapping, "target_words", location),
                f"{location}.target_words",
                minimum=DESIGN_ACT_TARGET_WORDS_MIN,
                maximum=DESIGN_ACT_TARGET_WORDS_MAX,
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "act": self.act,
            "name": self.name,
            "goal": self.goal,
            "beats": list(self.beats),
            "turn": self.turn,
            "target_words": self.target_words,
        }


@dataclass(frozen=True)
class StoryDesign:
    """Stage 2 output: six-act dramatic skeleton with an explicit word budget."""

    version: str
    logline: str
    theme: str
    protagonist: dict[str, Any]
    antagonist: dict[str, Any] | None
    conflict_escalation: tuple[dict[str, Any], ...]
    stakes: dict[str, str]
    hooks: dict[str, str]
    acts: tuple[DesignAct, ...]
    visual_anchors: tuple[str, ...]
    word_budget: dict[str, int]

    @property
    def total_target_words(self) -> int:
        return sum(act.target_words for act in self.acts)

    @classmethod
    def from_dict(
        cls,
        data: Any,
        *,
        location: str = "design",
        source: SourceAnalysis | None = None,
    ) -> "StoryDesign":
        mapping = _mapping(data, location)
        version = _check_version(mapping, location)
        logline = _text(_required(mapping, "logline", location), f"{location}.logline")
        theme = _text(_required(mapping, "theme", location), f"{location}.theme")

        protagonist_raw = _mapping(
            _required(mapping, "protagonist", location), f"{location}.protagonist"
        )
        arc_raw = _mapping(
            _required(protagonist_raw, "arc", f"{location}.protagonist"),
            f"{location}.protagonist.arc",
        )
        protagonist = {
            "id": _text(
                _required(protagonist_raw, "id", f"{location}.protagonist"),
                f"{location}.protagonist.id",
            ),
            "want": _text(
                _required(protagonist_raw, "want", f"{location}.protagonist"),
                f"{location}.protagonist.want",
            ),
            "need": _text(
                _required(protagonist_raw, "need", f"{location}.protagonist"),
                f"{location}.protagonist.need",
            ),
            "flaw": _text(
                _required(protagonist_raw, "flaw", f"{location}.protagonist"),
                f"{location}.protagonist.flaw",
            ),
            "arc": {
                "from": _text(
                    _required(arc_raw, "from", f"{location}.protagonist.arc"),
                    f"{location}.protagonist.arc.from",
                ),
                "to": _text(
                    _required(arc_raw, "to", f"{location}.protagonist.arc"),
                    f"{location}.protagonist.arc.to",
                ),
            },
        }

        antagonist_raw = _required(mapping, "antagonist", location)
        antagonist: dict[str, Any] | None
        if antagonist_raw is None:
            antagonist = None
        else:
            antagonist_mapping = _mapping(antagonist_raw, f"{location}.antagonist")
            antagonist = {
                "id": _text(
                    _required(antagonist_mapping, "id", f"{location}.antagonist"),
                    f"{location}.antagonist.id",
                ),
                "want": _text(
                    _required(antagonist_mapping, "want", f"{location}.antagonist"),
                    f"{location}.antagonist.want",
                ),
                "why_sympathetic": _text(
                    _required(antagonist_mapping, "why_sympathetic", f"{location}.antagonist"),
                    f"{location}.antagonist.why_sympathetic",
                ),
            }

        raw_escalation = _sequence(
            _required(mapping, "conflict_escalation", location),
            f"{location}.conflict_escalation",
            min_items=3,
        )
        conflict_escalation: list[dict[str, Any]] = []
        for index, entry in enumerate(raw_escalation):
            item_location = f"{location}.conflict_escalation[{index}]"
            item = _mapping(entry, item_location)
            level = _integer(_required(item, "level", item_location), f"{item_location}.level", minimum=1)
            if level != index + 1:
                raise InconsistentDataError(
                    f"{item_location}.level", f"expected consecutive level {index + 1}, got {level}"
                )
            conflict_escalation.append(
                {
                    "level": level,
                    "beat": _text(_required(item, "beat", item_location), f"{item_location}.beat"),
                    "cost": _text(_required(item, "cost", item_location), f"{item_location}.cost"),
                }
            )

        stakes_raw = _mapping(_required(mapping, "stakes", location), f"{location}.stakes")
        stakes = {
            key: _text(_required(stakes_raw, key, f"{location}.stakes"), f"{location}.stakes.{key}")
            for key in ("personal", "social", "deadline")
        }

        hooks_raw = _mapping(_required(mapping, "hooks", location), f"{location}.hooks")
        hooks = {
            key: _text(_required(hooks_raw, key, f"{location}.hooks"), f"{location}.hooks.{key}")
            for key in ("cold_open", "open_question")
        }

        raw_acts = _sequence(
            _required(mapping, "acts", location),
            f"{location}.acts",
            min_items=DESIGN_ACT_COUNT,
            max_items=DESIGN_ACT_COUNT,
        )
        acts: list[DesignAct] = []
        for index, entry in enumerate(raw_acts):
            act = DesignAct.from_dict(entry, location=f"{location}.acts[{index}]")
            if act.act != index + 1:
                raise InconsistentDataError(
                    f"{location}.acts[{index}].act", f"expected consecutive act {index + 1}, got {act.act}"
                )
            acts.append(act)

        visual_anchors = _text_list(
            _required(mapping, "visual_anchors", location), f"{location}.visual_anchors", min_items=6
        )

        budget_raw = _mapping(_required(mapping, "word_budget", location), f"{location}.word_budget")
        word_budget = {
            "total_min": _integer(
                _required(budget_raw, "total_min", f"{location}.word_budget"),
                f"{location}.word_budget.total_min",
                minimum=TARGET_WORDS_MIN,
            ),
            "total_max": _integer(
                _required(budget_raw, "total_max", f"{location}.word_budget"),
                f"{location}.word_budget.total_max",
                maximum=TARGET_WORDS_MAX,
            ),
        }
        if word_budget["total_min"] >= word_budget["total_max"]:
            raise InconsistentDataError(
                f"{location}.word_budget", "total_min must be smaller than total_max"
            )

        total_target_words = sum(act.target_words for act in acts)
        if not TARGET_WORDS_MIN <= total_target_words <= TARGET_WORDS_MAX:
            raise FieldRangeError(
                f"{location}.acts",
                f"summed target_words {total_target_words} outside [{TARGET_WORDS_MIN}, {TARGET_WORDS_MAX}]",
            )
        if not word_budget["total_min"] <= total_target_words <= word_budget["total_max"]:
            raise InconsistentDataError(
                f"{location}.acts",
                f"summed target_words {total_target_words} outside word_budget "
                f"[{word_budget['total_min']}, {word_budget['total_max']}]",
            )

        if source is not None:
            if not isinstance(source, SourceAnalysis):
                raise FieldTypeError("source", f"expected SourceAnalysis, got {type(source).__name__}")
            known_ids = set(source.character_ids)
            for label, cast_member in (("protagonist", protagonist), ("antagonist", antagonist)):
                if cast_member is None:
                    continue
                if cast_member["id"] not in known_ids:
                    raise InconsistentDataError(
                        f"{location}.{label}.id",
                        f"references unknown character id {cast_member['id']!r} from stage 1",
                    )

        return cls(
            version=version,
            logline=logline,
            theme=theme,
            protagonist=protagonist,
            antagonist=antagonist,
            conflict_escalation=tuple(conflict_escalation),
            stakes=stakes,
            hooks=hooks,
            acts=tuple(acts),
            visual_anchors=visual_anchors,
            word_budget=word_budget,
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(
            {
                "version": self.version,
                "logline": self.logline,
                "theme": self.theme,
                "protagonist": self.protagonist,
                "antagonist": self.antagonist,
                "conflict_escalation": list(self.conflict_escalation),
                "stakes": dict(self.stakes),
                "hooks": dict(self.hooks),
                "acts": [act.to_dict() for act in self.acts],
                "visual_anchors": list(self.visual_anchors),
                "word_budget": dict(self.word_budget),
            }
        )


# ---------------------------------------------------------------------------
# 阶段三：故事初稿
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DraftAct:
    """One act of the drafted narration."""

    act: int
    narration: str
    word_count: int

    @classmethod
    def from_dict(cls, data: Any, *, location: str = "draft.acts") -> "DraftAct":
        mapping = _mapping(data, location)
        narration = _text(_required(mapping, "narration", location), f"{location}.narration")
        return cls(
            act=_integer(_required(mapping, "act", location), f"{location}.act", minimum=1),
            narration=narration,
            word_count=_integer(
                _required(mapping, "word_count", location), f"{location}.word_count", minimum=1
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"act": self.act, "narration": self.narration, "word_count": self.word_count}


@dataclass(frozen=True)
class DraftSegment:
    """One narration segment; segment granularity later drives SRT cues and scenes."""

    text: str
    act: int

    @classmethod
    def from_dict(cls, data: Any, *, location: str = "draft.segments") -> "DraftSegment":
        mapping = _mapping(data, location)
        text = _text(_required(mapping, "text", location), f"{location}.text")
        words = count_words(text)
        if not SEGMENT_WORDS_MIN <= words <= SEGMENT_WORDS_MAX:
            raise FieldRangeError(
                f"{location}.text",
                f"expected {SEGMENT_WORDS_MIN}-{SEGMENT_WORDS_MAX} words per segment, got {words}",
            )
        return cls(
            text=text,
            act=_integer(_required(mapping, "act", location), f"{location}.act", minimum=1),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "act": self.act}


@dataclass(frozen=True)
class StoryDraft:
    """Stage 3 output: full 450-650 word English narration split into segments."""

    version: str
    title: str
    acts: tuple[DraftAct, ...]
    segments: tuple[DraftSegment, ...]
    word_count: int
    narration_plain: str

    @property
    def actual_word_count(self) -> int:
        return sum(count_words(act.narration) for act in self.acts)

    @classmethod
    def from_dict(cls, data: Any, *, location: str = "draft") -> "StoryDraft":
        mapping = _mapping(data, location)
        version = _check_version(mapping, location)
        title = _text(_required(mapping, "title", location), f"{location}.title")

        raw_acts = _sequence(_required(mapping, "acts", location), f"{location}.acts", min_items=1)
        acts: list[DraftAct] = []
        act_numbers: list[int] = []
        for index, entry in enumerate(raw_acts):
            act = DraftAct.from_dict(entry, location=f"{location}.acts[{index}]")
            if act.act != index + 1:
                raise InconsistentDataError(
                    f"{location}.acts[{index}].act", f"expected consecutive act {index + 1}, got {act.act}"
                )
            acts.append(act)
            act_numbers.append(act.act)

        raw_segments = _sequence(
            _required(mapping, "segments", location), f"{location}.segments", min_items=1
        )
        segments: list[DraftSegment] = []
        for index, entry in enumerate(raw_segments):
            segment = DraftSegment.from_dict(entry, location=f"{location}.segments[{index}]")
            if segment.act not in act_numbers:
                raise InconsistentDataError(
                    f"{location}.segments[{index}].act",
                    f"references unknown act {segment.act}",
                )
            segments.append(segment)

        word_count = _integer(
            _required(mapping, "word_count", location),
            f"{location}.word_count",
            minimum=TARGET_WORDS_MIN,
            maximum=TARGET_WORDS_MAX,
        )
        narration_plain = _text(
            _required(mapping, "narration_plain", location), f"{location}.narration_plain"
        )

        actual = sum(count_words(act.narration) for act in acts)
        if actual:
            drift = abs(actual - word_count) / max(actual, 1)
            if drift > DRAFT_WORD_COUNT_TOLERANCE:
                raise InconsistentDataError(
                    f"{location}.word_count",
                    f"declared {word_count} deviates from actual {actual} by more than "
                    f"{int(DRAFT_WORD_COUNT_TOLERANCE * 100)}%",
                )

        return cls(
            version=version,
            title=title,
            acts=tuple(acts),
            segments=tuple(segments),
            word_count=word_count,
            narration_plain=narration_plain,
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(
            {
                "version": self.version,
                "title": self.title,
                "acts": [act.to_dict() for act in self.acts],
                "segments": [segment.to_dict() for segment in self.segments],
                "word_count": self.word_count,
                "narration_plain": self.narration_plain,
            }
        )


# ---------------------------------------------------------------------------
# 阶段四：故事审核
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DimensionScore:
    """Score of one review dimension."""

    name: str
    score: int
    maximum: int
    comments: tuple[str, ...]

    @property
    def ratio(self) -> float:
        return self.score / self.maximum

    @classmethod
    def from_dict(cls, name: str, data: Any, *, location: str = "review.dimensions") -> "DimensionScore":
        expected_max = DIMENSION_MAX_SCORES[name]
        mapping = _mapping(data, location)
        maximum = _integer(
            _required(mapping, "max", location), f"{location}.max", minimum=1, maximum=expected_max
        )
        if maximum != expected_max:
            raise InconsistentDataError(
                f"{location}.max", f"dimension {name!r} must use max {expected_max}, got {maximum}"
            )
        return cls(
            name=name,
            score=_integer(
                _required(mapping, "score", location), f"{location}.score", minimum=0, maximum=expected_max
            ),
            maximum=maximum,
            comments=_text_list(_required(mapping, "comments", location), f"{location}.comments"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "max": self.maximum,
            "comments": list(self.comments),
        }


@dataclass(frozen=True)
class PriorityFix:
    """A single actionable rewrite instruction produced by the editor."""

    id: str
    severity: str
    dimension: str
    problem: str
    suggestion: str
    quote: str = ""

    @classmethod
    def from_dict(cls, data: Any, *, location: str = "review.priority_fixes") -> "PriorityFix":
        mapping = _mapping(data, location)
        return cls(
            id=_text(_required(mapping, "id", location), f"{location}.id"),
            severity=_enum(_required(mapping, "severity", location), f"{location}.severity", FIX_SEVERITIES),
            dimension=_enum(
                _required(mapping, "dimension", location), f"{location}.dimension", DIMENSION_ORDER
            ),
            problem=_text(_required(mapping, "problem", location), f"{location}.problem"),
            suggestion=_text(_required(mapping, "suggestion", location), f"{location}.suggestion"),
            quote=_text(_required(mapping, "quote", location), f"{location}.quote", allow_empty=True),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "severity": self.severity,
            "dimension": self.dimension,
            "problem": self.problem,
            "suggestion": self.suggestion,
            "quote": self.quote,
        }


@dataclass(frozen=True)
class StoryReview:
    """Stage 4 output: scores, verdict and rewrite instructions (no rewriting)."""

    version: str
    dimensions: dict[str, DimensionScore]
    total_score: int
    passed: bool
    hard_fail: bool
    canon_violations: tuple[str, ...]
    priority_fixes: tuple[PriorityFix, ...]
    strengths: tuple[str, ...]

    @property
    def scores(self) -> dict[str, int]:
        return {name: dimension.score for name, dimension in self.dimensions.items()}

    @classmethod
    def from_dict(cls, data: Any, *, location: str = "review") -> "StoryReview":
        mapping = _mapping(data, location)
        version = _check_version(mapping, location)

        dimensions_raw = _mapping(_required(mapping, "dimensions", location), f"{location}.dimensions")
        missing = [name for name in DIMENSION_ORDER if name not in dimensions_raw]
        if missing:
            raise MissingFieldError(f"{location}.dimensions.{','.join(missing)}", "required dimension(s)")
        unknown = [name for name in dimensions_raw if name not in DIMENSION_MAX_SCORES]
        if unknown:
            raise FieldRangeError(
                f"{location}.dimensions.{','.join(sorted(unknown))}", "unknown dimension(s)"
            )
        dimensions: dict[str, DimensionScore] = {}
        for name in DIMENSION_ORDER:
            dimensions[name] = DimensionScore.from_dict(
                name, dimensions_raw[name], location=f"{location}.dimensions.{name}"
            )

        total_score = _integer(
            _required(mapping, "total_score", location), f"{location}.total_score", minimum=0, maximum=100
        )
        passed = _boolean(_required(mapping, "pass", location), f"{location}.pass")
        hard_fail = _boolean(_required(mapping, "hard_fail", location), f"{location}.hard_fail")
        canon_violations = _text_list(
            _required(mapping, "canon_violations", location), f"{location}.canon_violations"
        )

        raw_fixes = _sequence(_required(mapping, "priority_fixes", location), f"{location}.priority_fixes")
        priority_fixes: list[PriorityFix] = []
        seen_ids: set[str] = set()
        for index, entry in enumerate(raw_fixes):
            fix = PriorityFix.from_dict(entry, location=f"{location}.priority_fixes[{index}]")
            if fix.id in seen_ids:
                raise InconsistentDataError(
                    f"{location}.priority_fixes[{index}].id", f"duplicate fix id {fix.id!r}"
                )
            seen_ids.add(fix.id)
            priority_fixes.append(fix)

        strengths = _text_list(_required(mapping, "strengths", location), f"{location}.strengths")

        evaluation = evaluate_pass(
            {name: dimension.score for name, dimension in dimensions.items()}, hard_fail=hard_fail
        )
        if total_score != evaluation.total_score:
            raise InconsistentDataError(
                f"{location}.total_score",
                f"declared {total_score} does not match summed dimension scores {evaluation.total_score}",
            )
        if passed != evaluation.passed:
            raise InconsistentDataError(
                f"{location}.pass",
                "declared verdict does not match deterministic evaluation "
                f"({'; '.join(evaluation.reasons) or 'all gates satisfied'})",
            )

        return cls(
            version=version,
            dimensions=dimensions,
            total_score=total_score,
            passed=passed,
            hard_fail=hard_fail,
            canon_violations=canon_violations,
            priority_fixes=tuple(priority_fixes),
            strengths=strengths,
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(
            {
                "version": self.version,
                "dimensions": {name: dimension.to_dict() for name, dimension in self.dimensions.items()},
                "total_score": self.total_score,
                "pass": self.passed,
                "hard_fail": self.hard_fail,
                "canon_violations": list(self.canon_violations),
                "priority_fixes": [fix.to_dict() for fix in self.priority_fixes],
                "strengths": list(self.strengths),
            }
        )


# ---------------------------------------------------------------------------
# 阶段五：重写记录
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RewriteLog:
    """Stage 5 output: at most two rewrite rounds plus which draft was selected."""

    version: str
    rounds: tuple[dict[str, Any], ...]
    final_round: int
    best_round: int

    @property
    def exhausted(self) -> bool:
        return len(self.rounds) >= MAX_REWRITE_ROUNDS

    @classmethod
    def from_dict(cls, data: Any, *, location: str = "rewrite") -> "RewriteLog":
        mapping = _mapping(data, location)
        version = _check_version(mapping, location)

        raw_rounds = _sequence(
            _required(mapping, "rounds", location),
            f"{location}.rounds",
            min_items=0,
            max_items=MAX_REWRITE_ROUNDS,
        )
        rounds: list[dict[str, Any]] = []
        for index, entry in enumerate(raw_rounds):
            item_location = f"{location}.rounds[{index}]"
            item = _mapping(entry, item_location)
            round_number = _integer(
                _required(item, "round", item_location), f"{item_location}.round", minimum=1
            )
            if round_number != index + 1:
                raise InconsistentDataError(
                    f"{item_location}.round", f"expected consecutive round {index + 1}, got {round_number}"
                )
            rounds.append(
                {
                    "round": round_number,
                    "input_score": _integer(
                        _required(item, "input_score", item_location),
                        f"{item_location}.input_score",
                        minimum=0,
                        maximum=100,
                    ),
                    "result_score": _integer(
                        _required(item, "result_score", item_location),
                        f"{item_location}.result_score",
                        minimum=0,
                        maximum=100,
                    ),
                    "applied_fix_ids": list(
                        _text_list(
                            _required(item, "applied_fix_ids", item_location),
                            f"{item_location}.applied_fix_ids",
                        )
                    ),
                    "word_count": _integer(
                        _required(item, "word_count", item_location),
                        f"{item_location}.word_count",
                        minimum=TARGET_WORDS_MIN,
                        maximum=TARGET_WORDS_MAX,
                    ),
                }
            )

        final_round = _integer(
            _required(mapping, "final_round", location), f"{location}.final_round", minimum=0
        )
        if final_round != len(rounds):
            raise InconsistentDataError(
                f"{location}.final_round",
                f"declared {final_round} does not match {len(rounds)} logged round(s)",
            )
        best_round = _integer(
            _required(mapping, "best_round", location),
            f"{location}.best_round",
            minimum=0,
            maximum=len(rounds),
        )
        return cls(
            version=version,
            rounds=tuple(rounds),
            final_round=final_round,
            best_round=best_round,
        )

    def to_dict(self) -> dict[str, Any]:
        return copy.deepcopy(
            {
                "version": self.version,
                "rounds": list(self.rounds),
                "final_round": self.final_round,
                "best_round": self.best_round,
            }
        )


# ---------------------------------------------------------------------------
# 阶段六：最终校验
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FinalValidation:
    """Stage 6 output: machine-checkable gate before exporting story.json."""

    version: str
    passed: bool
    word_count: int
    segment_count: int
    est_duration_sec: float
    est_scene_count: int
    checks: dict[str, str]
    canon_uncovered: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def failed_checks(self) -> tuple[str, ...]:
        return tuple(name for name, state in self.checks.items() if state == "fail")

    @classmethod
    def from_dict(cls, data: Any, *, location: str = "validation") -> "FinalValidation":
        mapping = _mapping(data, location)
        version = _check_version(mapping, location)
        passed = _boolean(_required(mapping, "pass", location), f"{location}.pass")
        word_count = _integer(
            _required(mapping, "word_count", location),
            f"{location}.word_count",
            minimum=TARGET_WORDS_MIN,
            maximum=TARGET_WORDS_MAX,
        )
        segment_count = _integer(
            _required(mapping, "segment_count", location),
            f"{location}.segment_count",
            minimum=SEGMENT_COUNT_MIN,
            maximum=SEGMENT_COUNT_MAX,
        )
        est_duration_sec = _number(
            _required(mapping, "est_duration_sec", location),
            f"{location}.est_duration_sec",
            minimum=DURATION_MIN_SEC,
            maximum=DURATION_MAX_SEC,
        )
        est_scene_count = _integer(
            _required(mapping, "est_scene_count", location), f"{location}.est_scene_count", minimum=1
        )

        checks_raw = _mapping(_required(mapping, "checks", location), f"{location}.checks")
        missing = [name for name in CHECK_KEYS if name not in checks_raw]
        if missing:
            raise MissingFieldError(f"{location}.checks.{','.join(missing)}", "required check(s)")
        unknown = [name for name in checks_raw if name not in CHECK_KEYS]
        if unknown:
            raise FieldRangeError(f"{location}.checks.{','.join(sorted(unknown))}", "unknown check(s)")
        checks: dict[str, str] = {}
        for name in CHECK_KEYS:
            checks[name] = _enum(checks_raw[name], f"{location}.checks.{name}", CHECK_STATES)

        canon_uncovered = _text_list(
            _required(mapping, "canon_uncovered", location), f"{location}.canon_uncovered"
        )
        warnings = _text_list(_required(mapping, "warnings", location), f"{location}.warnings")

        failed = [name for name, state in checks.items() if state == "fail"]
        if passed and failed:
            raise InconsistentDataError(
                f"{location}.pass", f"declared pass while checks failed: {', '.join(failed)}"
            )
        if not passed and not failed:
            raise InconsistentDataError(
                f"{location}.pass", "declared fail while every check is pass/warn"
            )
        if canon_uncovered and checks["canon_coverage"] == "pass":
            raise InconsistentDataError(
                f"{location}.checks.canon_coverage",
                "reported uncovered canon items while marking canon_coverage as pass",
            )

        return cls(
            version=version,
            passed=passed,
            word_count=word_count,
            segment_count=segment_count,
            est_duration_sec=est_duration_sec,
            est_scene_count=est_scene_count,
            checks=checks,
            canon_uncovered=canon_uncovered,
            warnings=warnings,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "pass": self.passed,
            "word_count": self.word_count,
            "segment_count": self.segment_count,
            "est_duration_sec": self.est_duration_sec,
            "est_scene_count": self.est_scene_count,
            "checks": dict(self.checks),
            "canon_uncovered": list(self.canon_uncovered),
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------------------
# 便捷校验入口
# ---------------------------------------------------------------------------


def validate_source_analysis(data: Any) -> SourceAnalysis:
    return SourceAnalysis.from_dict(data)


def validate_story_design(data: Any, *, source: SourceAnalysis | None = None) -> StoryDesign:
    return StoryDesign.from_dict(data, source=source)


def validate_story_draft(data: Any) -> StoryDraft:
    return StoryDraft.from_dict(data)


def validate_story_review(data: Any) -> StoryReview:
    return StoryReview.from_dict(data)


def validate_rewrite_log(data: Any) -> RewriteLog:
    return RewriteLog.from_dict(data)


def validate_final_validation(data: Any) -> FinalValidation:
    return FinalValidation.from_dict(data)


__all__ = [
    "SUPPORTED_CONTRACT_VERSION",
    "DIMENSION_MAX_SCORES",
    "DIMENSION_ORDER",
    "MANDATORY_DIMENSIONS",
    "PASS_TOTAL_SCORE",
    "MANDATORY_MIN_RATIO",
    "MAX_REWRITE_ROUNDS",
    "TARGET_WORDS_MIN",
    "TARGET_WORDS_MAX",
    "SEGMENT_WORDS_MIN",
    "SEGMENT_WORDS_MAX",
    "SEGMENT_COUNT_MIN",
    "SEGMENT_COUNT_MAX",
    "DURATION_MIN_SEC",
    "DURATION_MAX_SEC",
    "DEFAULT_SCENE_TARGET_MS",
    "DESIGN_ACT_NAMES",
    "CHARACTER_ROLES",
    "FIX_SEVERITIES",
    "CHECK_KEYS",
    "ScriptContractError",
    "MissingFieldError",
    "FieldTypeError",
    "FieldRangeError",
    "InconsistentDataError",
    "PassEvaluation",
    "SourceAnalysis",
    "DesignAct",
    "StoryDesign",
    "DraftAct",
    "DraftSegment",
    "StoryDraft",
    "DimensionScore",
    "PriorityFix",
    "StoryReview",
    "RewriteLog",
    "FinalValidation",
    "count_words",
    "compute_total_score",
    "dimension_ratio_ok",
    "evaluate_pass",
    "estimate_duration_seconds",
    "estimate_scene_count",
    "validate_source_analysis",
    "validate_story_design",
    "validate_story_draft",
    "validate_story_review",
    "validate_rewrite_log",
    "validate_final_validation",
]
