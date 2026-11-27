#!/usr/bin/env python3
"""Script Studio P1 离线单元测试：六阶段契约、评分门限、LLM 适配层。

纯内存执行：不触网、不写文件、不调用真实 Provider。
"""
from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from story.script_studio import contracts as C  # noqa: E402
from story.script_studio import llm as L  # noqa: E402
from story.script_studio import prompts as P  # noqa: E402

WORDS_PER_ACT = 90


def _words(count: int, prefix: str = "w") -> str:
    return " ".join(f"{prefix}{index}" for index in range(count))


# ---------------------------------------------------------------------------
# 阶段产物样例（合规基线，测试按需 deepcopy 后篡改）
# ---------------------------------------------------------------------------


def source_payload() -> dict:
    return {
        "version": "1.0",
        "topic": "The Weaver and the River",
        "title_candidates": ["The Weaver and the River", "The Borrowed Loom"],
        "facts": {
            "confirmed": ["a weaver lives beside a river"],
            "version_dependent": ["the river spirit is female in some tellings"],
            "uncertain": ["the dynasty is never named"],
        },
        "culture": {"setting": "river village", "era": "pre-modern", "region": "southern China"},
        "characters": [
            {
                "id": "wei",
                "name": "Wei",
                "role": "protagonist",
                "traits": ["patient", "stubborn"],
                "goal": "recover the loom",
                "fear": "",
            },
            {
                "id": "bo",
                "name": "Bo",
                "role": "antagonist",
                "traits": ["proud"],
                "goal": "sell the loom",
                "fear": "poverty",
            },
        ],
        "relationships": [
            {"from": "wei", "to": "bo", "relation": "siblings", "tension": "inheritance dispute"}
        ],
        "world": {
            "rules": ["the river takes what is left unguarded"],
            "stakes_global": "the village loses its weaving trade",
        },
        "plot_beats": [
            {"id": "b1", "act": "setup", "summary": "Wei guards the loom", "source": "canonical"},
            {"id": "b2", "act": "inciting", "summary": "Bo sells the loom", "source": "canonical"},
            {"id": "b3", "act": "rising", "summary": "Wei follows the river", "source": "invented"},
            {"id": "b4", "act": "climax", "summary": "Wei faces the spirit", "source": "canonical"},
            {"id": "b5", "act": "resolution", "summary": "The loom returns", "source": "canonical"},
        ],
        "conflict": {
            "external": "the brother sells the loom",
            "internal": "Wei doubts her craft",
            "opposing_force": "the river spirit",
        },
        "climax": "Wei weaves the river's own pattern",
        "ending": "the loom returns and the village changes",
        "must_keep": ["the loom", "the river", "the sibling dispute"],
        "may_change": ["the era"],
        "forbidden": ["making the spirit comic"],
        "source_notes": "Several endings exist across tellings.",
    }


def design_payload() -> dict:
    acts = []
    for index, name in enumerate(C.DESIGN_ACT_NAMES, start=1):
        acts.append(
            {
                "act": index,
                "name": name,
                "goal": f"goal {index}",
                "beats": [f"visible action {index}"],
                "turn": f"turn {index}",
                "target_words": WORDS_PER_ACT,
            }
        )
    return {
        "version": "1.0",
        "logline": "A weaver chases her stolen loom to the river that made it.",
        "theme": "what is inherited must be earned again",
        "protagonist": {
            "id": "wei",
            "want": "recover the loom",
            "need": "accept her own craft",
            "flaw": "she trusts the loom more than herself",
            "arc": {"from": "dependent on the loom", "to": "confident without it"},
        },
        "antagonist": {"id": "bo", "want": "sell the loom", "why_sympathetic": "he fears poverty"},
        "conflict_escalation": [
            {"level": 1, "beat": "the loom disappears", "cost": "her income"},
            {"level": 2, "beat": "the river rises", "cost": "her boat"},
            {"level": 3, "beat": "the spirit demands a pattern", "cost": "her name"},
        ],
        "stakes": {"personal": "her craft", "social": "the village trade", "deadline": "before the flood"},
        "hooks": {"cold_open": "the loom is empty at dawn", "open_question": "who moved the shuttle"},
        "acts": acts,
        "visual_anchors": [
            "an empty loom frame",
            "wet footprints on stone",
            "a lantern in fog",
            "a shuttle in river mud",
            "a torn banner",
            "a bowl of cold rice",
        ],
        "word_budget": {"total_min": 450, "total_max": 650},
    }


