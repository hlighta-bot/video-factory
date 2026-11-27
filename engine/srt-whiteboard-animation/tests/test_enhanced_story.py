#!/usr/bin/env python3
"""Enhanced two-stage story generation unit tests.

Covers the Chinese-oriented multi-stage pipeline (structure design -> scene
writing + scene visual planning) that reuses ScriptLLM for truncation
detection / retry without adopting script_studio's English long-narration
contract.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from story.enhanced_story import (  # noqa: E402
    EnhancedStoryError,
    export_scene_visual,
    generate_enhanced_story,
    load_scene_visual,
    scene_semantic_for,
)
from story.script_studio.llm import (  # noqa: E402
    ChatRequest,
    ScriptLLM,
)


def _structure_payload() -> dict:
    return {
        "version": "1.0",
        "title": "小水滴的旅行",
        "characters": [
            {"name": "小水滴", "role": "主角", "goal": "汇入大海", "obstacle": "烈日"}
        ],
        "beats": [
            {"order": 1, "act": "开端", "summary": "小水滴从云朵落下", "visual_anchor": "云朵"},
            {"order": 2, "act": "发展", "summary": "小水滴汇入溪流", "visual_anchor": "溪流"},
            {"order": 3, "act": "发展", "summary": "小水滴被烈日蒸发", "visual_anchor": "烈日"},
            {"order": 4, "act": "高潮", "summary": "小水滴再次凝结成云", "visual_anchor": "云层"},
            {"order": 5, "act": "结局", "summary": "小水滴重新落回大地", "visual_anchor": "大地"},
        ],
    }


def _scenes_payload() -> dict:
    return {
        "version": "1.0",
        "segments": [
            {
                "text": "小水滴从云朵轻轻落下",
                "scene": {
                    "subject": "小水滴",
                    "environment": "天空",
                    "action": "从云朵飘落",
                    "objects": ["云朵"],
                },
            },
            {
                "text": "小水滴汇入清澈的溪流",
                "scene": {
                    "subject": "小水滴",
                    "environment": "山谷溪流",
                    "action": "顺流而下",
                    "objects": ["石头", "水草"],
                },
            },
            {
                "text": "烈日把水滴蒸成水汽",
                "scene": {
                    "subject": "小水滴",
                    "environment": "河岸",
                    "action": "被蒸发生成水汽",
                    "objects": ["太阳"],
                },
            },
            {
                "text": "水汽在高空凝结成云",
                "scene": {
                    "subject": "云层",
                    "environment": "高空",
                    "action": "凝结成云",
                    "objects": ["水汽"],
                },
            },
            {
                "text": "雨滴重新滋润干涸的大地",
                "scene": {
                    "subject": "雨滴",
                    "environment": "大地",
                    "action": "落到地面",
                    "objects": ["禾苗"],
                },
            },
        ],
    }


class _SequencedProvider:
    """Provider returning queued replies (structure then scenes)."""

    name = "mock-enhanced"

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.calls: list[tuple[str, str]] = []

    def chat(self, system_prompt, user_prompt, temperature=0.0):
        self.calls.append((system_prompt, user_prompt))
        if not self.replies:
            raise AssertionError("provider 调用次数超出预期")
        return self.replies.pop(0)


class GenerateEnhancedStoryTests(unittest.TestCase):
    def test_returns_canonical_story_and_scene_visual(self) -> None:
        provider = _SequencedProvider(
            [json.dumps(_structure_payload(), ensure_ascii=False),
             json.dumps(_scenes_payload(), ensure_ascii=False)]
        )
        result = generate_enhanced_story(
            "水的循环", provider, provider_name="mock-enhanced"
        )
        story = result["story"]
        self.assertEqual(story["version"], "1.0")
        self.assertEqual(story["title"], "小水滴的旅行")
        self.assertEqual(len(story["segments"]), 5)
        # Canonical segments only carry "text".
        for seg in story["segments"]:
            self.assertEqual(set(seg.keys()), {"text"})
        visual = result["scene_visual"]
        self.assertEqual(len(visual["scenes"]), 5)
        self.assertEqual(visual["scenes"][0]["subject"], "小水滴")
        self.assertEqual(result["provider"], "mock-enhanced")

    def test_calls_script_llm_with_two_stages(self) -> None:
        provider = _SequencedProvider(
            [json.dumps(_structure_payload(), ensure_ascii=False),
             json.dumps(_scenes_payload(), ensure_ascii=False)]
        )
        generate_enhanced_story("水的循环", provider)
        self.assertEqual(len(provider.calls), 2)
        self.assertIn("故事骨架", provider.calls[0][0])
        self.assertIn("故事骨架", provider.calls[1][0])

    def test_rejects_non_consecutive_orders(self) -> None:
        structure = _structure_payload()
        structure["beats"][1]["order"] = 3
        provider = _SequencedProvider([json.dumps(structure, ensure_ascii=False)])
        with self.assertRaises(EnhancedStoryError):
            generate_enhanced_story("水的循环", provider)

    def test_rejects_segment_count_mismatch(self) -> None:
        scenes = _scenes_payload()
        scenes["segments"] = scenes["segments"][:3]
        provider = _SequencedProvider(
            [json.dumps(_structure_payload(), ensure_ascii=False),
             json.dumps(scenes, ensure_ascii=False)]
        )
        with self.assertRaises(EnhancedStoryError):
            generate_enhanced_story("水的循环", provider)

    def test_rejects_missing_subject_or_action(self) -> None:
        scenes = _scenes_payload()
        scenes["segments"][0]["scene"]["action"] = ""
        provider = _SequencedProvider(
            [json.dumps(_structure_payload(), ensure_ascii=False),
             json.dumps(scenes, ensure_ascii=False)]
        )
        with self.assertRaises(EnhancedStoryError):
            generate_enhanced_story("水的循环", provider)

    def test_rejects_empty_topic(self) -> None:
        provider = _SequencedProvider([])
        with self.assertRaises(EnhancedStoryError):
            generate_enhanced_story("   ", provider)


class SceneSemanticForTests(unittest.TestCase):
    def test_returns_none_for_missing_plan(self) -> None:
        self.assertIsNone(scene_semantic_for({}, 0))
        self.assertIsNone(scene_semantic_for(None, 0))

    def test_returns_semantic_for_index(self) -> None:
        visual = {
            "scenes": [
                {"subject": "A", "environment": "E", "action": "M", "objects": ["o1"]}
            ]
        }
        semantic = scene_semantic_for(visual, 0)
        self.assertEqual(semantic["subject"], "A")
        self.assertEqual(semantic["objects"], ["o1"])

    def test_returns_none_out_of_range(self) -> None:
        visual = {"scenes": [{"subject": "A"}]}
        self.assertIsNone(scene_semantic_for(visual, 5))


class ExportLoadSceneVisualTests(unittest.TestCase):
    def test_round_trip(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "scene-visual.json"
            plan = {"version": "1.0", "scenes": [{"subject": "A"}]}
            export_scene_visual(plan, str(path))
            loaded = load_scene_visual(str(path))
            self.assertEqual(loaded["scenes"][0]["subject"], "A")

    def test_load_missing_returns_none(self) -> None:
        with TemporaryDirectory() as tmp:
            self.assertIsNone(load_scene_visual(str(Path(tmp) / "nope.json")))


class ScriptLLMReuseSmokeTest(unittest.TestCase):
    """Smoke: ScriptLLM wraps a kwarg-capable provider without token budget."""

    def test_wraps_provider(self) -> None:
        provider = _SequencedProvider(
            [json.dumps(_structure_payload(), ensure_ascii=False)]
        )
        llm = ScriptLLM(provider, max_output_tokens=None, provider_name="mock-enhanced")
        request = ChatRequest(
            system="系统", user="用户", temperature=0.0, stage="structure"
        )
        text, record = llm.chat(request)
        self.assertIsInstance(text, str)
        self.assertFalse(record.truncated)


if __name__ == "__main__":
    unittest.main()
