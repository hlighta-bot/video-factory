"""多阶段增强故事生成：结构设计 → 场景写作 → 场景级视觉策划。

目的:
    解决三个已知问题:
    1. 故事质量不足 —— 单步 prompt 一次性写完所有段落，段落之间缺乏因果与
       戏剧结构（开端/发展/高潮/结局）。
    2. 画面连贯性差 —— 每张图孤立生成，不知道前情与后文。
    3. 图像与故事关联不强 —— 场景视觉语义依赖规则匹配（extract_visual_semantic），
       复杂中文句常回退到通用占位符。

本模块:
    - 复用现有 ``StoryProvider.chat()``（SenseNova/Gemini/Zhipu/Grok 均可），
      不引入新 provider、不触网逻辑重复。
    - 复用 ``ScriptLLM``（截断检测 / 重试 / 调用日志），但**不**复用 script_studio
      的英文长叙事契约（450-650 词 / 40-60 段 / 6 act），因为本项目 story 是
      中文短故事（3-12 段 / 每段 8-30 字）。
    - 两阶段生成:
        1. ``STRUCTURE_PROMPT`` 产出故事骨架（标题、人物、因果链、每段视觉锚点）。
        2. ``SCENES_PROMPT`` 基于骨架产出每段旁白 + 该段场景视觉策划。
    - 输出 canonical story JSON（``{"version","title","segments":[{"text"}]}``）
      与一个并行 ``scene_visual`` 结构（每段的 subject/environment/action/objects），
      供审查 / 落盘，不改动 story_schema.py。

非目标:
    - 不修改 story_schema.py 的 canonical 字段约束。
    - 不改变任何 Provider 的实现。
    - 不引入网络之外的依赖。
"""

from __future__ import annotations

import json
import re
from typing import Any

from .base import StoryProvider
from .config import load_project_env
from .script_studio.llm import ChatRequest, ScriptLLM

try:  # scripts/ 位于 sys.path 时（直接运行脚本 / PYTHONPATH=scripts / 测试）
    from config_loader import load_prompt
except ImportError:  # scripts 被当作包导入时（如 scripts.story.enhanced_story）
    from ..config_loader import load_prompt  # type: ignore[no-redef]


# ---------------------------------------------------------------------------
# 阶段一：故事结构设计
# ---------------------------------------------------------------------------

STRUCTURE_PROMPT = (
    "你是一位面向儿童科普动画的资深故事设计师。请为一个中文短动画视频设计故事骨架。\n"
    "主题：<TOPIC>\n"
    "要求：\n"
    "1. 设计一个有因果链条的完整故事：开端（提出疑问）→ 发展（两次递进）→ "
    "高潮（核心冲突）→ 结局（后果与领悟）。不要平铺直叙地罗列事件。\n"
    "2. 明确主角与关键配角（若有），以及他们各自的目标与阻碍。\n"
    "3. 故事总时长约 60-120 秒，共 4-10 个场景段；每段是一句可独立朗读、"
    "可独立作画的中文短句（8-30 字）。\n"
    "4. 每段必须包含至少一个**具体可见的视觉锚点**（物体、动作、天气、空间细节、"
    "手势），不能用抽象概念（如'希望''成长''勇气'）单独充当画面。\n"
    "5. 相邻段落之间用明确的因果/转折连接词衔接（于是、可是、接着、没想到、终于等），"
    "让故事形成连续的事件流。\n"
    "6. 保持主题相关的准确性，不编造与主题无关的情节。\n"
    "输出严格 JSON（无 markdown 代码围栏、无多余文字、无额外键），结构：\n"
    "{\n"
    '  "version": "1.0",\n'
    '  "title": "故事标题",\n'
    '  "characters": [{"name": "角色名", "role": "主角|配角", "goal": "目标", "obstacle": "阻碍"}],\n'
    '  "beats": [\n'
    '    {"order": 1, "act": "开端|发展|高潮|结局", "summary": "本段发生了什么", '
    '"visual_anchor": "可画的物体/动作/场景"}\n'
    "  ]\n"
    "}\n"
    "约束：beats 数组长度 4-10，act 只能取上述四个值，order 从 1 连续递增。"
)


# ---------------------------------------------------------------------------
# 阶段二：场景写作 + 场景级视觉策划
# ---------------------------------------------------------------------------