def draft_payload() -> dict:
    acts = [
        {"act": index, "narration": _words(WORDS_PER_ACT, f"act{index}_"), "word_count": WORDS_PER_ACT}
        for index in range(1, 7)
    ]
    return {
        "version": "1.0",
        "title": "The Weaver and the River",
        "acts": acts,
        "segments": [
            {"text": "she carried the broken bowl to the river bank", "act": 1},
            {"text": "the river answered with a voice she remembered", "act": 1},
            {"text": "her brother waited at the gate holding a lantern", "act": 2},
        ],
        "word_count": WORDS_PER_ACT * 6,
        "narration_plain": " ".join(act["narration"] for act in acts),
    }


DEFAULT_SCORES = {
    "hook": 13,
    "character": 13,
    "conflict": 17,
    "logic": 13,
    "emotion": 13,
    "climax": 8,
    "ending": 8,
}


def review_payload(scores: dict | None = None, *, hard_fail: bool = False, **overrides) -> dict:
    scores = dict(DEFAULT_SCORES if scores is None else scores)
    dimensions = {
        name: {"score": scores[name], "max": C.DIMENSION_MAX_SCORES[name], "comments": ["noted"]}
        for name in C.DIMENSION_ORDER
    }
    evaluation = C.evaluate_pass(scores, hard_fail=hard_fail)
    payload = {
        "version": "1.0",
        "dimensions": dimensions,
        "total_score": sum(scores.values()),
        "pass": evaluation.passed,
        "hard_fail": hard_fail,
        "canon_violations": [],
        "priority_fixes": [
            {
                "id": "F1",
                "severity": "high",
                "dimension": "hook",
                "quote": "act1_0 act1_1",
                "problem": "the opening states instead of showing",
                "suggestion": "open on the empty loom at dawn",
            }
        ],
        "strengths": ["the river imagery works"],
    }
    payload.update(overrides)
    return payload


def rewrite_payload(rounds: list | None = None) -> dict:
    rounds = (
        [
            {
                "round": 1,
                "input_score": 74,
                "result_score": 82,
                "applied_fix_ids": ["F1"],
                "word_count": 545,
            }
        ]
        if rounds is None
        else rounds
    )
    return {
        "version": "1.0",
        "rounds": rounds,
        "final_round": len(rounds),
        "best_round": len(rounds),
    }


def validation_payload(**overrides) -> dict:
    duration = C.estimate_duration_seconds(540, 48)
    payload = {
        "version": "1.0",
        "pass": True,
        "word_count": 540,
        "segment_count": 48,
        "est_duration_sec": duration,
        "est_scene_count": C.estimate_scene_count(duration),
        "checks": {name: "pass" for name in C.CHECK_KEYS},
        "canon_uncovered": [],
        "warnings": [],
    }
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# 阶段一
# ---------------------------------------------------------------------------


class SourceAnalysisContractTests(unittest.TestCase):
    def test_accepts_valid_payload(self) -> None:
        analysis = C.validate_source_analysis(source_payload())
        self.assertEqual(analysis.version, "1.0")
        self.assertEqual(analysis.character_ids, ("wei", "bo"))
        self.assertEqual(analysis.facts["version_dependent"][0][:10], "the river ")
        self.assertEqual(C.count_words("one two three"), 3)

    def test_tolerates_unknown_fields(self) -> None:
        payload = source_payload()
        payload["reviewer_note"] = "hand edited"
        payload["characters"][0]["extra"] = 1
        self.assertEqual(C.validate_source_analysis(payload).topic, "The Weaver and the River")

    def test_missing_required_field_reports_location(self) -> None:
        payload = source_payload()
        del payload["must_keep"]
        with self.assertRaises(C.MissingFieldError) as raised:
            C.validate_source_analysis(payload)
        self.assertIn("must_keep", str(raised.exception))
        self.assertIsInstance(raised.exception, C.ScriptContractError)

    def test_wrong_type_is_rejected(self) -> None:
        payload = source_payload()
        payload["version"] = 1
        with self.assertRaises(C.FieldTypeError):
            C.validate_source_analysis(payload)
        payload = source_payload()
        payload["characters"][0]["traits"] = "patient"
        with self.assertRaises(C.FieldTypeError):
            C.validate_source_analysis(payload)

    def test_version_mismatch_is_rejected(self) -> None:
        payload = source_payload()
        payload["version"] = "2.0"
        with self.assertRaises(C.FieldRangeError):
            C.validate_source_analysis(payload)

    def test_empty_evidence_levels_are_rejected(self) -> None:
        payload = source_payload()
        payload["facts"] = {"confirmed": [], "version_dependent": [], "uncertain": []}
        with self.assertRaises(C.FieldRangeError):
            C.validate_source_analysis(payload)

    def test_duplicate_character_id_is_rejected(self) -> None:
        payload = source_payload()
        payload["characters"][1]["id"] = "wei"
        with self.assertRaises(C.InconsistentDataError):
            C.validate_source_analysis(payload)

    def test_relationship_must_reference_known_character(self) -> None:
        payload = source_payload()
        payload["relationships"][0]["to"] = "ghost"
        with self.assertRaises(C.InconsistentDataError) as raised:
            C.validate_source_analysis(payload)
        self.assertIn("ghost", str(raised.exception))

    def test_plot_beats_lower_bound(self) -> None:
        payload = source_payload()
        payload["plot_beats"] = payload["plot_beats"][:4]
        with self.assertRaises(C.FieldRangeError):
            C.validate_source_analysis(payload)


# ---------------------------------------------------------------------------
# 阶段二
# ---------------------------------------------------------------------------


class StoryDesignContractTests(unittest.TestCase):
    def test_accepts_valid_payload(self) -> None:
        design = C.validate_story_design(design_payload())
        self.assertEqual(len(design.acts), C.DESIGN_ACT_COUNT)
        self.assertEqual(design.total_target_words, 540)
        self.assertIsNotNone(design.antagonist)

    def test_antagonist_may_be_null(self) -> None:
        payload = design_payload()
        payload["antagonist"] = None
        self.assertIsNone(C.validate_story_design(payload).antagonist)

    def test_requires_exactly_six_acts(self) -> None:
        payload = design_payload()
        payload["acts"] = payload["acts"][:5]
        with self.assertRaises(C.FieldRangeError):
            C.validate_story_design(payload)

    def test_act_numbers_must_be_consecutive(self) -> None:
        payload = design_payload()
        payload["acts"][2]["act"] = 9
        with self.assertRaises(C.FieldRangeError):
            C.validate_story_design(payload)

        payload = design_payload()
        payload["acts"][2]["act"] = 4
        payload["acts"][3]["act"] = 4
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_design(payload)

    def test_escalation_levels_must_be_consecutive(self) -> None:
        payload = design_payload()
        payload["conflict_escalation"][2]["level"] = 7
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_design(payload)

    def test_word_budget_must_cover_target_words(self) -> None:
        payload = design_payload()
        payload["word_budget"] = {"total_min": 450, "total_max": 500}
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_design(payload)

    def test_target_words_outside_video_range_is_rejected(self) -> None:
        payload = design_payload()
        for act in payload["acts"]:
            act["target_words"] = 120
        with self.assertRaises(C.FieldRangeError):
            C.validate_story_design(payload)

    def test_cross_checks_cast_against_source(self) -> None:
        source = C.validate_source_analysis(source_payload())
        payload = design_payload()
        payload["protagonist"]["id"] = "stranger"
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_design(payload, source=source)

    def test_tolerates_unknown_fields(self) -> None:
        payload = design_payload()
        payload["mood_board"] = ["fog", "river"]
        self.assertEqual(C.validate_story_design(payload).theme, "what is inherited must be earned again")


# ---------------------------------------------------------------------------
# 阶段三
# ---------------------------------------------------------------------------


class StoryDraftContractTests(unittest.TestCase):
    def test_accepts_valid_payload(self) -> None:
        draft = C.validate_story_draft(draft_payload())
        self.assertEqual(draft.word_count, 540)
        self.assertEqual(draft.actual_word_count, 540)
        self.assertEqual(len(draft.acts), 6)

    def test_segment_word_limit(self) -> None:
        payload = draft_payload()
        payload["segments"][0]["text"] = _words(C.SEGMENT_WORDS_MAX + 1, "too_")
        with self.assertRaises(C.FieldRangeError):
            C.validate_story_draft(payload)

    def test_segment_word_limit_lower_bound(self) -> None:
        payload = draft_payload()
        payload["segments"][0]["text"] = _words(C.SEGMENT_WORDS_MIN - 1, "short_")
        with self.assertRaises(C.FieldRangeError):
            C.validate_story_draft(payload)

    def test_segment_act_must_exist(self) -> None:
        payload = draft_payload()
        payload["segments"][0]["act"] = 9
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_draft(payload)

    def test_declared_word_count_must_match_narration(self) -> None:
        payload = draft_payload()
        payload["word_count"] = 600
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_draft(payload)

    def test_word_count_range_is_enforced(self) -> None:
        payload = draft_payload()
        payload["word_count"] = 400
        with self.assertRaises(C.FieldRangeError):
            C.validate_story_draft(payload)

    def test_missing_segments_is_rejected(self) -> None:
        payload = draft_payload()
        del payload["segments"]
        with self.assertRaises(C.MissingFieldError):
            C.validate_story_draft(payload)


# ---------------------------------------------------------------------------
# 阶段四
# ---------------------------------------------------------------------------