SCENES_PROMPT = (
    "你是一位中文旁白作家。基于下面的故事骨架，写出每段旁白并为每段规划可作画的场景。\n"
    "故事骨架：<STRUCTURE>\n"
    "要求：\n"
    "1. 每段旁白是一个可独立朗读的中文短句（8-30 字），严格按 beats 的 order 顺序；"
    "段与段之间保持因果/转折衔接，形成连续事件流。\n"
    "2. 每段场景视觉策划必须具体可画：subject（主体）、environment（环境）、"
    "action（可见动作）、objects（其他可见物体，最多 4 个）。不要用抽象名词。\n"
    "3. 场景策划需与视觉设定兼容：文化、时代、角色外观保持一致（由下游注入，"
    "本层只给出场景内主体/环境/动作/物体）。\n"
    "4. 保持主角在各段一致；若某段主角未出现，objects 里仍要有与故事主线相关的物体。\n"
    "输出严格 JSON（无 markdown 代码围栏、无多余文字），结构：\n"
    "{\n"
    '  "version": "1.0",\n'
    '  "segments": [\n'
    "    {\n"
    '      "text": "本段旁白",\n'
    '      "scene": {\n'
    '        "subject": "主体",\n'
    '        "environment": "环境",\n'
    '        "action": "可见动作",\n'
    '        "objects": ["物体1", "物体2"]\n'
    "      }\n"
    "    }\n"
    "  ]\n"
    "}\n"
    "约束：segments 数组长度与骨架 beats 相同且顺序一致；每段 scene 至少含 subject "
    "与 action，environment 为空字符串表示通用/天空背景。"
)


# ---------------------------------------------------------------------------
# JSON 解析（容错：剥 markdown 围栏 + 截取首个对象）
# ---------------------------------------------------------------------------

_JSON_OBJECT_RE = re.compile(r"\{[\s\S]*\}")


class EnhancedStoryError(ValueError):
    """Raised when enhanced story generation cannot produce valid output."""