class StoryReviewContractTests(unittest.TestCase):
    def test_accepts_valid_payload(self) -> None:
        review = C.validate_story_review(review_payload())
        self.assertEqual(review.total_score, 85)
        self.assertTrue(review.passed)
        self.assertEqual(review.dimensions["conflict"].maximum, 20)
        self.assertEqual(review.priority_fixes[0].id, "F1")

    def test_all_dimensions_are_required(self) -> None:
        payload = review_payload()
        del payload["dimensions"]["emotion"]
        with self.assertRaises(C.MissingFieldError) as raised:
            C.validate_story_review(payload)
        self.assertIn("emotion", str(raised.exception))

    def test_dimension_maximum_is_fixed(self) -> None:
        payload = review_payload()
        payload["dimensions"]["conflict"]["max"] = 25
        with self.assertRaises(C.FieldRangeError):
            C.validate_story_review(payload)
        payload = review_payload()
        payload["dimensions"]["conflict"]["max"] = 18
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_review(payload)

    def test_score_above_dimension_max_is_rejected(self) -> None:
        payload = review_payload()
        payload["dimensions"]["climax"]["score"] = 11
        payload["total_score"] = 88
        with self.assertRaises(C.FieldRangeError):
            C.validate_story_review(payload)

    def test_total_score_must_equal_sum(self) -> None:
        payload = review_payload()
        payload["total_score"] = 84
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_review(payload)

    def test_verdict_must_match_deterministic_evaluation(self) -> None:
        # 总分 84 且必查维度均达标 -> 合法 pass
        legal = {**DEFAULT_SCORES, "ending": 7}
        payload = review_payload(scores=legal)
        self.assertTrue(C.validate_story_review(payload).passed)

        # 总分 81 但 hook 9/15 = 60% < 70% -> 必须 fail，模型擅自写 pass 要被拒
        illegal = {**DEFAULT_SCORES, "hook": 9}
        payload = review_payload(scores=illegal)
        self.assertFalse(payload["pass"])
        payload["pass"] = True
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_review(payload)

    def test_hard_fail_forces_failed_verdict(self) -> None:
        payload = review_payload(hard_fail=True, canon_violations=["the spirit is made comic"])
        self.assertFalse(payload["pass"])
        review = C.validate_story_review(payload)
        self.assertTrue(review.hard_fail)
        self.assertFalse(review.passed)
        payload["pass"] = True
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_review(payload)

    def test_duplicate_fix_ids_are_rejected(self) -> None:
        payload = review_payload()
        payload["priority_fixes"].append(dict(payload["priority_fixes"][0]))
        with self.assertRaises(C.InconsistentDataError):
            C.validate_story_review(payload)

    def test_fix_dimension_must_be_known(self) -> None:
        payload = review_payload()
        payload["priority_fixes"][0]["dimension"] = "pacing"
        with self.assertRaises(C.FieldRangeError):
            C.validate_story_review(payload)


# ---------------------------------------------------------------------------
# 评分
# ---------------------------------------------------------------------------


class ScoringContractTests(unittest.TestCase):
    def test_total_score_sums_fixed_weights(self) -> None:
        self.assertEqual(C.compute_total_score(DEFAULT_SCORES), 85)
        self.assertEqual(
            C.compute_total_score({name: maximum for name, maximum in C.DIMENSION_MAX_SCORES.items()}), 100
        )
        self.assertEqual(C.compute_total_score({name: 0 for name in C.DIMENSION_ORDER}), 0)

    def test_total_score_requires_every_dimension(self) -> None:
        partial = dict(DEFAULT_SCORES)
        del partial["logic"]
        with self.assertRaises(C.MissingFieldError):
            C.compute_total_score(partial)

    def test_total_score_rejects_unknown_dimension(self) -> None:
        with self.assertRaises(C.FieldRangeError):
            C.compute_total_score({**DEFAULT_SCORES, "pacing": 5})

    def test_total_score_gate_boundary_79_and_80(self) -> None:
        passing = {
            "hook": 12,
            "character": 12,
            "conflict": 16,
            "logic": 12,
            "emotion": 12,
            "climax": 8,
            "ending": 8,
        }
        self.assertEqual(C.compute_total_score(passing), 80)
        verdict = C.evaluate_pass(passing)
        self.assertTrue(verdict.passed)
        self.assertEqual(verdict.failing_dimensions, ())

        failing = {**passing, "ending": 7}
        self.assertEqual(C.compute_total_score(failing), 79)
        verdict = C.evaluate_pass(failing)
        self.assertFalse(verdict.passed)
        self.assertEqual(verdict.failing_dimensions, ())
        self.assertIn("below pass threshold 80", "; ".join(verdict.reasons))

    def test_mandatory_dimension_ratio_boundary_69_and_70(self) -> None:
        self.assertFalse(C.dimension_ratio_ok(69, 100))
        self.assertTrue(C.dimension_ratio_ok(70, 100))
        self.assertTrue(C.dimension_ratio_ok(69, 100, 0.69))
        self.assertFalse(C.dimension_ratio_ok(13, C.DIMENSION_MAX_SCORES["conflict"]))
        self.assertTrue(C.dimension_ratio_ok(14, C.DIMENSION_MAX_SCORES["conflict"]))
        self.assertFalse(C.dimension_ratio_ok(10, C.DIMENSION_MAX_SCORES["hook"]))
        self.assertTrue(C.dimension_ratio_ok(11, C.DIMENSION_MAX_SCORES["hook"]))

    def test_high_total_still_fails_when_mandatory_dimension_is_low(self) -> None:
        scores = {
            "hook": 10,
            "character": 14,
            "conflict": 18,
            "logic": 14,
            "emotion": 14,
            "climax": 9,
            "ending": 9,
        }
        verdict = C.evaluate_pass(scores)
        self.assertEqual(verdict.total_score, 88)
        self.assertFalse(verdict.passed)
        self.assertEqual(verdict.failing_dimensions, ("hook",))

    def test_hard_fail_blocks_pass_even_at_full_score(self) -> None:
        full = dict(C.DIMENSION_MAX_SCORES)
        self.assertTrue(C.evaluate_pass(full).passed)
        verdict = C.evaluate_pass(full, hard_fail=True)
        self.assertFalse(verdict.passed)
        self.assertTrue(verdict.hard_fail)

    def test_ratio_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(C.FieldRangeError):
            C.dimension_ratio_ok(5, 0)
        with self.assertRaises(C.FieldRangeError):
            C.dimension_ratio_ok(11, 10)


# ---------------------------------------------------------------------------
# 阶段五
# ---------------------------------------------------------------------------


class RewriteLogContractTests(unittest.TestCase):
    def test_accepts_single_round(self) -> None:
        log = C.validate_rewrite_log(rewrite_payload())
        self.assertEqual(log.final_round, 1)
        self.assertEqual(log.best_round, 1)
        self.assertFalse(log.exhausted)

    def test_accepts_two_rounds(self) -> None:
        rounds = [
            {"round": 1, "input_score": 74, "result_score": 78, "applied_fix_ids": ["F1"], "word_count": 540},
            {"round": 2, "input_score": 78, "result_score": 83, "applied_fix_ids": ["F2"], "word_count": 548},
        ]
        log = C.validate_rewrite_log(rewrite_payload(rounds))
        self.assertTrue(log.exhausted)

    def test_third_round_is_rejected(self) -> None:
        rounds = [
            {"round": 1, "input_score": 70, "result_score": 75, "applied_fix_ids": ["F1"], "word_count": 540},
            {"round": 2, "input_score": 75, "result_score": 79, "applied_fix_ids": ["F2"], "word_count": 542},
            {"round": 3, "input_score": 79, "result_score": 84, "applied_fix_ids": ["F3"], "word_count": 545},
        ]
        with self.assertRaises(C.FieldRangeError):
            C.validate_rewrite_log(rewrite_payload(rounds))

    def test_final_round_must_match_logged_rounds(self) -> None:
        payload = rewrite_payload()
        payload["final_round"] = 0
        with self.assertRaises(C.InconsistentDataError):
            C.validate_rewrite_log(payload)

    def test_best_round_must_point_into_range(self) -> None:
        payload = rewrite_payload()
        payload["best_round"] = 5
        with self.assertRaises(C.FieldRangeError):
            C.validate_rewrite_log(payload)

    def test_round_word_count_range(self) -> None:
        rounds = [
            {"round": 1, "input_score": 74, "result_score": 80, "applied_fix_ids": [], "word_count": 700}
        ]
        with self.assertRaises(C.FieldRangeError):
            C.validate_rewrite_log(rewrite_payload(rounds))


# ---------------------------------------------------------------------------
# 阶段六
# ---------------------------------------------------------------------------