def _parse_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        match = _JSON_OBJECT_RE.search(text)
        if not match:
            raise EnhancedStoryError("provider 返回内容不包含 JSON 对象")
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError as exc:
            raise EnhancedStoryError(f"provider 返回无效 JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise EnhancedStoryError("provider 返回 JSON 根节点必须是对象")
    return parsed


def _as_text(value: Any, fallback: str = "") -> str:
    return str(value or fallback).strip()


def _as_text_list(value: Any, limit: int = 4) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in items:
            items.append(text)
        if len(items) >= limit:
            break
    return items


# ---------------------------------------------------------------------------
# 生成入口
# ---------------------------------------------------------------------------


def generate_enhanced_story(
    topic: str,
    provider: StoryProvider,
    *,
    provider_name: str | None = None,
    temperature: float = 0.0,
) -> dict[str, Any]:
    """多阶段生成增强故事，返回 canonical story + 场景视觉策划。

    Args:
        topic: 主题文本。
        provider: 具备 ``chat(system, user, temperature)`` 的 StoryProvider。
        provider_name: 日志标识，默认取 provider.name。
        temperature: 采样温度（默认 0.0 确定性）。

    Returns:
        dict: ``{"story": <canonical>, "scene_visual": {...}, "provider": name}``

    Raises:
        EnhancedStoryError: 任一阶段无法产出合法结构。
    """
    if not topic.strip():
        raise EnhancedStoryError("topic 必须是非空字符串")
    name = provider_name or getattr(provider, "name", type(provider).__name__)

    # ScriptLLM 复用截断检测/重试；max_output_tokens=None 表示沿用 provider 默认
    # （OpenAI 系 provider 无法落实 token 预算，显式传 None 避免能力错误）。
    llm = ScriptLLM(provider, max_output_tokens=None, provider_name=name)

    # --- 阶段一：结构 ---
    structure_user = load_prompt("structure", STRUCTURE_PROMPT).replace(
        "<TOPIC>", topic.strip()
    )
    structure_raw = _llm_chat(llm, structure_user, "structure", temperature)
    structure = _parse_json_object(structure_raw)
    beats = _validate_structure(structure)

    # --- 阶段二：场景写作 + 视觉策划 ---
    structure_json = json.dumps(structure, ensure_ascii=False)
    scenes_user = load_prompt("scenes", SCENES_PROMPT).replace(
        "<STRUCTURE>", structure_json
    )
    scenes_raw = _llm_chat(llm, scenes_user, "scenes", temperature)
    scenes = _parse_json_object(scenes_raw)

    segments, scene_visual = _validate_scenes(scenes, beats)

    story = {
        "version": "1.0",
        "title": _as_text(structure.get("title"), fallback=topic.strip()[:20] or "Untitled"),
        "segments": [{"text": text} for text in segments],
    }
    return {
        "story": story,
        "scene_visual": {
            "version": "1.0",
            "title": story["title"],
            "scenes": scene_visual,
        },
        "provider": name,
    }


def _llm_chat(llm: ScriptLLM, user_prompt: str, stage: str, temperature: float) -> str:
    """调用 ScriptLLM 一次；截断则重试一次，仍失败抛 EnhancedStoryError。"""
    request = ChatRequest(
        system=user_prompt,
        user="请严格按要求输出 JSON。",
        temperature=temperature,
        stage=stage,
    )
    outcome = llm.chat_with_retries(request, max_attempts=2, retry_on_truncation=True)
    if outcome.truncation.truncated:
        raise EnhancedStoryError(
            f"{stage} 阶段输出疑似截断（{'; '.join(outcome.truncation.reasons)}）"
        )
    return outcome.text


def _validate_structure(structure: dict[str, Any]) -> list[dict[str, Any]]:
    """校验并规范化阶段一骨架的 beats 数组。"""
    raw_beats = structure.get("beats")
    if not isinstance(raw_beats, list) or not raw_beats:
        raise EnhancedStoryError("结构阶段缺少非空 beats 数组")
    beats: list[dict[str, Any]] = []
    seen_orders: set[int] = set()
    for index, entry in enumerate(raw_beats):
        if not isinstance(entry, dict):
            raise EnhancedStoryError(f"beats[{index}] 必须是对象")
        order = entry.get("order")
        try:
            order_int = int(order)
        except (TypeError, ValueError) as exc:
            raise EnhancedStoryError(f"beats[{index}].order 必须是整数") from exc
        if order_int != index + 1:
            raise EnhancedStoryError(
                f"beats[{index}].order 应为连续递增 {index + 1}，得到 {order_int}"
            )
        if order_int in seen_orders:
            raise EnhancedStoryError(f"beats[{index}].order 重复: {order_int}")
        seen_orders.add(order_int)
        beats.append(
            {
                "order": order_int,
                "act": _as_text(entry.get("act"), fallback="发展"),
                "summary": _as_text(entry.get("summary")),
                "visual_anchor": _as_text(entry.get("visual_anchor")),
            }
        )
    if not 4 <= len(beats) <= 10:
        raise EnhancedStoryError(f"beats 数量应为 4-10，得到 {len(beats)}")
    return beats


def _validate_scenes(
    scenes: dict[str, Any], beats: list[dict[str, Any]]
) -> tuple[list[str], list[dict[str, Any]]]:
    """校验并规范化阶段二的 segments 与场景视觉策划。"""
    raw_segments = scenes.get("segments")
    if not isinstance(raw_segments, list) or not raw_segments:
        raise EnhancedStoryError("场景阶段缺少非空 segments 数组")
    if len(raw_segments) != len(beats):
        raise EnhancedStoryError(
            f"segments 数量 {len(raw_segments)} 与骨架 beats 数量 {len(beats)} 不一致"
        )

    texts: list[str] = []
    visual_list: list[dict[str, Any]] = []
    for index, entry in enumerate(raw_segments):
        if not isinstance(entry, dict):
            raise EnhancedStoryError(f"segments[{index}] 必须是对象")
        text = _as_text(entry.get("text"))
        if not text:
            raise EnhancedStoryError(f"segments[{index}].text 为空")
        if not 8 <= len(text) <= 40:
            raise EnhancedStoryError(
                f"segments[{index}].text 长度应为 8-40 字，得到 {len(text)}"
            )
        texts.append(text)

        scene = entry.get("scene") if isinstance(entry.get("scene"), dict) else {}
        subject = _as_text(scene.get("subject"))
        action = _as_text(scene.get("action"))
        if not subject or not action:
            raise EnhancedStoryError(
                f"segments[{index}].scene 缺少 subject 或 action（必须具体可画）"
            )
        visual_list.append(
            {
                "order": index + 1,
                "text": text,
                "act": beats[index]["act"],
                "subject": subject,
                "environment": _as_text(scene.get("environment")),
                "action": action,
                "objects": _as_text_list(scene.get("objects")),
                "visual_anchor": beats[index]["visual_anchor"],
            }
        )
    return texts, visual_list


# ---------------------------------------------------------------------------
# 场景视觉策划查询：供图像 prompt 层按场景索引取语义
# ---------------------------------------------------------------------------


def scene_semantic_for(visual_plan: dict[str, Any], index: int) -> dict[str, Any] | None:
    """从 scene_visual 结构中取第 index 段（0 基）的场景语义，缺省返回 None。"""
    scenes = (visual_plan or {}).get("scenes") or []
    if not scenes or not (0 <= index < len(scenes)):
        return None
    entry = scenes[index]
    if not isinstance(entry, dict):
        return None
    return {
        "subject": entry.get("subject") or "",
        "environment": entry.get("environment") or "",
        "action": entry.get("action") or "",
        "objects": list(entry.get("objects") or []),
    }


def export_scene_visual(visual_plan: dict[str, Any], path: str) -> None:
    """把场景视觉策划落盘（UTF-8、缩进 2）。"""
    from pathlib import Path

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(visual_plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def load_scene_visual(path: str) -> dict[str, Any] | None:
    """从磁盘加载 scene_visual JSON；文件缺失或无效时返回 None。"""
    from pathlib import Path

    target = Path(path)
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


__all__ = [
    "STRUCTURE_PROMPT",
    "SCENES_PROMPT",
    "EnhancedStoryError",
    "generate_enhanced_story",
    "scene_semantic_for",
    "export_scene_visual",
    "load_scene_visual",
]