class FinalValidationContractTests(unittest.TestCase):
    def test_accepts_valid_payload(self) -> None:
        validation = C.validate_final_validation(validation_payload())
        self.assertTrue(validation.passed)
        self.assertEqual(validation.failed_checks, ())
        self.assertEqual(C.estimate_duration_seconds(540, 48), 220.782)

    def test_failed_check_requires_failed_verdict(self) -> None:
        payload = validation_payload()
        payload["checks"]["logic"] = "fail"
        with self.assertRaises(C.InconsistentDataError):
            C.validate_final_validation(payload)

    def test_failed_verdict_requires_a_failing_check(self) -> None:
        payload = validation_payload()
        payload["pass"] = False
        with self.assertRaises(C.InconsistentDataError):
            C.validate_final_validation(payload)

    def test_warnings_do_not_fail_the_run(self) -> None:
        payload = validation_payload(warnings=["line 12 is slightly flat"])
        payload["checks"]["format"] = "warn"
        self.assertTrue(C.validate_final_validation(payload).passed)

    def test_missing_check_is_rejected(self) -> None:
        payload = validation_payload()
        del payload["checks"]["schema"]
        with self.assertRaises(C.MissingFieldError):
            C.validate_final_validation(payload)

    def test_unknown_check_is_rejected(self) -> None:
        payload = validation_payload()
        payload["checks"]["pacing"] = "pass"
        with self.assertRaises(C.FieldRangeError):
            C.validate_final_validation(payload)

    def test_segment_count_range(self) -> None:
        payload = validation_payload()
        payload["segment_count"] = 30
        with self.assertRaises(C.FieldRangeError):
            C.validate_final_validation(payload)

    def test_uncovered_canon_cannot_be_marked_pass(self) -> None:
        payload = validation_payload()
        payload["canon_uncovered"] = ["the sibling dispute"]
        with self.assertRaises(C.InconsistentDataError):
            C.validate_final_validation(payload)

    def test_uncovered_canon_with_warning_is_allowed(self) -> None:
        payload = validation_payload()
        payload["canon_uncovered"] = ["the sibling dispute"]
        payload["checks"]["canon_coverage"] = "warn"
        payload["warnings"] = ["the sibling dispute is only implied"]
        self.assertTrue(C.validate_final_validation(payload).passed)


class EstimationTests(unittest.TestCase):
    def test_duration_estimate_includes_pauses(self) -> None:
        self.assertAlmostEqual(C.estimate_duration_seconds(155, 1), 60.0, places=3)
        self.assertAlmostEqual(C.estimate_duration_seconds(155, 5), 61.0, places=3)

    def test_duration_and_scene_estimates_are_consistent(self) -> None:
        duration = C.estimate_duration_seconds(540, 48)
        self.assertTrue(C.DURATION_MIN_SEC <= duration <= C.DURATION_MAX_SEC)
        self.assertEqual(C.estimate_scene_count(duration), 28)
        self.assertEqual(C.estimate_scene_count(0.2), 1)

    def test_negative_input_is_rejected(self) -> None:
        with self.assertRaises(C.FieldRangeError):
            C.estimate_duration_seconds(-1, 10)
        with self.assertRaises(C.FieldRangeError):
            C.estimate_scene_count(10.0, target_scene_ms=0)


# ---------------------------------------------------------------------------
# Prompt 常量
# ---------------------------------------------------------------------------


class PromptContractTests(unittest.TestCase):
    def test_all_stages_have_prompts(self) -> None:
        self.assertEqual(len(P.PROMPTS_BY_STAGE), 6)
        for stage, prompt in P.PROMPTS_BY_STAGE.items():
            self.assertIsInstance(prompt, str, stage)
            self.assertGreater(len(prompt), 500, stage)

    def test_source_prompt_separates_evidence_levels(self) -> None:
        prompt = P.SOURCE_ANALYZER_PROMPT
        for token in ("confirmed", "version_dependent", "uncertain", "Never present invented material"):
            self.assertIn(token, prompt)

    def test_writer_prompt_enforces_length_and_segments(self) -> None:
        prompt = P.STORY_WRITER_PROMPT
        for token in ("450", "650", "8-14"):
            self.assertIn(token, prompt)

    def test_editor_prompt_scores_without_rewriting(self) -> None:
        prompt = P.STORY_EDITOR_PROMPT
        for token in ("15", "20", "80", "70%", "must not rewrite"):
            self.assertIn(token, prompt)

    def test_designer_prompt_requires_six_acts(self) -> None:
        prompt = P.STORY_DESIGNER_PROMPT
        for name in C.DESIGN_ACT_NAMES:
            self.assertIn(name, prompt)

    def test_validator_prompt_audits_four_areas(self) -> None:
        prompt = P.FINAL_VALIDATOR_PROMPT
        for token in ("format", "logic", "canon_coverage", "word_range", "segment_range"):
            self.assertIn(token, prompt)

    def test_rewriter_prompt_caps_rounds(self) -> None:
        self.assertIn("of 2", P.STORY_REWRITER_PROMPT)


# ---------------------------------------------------------------------------
# 离线保证
# ---------------------------------------------------------------------------


class OfflineGuaranteeTests(unittest.TestCase):
    def test_contracts_module_has_no_io_or_network(self) -> None:
        source = inspect.getsource(C)
        for forbidden in ("requests", "urllib", "http.client", "socket", "open("):
            self.assertNotIn(forbidden, source, forbidden)

    def test_prompts_module_is_pure_strings(self) -> None:
        source = inspect.getsource(P)
        for forbidden in ("requests", "urllib", "open("):
            self.assertNotIn(forbidden, source, forbidden)

    def test_story_schema_is_not_imported(self) -> None:
        source = inspect.getsource(C)
        for forbidden in (
            "import story_schema",
            "from story_schema",
            "from story import story_schema",
            "from story.story_schema import",
        ):
            self.assertNotIn(forbidden, source, forbidden)
        self.assertFalse(hasattr(C, "validate_story"))


# ---------------------------------------------------------------------------
# ScriptLLM 适配层（复用现有 Provider.chat，验证 4096 不被静默丢弃）
# ---------------------------------------------------------------------------


class _KwargProvider:
    def __init__(self, reply: str = '{"ok": true}') -> None:
        self.reply = reply
        self.calls: list[dict] = []

    def chat(self, system_prompt, user_prompt, temperature=0.0, max_output_tokens=None):
        self.calls.append(
            {
                "system": system_prompt,
                "user": user_prompt,
                "temperature": temperature,
                "max_output_tokens": max_output_tokens,
            }
        )
        return self.reply


class _AttributeProvider:
    def __init__(self, reply: str = '{"ok": true}', default: int = 1024) -> None:
        self.reply = reply
        self._max_output_tokens = default
        self.seen_budgets: list[int] = []

    def chat(self, system_prompt, user_prompt, temperature=0.0):
        self.seen_budgets.append(self._max_output_tokens)
        return self.reply


class _UnsupportedProvider:
    def __init__(self, reply: str = '{"ok": true}') -> None:
        self.reply = reply
        self.calls = 0

    def chat(self, system_prompt, user_prompt, temperature=0.0):
        self.calls += 1
        return self.reply


class _NoChatProvider:
    def generate(self, topic: str) -> str:
        return "{}"


class _SequencedProvider:
    """Returns queued replies, one per call, to exercise truncation retries."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls = 0

    def chat(self, system_prompt, user_prompt, temperature=0.0, max_output_tokens=None):
        self.seen_budgets = getattr(self, "seen_budgets", [])
        self.seen_budgets.append(max_output_tokens)
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return reply


def _request(**overrides) -> L.ChatRequest:
    payload = {"system": "system prompt", "user": "user prompt", "stage": "story_draft"}
    payload.update(overrides)
    return L.ChatRequest(**payload)


class ScriptLLMAdapterTests(unittest.TestCase):
    def test_kwarg_provider_receives_budget(self) -> None:
        provider = _KwargProvider()
        adapter = L.ScriptLLM(provider)
        self.assertEqual(adapter.capabilities.max_output_tokens, L.CAPABILITY_KWARG)
        text, record = adapter.chat(_request())
        self.assertEqual(text, '{"ok": true}')
        self.assertEqual(provider.calls[-1]["max_output_tokens"], L.DEFAULT_MAX_OUTPUT_TOKENS)
        self.assertEqual(record.capability, L.CAPABILITY_KWARG)
        self.assertFalse(record.truncated)
        self.assertTrue(record.ok)

    def test_attribute_provider_is_overridden_then_restored(self) -> None:
        provider = _AttributeProvider(default=1024)
        adapter = L.ScriptLLM(provider)
        self.assertEqual(adapter.capabilities.max_output_tokens, L.CAPABILITY_ATTRIBUTE)
        adapter.chat(_request())
        self.assertEqual(provider.seen_budgets, [L.DEFAULT_MAX_OUTPUT_TOKENS])
        self.assertEqual(provider._max_output_tokens, 1024)

    def test_attribute_override_is_explicit_per_request(self) -> None:
        provider = _AttributeProvider(default=1024)
        adapter = L.ScriptLLM(provider, max_output_tokens=None)
        adapter.chat(_request(max_output_tokens=2048))
        self.assertEqual(provider.seen_budgets, [2048])
        self.assertEqual(provider._max_output_tokens, 1024)

    def test_unsupported_provider_refuses_explicit_budget(self) -> None:
        provider = _UnsupportedProvider()
        adapter = L.ScriptLLM(provider)
        self.assertEqual(adapter.capabilities.max_output_tokens, L.CAPABILITY_UNSUPPORTED)
        with self.assertRaises(L.ScriptLLMCapabilityError):
            adapter.chat(_request())
        self.assertEqual(provider.calls, 0)

    def test_unsupported_provider_allows_inherited_default(self) -> None:
        provider = _UnsupportedProvider()
        adapter = L.ScriptLLM(provider, max_output_tokens=None)
        text, record = adapter.chat(_request())
        self.assertEqual(text, '{"ok": true}')
        self.assertEqual(record.capability, L.CAPABILITY_INHERITED)
        self.assertEqual(provider.calls, 1)

    def test_provider_without_chat_is_rejected(self) -> None:
        with self.assertRaises(L.ScriptLLMCapabilityError):
            L.ScriptLLM(_NoChatProvider())

    def test_detect_truncation_accepts_clean_json(self) -> None:
        report = L.detect_truncation('{"version": "1.0", "segments": []}')
        self.assertFalse(report.truncated)
        self.assertTrue(report.json_balanced)
        self.assertTrue(report.ends_cleanly)

    def test_detect_truncation_flags_unclosed_json(self) -> None:
        report = L.detect_truncation('{"version": "1.0", "segments": [{"text": "she wa')
        self.assertTrue(report.truncated)
        self.assertFalse(report.json_balanced)
        self.assertIn("unterminated string literal", " ".join(report.reasons))

    def test_detect_truncation_flags_dangling_separator(self) -> None:
        report = L.detect_truncation('{"version": "1.0",')
        self.assertTrue(report.truncated)
        self.assertFalse(report.ends_cleanly)

    def test_detect_truncation_flags_budget_exhaustion(self) -> None:
        long_text = '{"text": "' + "a" * 20000 + '"}'
        report = L.detect_truncation(long_text, max_output_tokens=1024)
        self.assertTrue(report.truncated)
        self.assertIn("budget", " ".join(report.reasons))

    def test_detect_truncation_flags_empty_response(self) -> None:
        self.assertTrue(L.detect_truncation("   ").truncated)

    def test_retry_until_clean(self) -> None:
        provider = _SequencedProvider(['{"a": 1', '{"a": 1,', '{"a": 1}'])
        logger = L.InMemoryCallLogger()
        adapter = L.ScriptLLM(provider, logger=logger, sleep=lambda seconds: None)
        outcome = adapter.chat_with_retries(_request(), max_attempts=3)
        self.assertEqual(outcome.attempts, 3)
        self.assertFalse(outcome.truncation.truncated)
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.text, '{"a": 1}')
        self.assertEqual(len(logger), 3)
        self.assertEqual([record.attempt for record in logger.records], [1, 2, 3])

    def test_retry_exhaustion_can_raise(self) -> None:
        provider = _SequencedProvider(['{"a": 1'])
        adapter = L.ScriptLLM(provider, sleep=lambda seconds: None)
        with self.assertRaises(L.ScriptLLMTruncationError) as raised:
            adapter.chat_with_retries(_request(), max_attempts=2, raise_on_exhausted=True)
        self.assertEqual(raised.exception.attempts, 2)

    def test_retry_can_be_disabled(self) -> None:
        provider = _SequencedProvider(['{"a": 1', '{"a": 1}'])
        adapter = L.ScriptLLM(provider, sleep=lambda seconds: None)
        outcome = adapter.chat_with_retries(_request(), max_attempts=3, retry_on_truncation=False)
        self.assertEqual(outcome.attempts, 1)
        self.assertTrue(outcome.truncation.truncated)
        self.assertEqual(provider.calls, 1)

    def test_call_log_records_prompt_hash(self) -> None:
        provider = _KwargProvider()
        logger = L.InMemoryCallLogger()
        adapter = L.ScriptLLM(provider, logger=logger)
        request = _request()
        adapter.chat(request)
        record = logger.records[0]
        self.assertEqual(record.prompt_sha1, request.prompt_sha1)
        self.assertEqual(record.stage, "story_draft")
        self.assertEqual(len(record.prompt_sha1), 40)
        self.assertGreaterEqual(record.elapsed_ms, 0)

    def test_call_log_records_failure(self) -> None:
        class _BoomProvider:
            def chat(self, system_prompt, user_prompt, temperature=0.0, max_output_tokens=None):
                raise RuntimeError("upstream 500")

        logger = L.InMemoryCallLogger()
        adapter = L.ScriptLLM(_BoomProvider(), logger=logger)
        with self.assertRaises(RuntimeError):
            adapter.chat(_request())
        self.assertEqual(len(logger), 1)
        self.assertFalse(logger.records[0].ok)
        self.assertIn("upstream 500", logger.records[0].error)

    def test_request_validation(self) -> None:
        with self.assertRaises(L.ScriptLLMError):
            L.ChatRequest(system="", user="u")
        with self.assertRaises(L.ScriptLLMError):
            L.ChatRequest(system="s", user="u", temperature=3.0)
        with self.assertRaises(L.ScriptLLMError):
            L.ChatRequest(system="s", user="u", max_output_tokens=0)

    def test_attribute_mode_does_not_leak_budget_after_failure(self) -> None:
        class _FailingAttributeProvider:
            def __init__(self) -> None:
                self._max_output_tokens = 1024

            def chat(self, system_prompt, user_prompt, temperature=0.0):
                raise RuntimeError("boom")

        provider = _FailingAttributeProvider()
        adapter = L.ScriptLLM(provider)
        with self.assertRaises(RuntimeError):
            adapter.chat(_request())
        self.assertEqual(provider._max_output_tokens, 1024)


if __name__ == "__main__":
    unittest.main(verbosity=2)
