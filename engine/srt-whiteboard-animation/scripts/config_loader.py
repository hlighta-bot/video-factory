#!/usr/bin/env python3
"""配置加载器：TOML 配置文件 + 独立 Prompt 文件加载。

为三个主入口（story_from_topic / story_pipeline / video_pipeline）提供
"内置默认值 < 配置文件 < 命令行" 的三级合并，以及从 prompts/ 目录加载
故事 Prompt 的能力。仅依赖标准库 tomllib（Python >= 3.11）。

配置文件路径按四层优先级解析（见 resolve_config_path）：
  1. 命令行显式 --config <path>
  2. 环境变量 S2V_CONFIG
  3. config/local.toml（存在则用，用于私人运行参数，已被 .gitignore 忽略）
  4. config/default.toml（干净模板，等同于全部内置默认值）
三个入口通过同一个 apply_config 走同一套解析逻辑，行为一致。

设计要点：
  - apply_config(parser, argv) 在 parser 上注册 --config，用 parse_known_args 预解析
    出显式配置路径，再按四层优先级解析出实际生效的配置文件，读取 TOML，
    把键通过 set_defaults 设为默认值。
    配置键名 == argparse dest。命令行显式值始终优先（parse_args 覆盖 set_defaults）。
  - 配置文件缺失或 TOML 语法错误：打印告警到 stderr，回退内置默认，不中断。
  - 未知键、类型不符：告警并忽略该项。
  - 配置提供必填参数（如 topic）时，把对应 action.required 置为 False。
  - 路径类键的相对路径基于 ENGINE_ROOT 解析；命令行传入路径保持原行为（基于 CWD）。
"""
from __future__ import annotations

import argparse
import os
import sys
import tomllib
from pathlib import Path

# 引擎根：scripts/ 的上一级，与 story_from_topic.ENGINE_ROOT 一致。
ENGINE_ROOT = Path(__file__).resolve().parent.parent

# 干净模板：所有键都等于内置默认值，直接启用不改变行为。
DEFAULT_CONFIG = ENGINE_ROOT / "config" / "default.toml"

# 私人配置：不入库（见 .gitignore），存在时自动优先于模板。
LOCAL_CONFIG = ENGINE_ROOT / "config" / "local.toml"

# 环境变量形式的配置路径覆盖。
CONFIG_ENV_VAR = "S2V_CONFIG"

# 提示文件默认目录
PROMPTS_DIR = ENGINE_ROOT / "prompts"

# 配置值需基于 ENGINE_ROOT 解析相对路径的 dest 集合。
# output_dir 仅存在于 story_from_topic；output 是 story_pipeline / video_pipeline
# 的 --output（同为输出目录），故一并纳入，保持语义一致。
_PATH_DESTS = frozenset({
    "output_dir",
    "output",
    "story_output",
    "srt_output",
    "image",
    "env_py",
})

_PROMPT_NAMES = ("structure", "scenes", "system")

# 最近一次 apply_config 解析到的配置路径（str 或 Path）。
# load_prompt 在未显式传 config_path 时默认使用它，使配置 [prompts] 表能作用于
# enhanced_story / openai_provider 的 Prompt 加载，且无需修改它们的函数签名。
# 初始为 None；load_prompt 在 _ACTIVE_CONFIG 为空时按四层优先级重新解析。
_ACTIVE_CONFIG: str | Path | None = None

# 三个主入口 parser 的 dest 并集。
# 有些键只属于某一个入口（例如 group_target 只属于 video_pipeline、output_dir 只属于
# story_from_topic），同一份配置被其它入口读取时出现这些键属于正常现象，静默跳过；
# 只有完全不属于任何入口的键才视为未知键并告警。
_KNOWN_DESTS = frozenset({
    # story_from_topic
    "topic", "provider", "output_dir", "story_output", "srt_output", "renderer",
    "tts", "voice_profile", "visual_setting", "image_provider", "render_only",
    "asset_root", "image", "env_py", "chars_per_second", "pause_ms",
    "allow_overwrite", "resume", "enhance",
    # story_pipeline 独有
    "story", "output", "scene_visual",
    # video_pipeline 独有
    "srt", "input", "list_voices", "background_map", "group_target",
    # 预留：步骤 5 接入 --temperature 后由入口 parser 提供
    "temperature",
})


def _warn(message: str) -> None:
    print(f"[warn][config] {message}", file=sys.stderr)


# ---------------------------------------------------------------------------
# 配置路径解析（四层优先级）
# ---------------------------------------------------------------------------

def resolve_config_path(cli_config: str | Path | None = None) -> Path:
    """按四层优先级解析出实际生效的配置文件路径。

    优先级：显式 --config > 环境变量 S2V_CONFIG > config/local.toml > config/default.toml。
    只做路径决策，不检查文件是否存在（缺失文件交给 load_config 告警回退）。
    """
    if cli_config:
        return Path(str(cli_config)).expanduser()
    env_value = os.environ.get(CONFIG_ENV_VAR, "").strip()
    if env_value:
        return Path(env_value).expanduser()
    if LOCAL_CONFIG.is_file():
        return LOCAL_CONFIG
    return DEFAULT_CONFIG


# ---------------------------------------------------------------------------
# 配置加载
# ---------------------------------------------------------------------------

def load_config(config_path: str | Path | None = None) -> dict:
    """读取 TOML 配置；文件缺失或解析失败时返回空 dict 并告警（不中断）。

    config_path 为 None 时按四层优先级解析（等价于直接使用 resolve_config_path）。
    """
    path = Path(config_path) if config_path else resolve_config_path(None)
    if not path.exists():
        _warn(f"配置文件不存在: {path}；回退到内置默认值")
        return {}
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except (tomllib.TOMLDecodeError, OSError) as exc:
        _warn(f"配置文件 TOML 解析失败: {path}: {exc}；回退到内置默认值")
        return {}
    if not isinstance(data, dict):
        _warn(f"配置文件顶层必须是表: {path}；回退到内置默认值")
        return {}
    return data


def _resolve_path(value: str) -> str:
    """相对路径基于 ENGINE_ROOT 解析，绝对路径原样保留（返回绝对字符串）。"""
    p = Path(value)
    if not p.is_absolute():
        p = ENGINE_ROOT / p
    return str(p.resolve())


def _coerce(action: argparse.Action, value: object) -> object | None:
    """按 action 的类型/choices 校验并转换配置值；非法返回 None（表示忽略该项）。"""
    # BooleanOptionalAction（--enhance / --no-enhance）：期望 bool
    bool_optional = getattr(argparse, "BooleanOptionalAction", None)
    if bool_optional is not None and isinstance(action, bool_optional):
        if isinstance(value, bool):
            return value
        _warn(f"键 {action.dest} 需要布尔值，得到 {type(value).__name__}；忽略该项")
        return None
    # store_true：期望 bool
    if isinstance(action, argparse._StoreTrueAction):
        if isinstance(value, bool):
            return value
        _warn(f"键 {action.dest} 需要布尔值，得到 {type(value).__name__}；忽略该项")
        return None
    # store_false：期望 bool
    if isinstance(action, argparse._StoreFalseAction):
        if isinstance(value, bool):
            return value
        _warn(f"键 {action.dest} 需要布尔值，得到 {type(value).__name__}；忽略该项")
        return None
    # append：期望 list
    if isinstance(action, argparse._AppendAction):
        if isinstance(value, list):
            return value
        _warn(f"键 {action.dest} 需要列表，得到 {type(value).__name__}；忽略该项")
        return None
    # 常规 store：按 action.type 转换
    if action.type is not None:
        try:
            converted = action.type(value)
        except (TypeError, ValueError) as exc:
            _warn(f"键 {action.dest} 值 {value!r} 转换失败: {exc}；忽略该项")
            return None
    else:
        # 无 type（字符串类参数）：接受 str，标量数字转 str，布尔告警忽略。
        if isinstance(value, str):
            converted = value
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            converted = str(value)
        else:
            _warn(f"键 {action.dest} 值类型 {type(value).__name__} 不适用字符串参数；忽略该项")
            return None
    # choices 校验
    if action.choices is not None and converted not in action.choices:
        _warn(
            f"键 {action.dest} 值 {converted!r} 不在合法选项 {list(action.choices)} 中；忽略该项"
        )
        return None
    return converted


def _action_by_dest(parser: argparse.ArgumentParser, dest: str) -> argparse.Action | None:
    for action in parser._actions:
        if action.dest == dest:
            return action
    return None


def _apply_config_values(parser: argparse.ArgumentParser, config: dict) -> None:
    """把配置键通过 set_defaults 设为默认值；未知键/类型不符告警忽略。"""
    for key, value in config.items():
        if key == "prompts":
            # [prompts] 表仅供 load_prompt 使用，不作为 argparse 默认值。
            continue
        if isinstance(value, dict):
            # 其他嵌套表没有对应 argparse dest，视为未知配置节。
            _warn(f"未知配置节: [{key}]；忽略")
            continue
        action = _action_by_dest(parser, key)
        if action is None:
            if key in _KNOWN_DESTS:
                # 该键属于其它入口的 CLI，本入口不适用：静默跳过。
                continue
            _warn(f"未知配置键: {key}；忽略")
            continue
        converted = _coerce(action, value)
        if converted is None:
            continue
        if action.dest in _PATH_DESTS and isinstance(converted, str):
            converted = _resolve_path(converted)
        # 配置提供必填参数：取消 required，允许命令行不传。
        if getattr(action, "required", False):
            action.required = False
        parser.set_defaults(**{action.dest: converted})


def apply_config(parser: argparse.ArgumentParser, argv: list[str] | None = None) -> argparse.ArgumentParser:
    """在 parser 上注册 --config 并按四层优先级应用配置默认值。

    配置生效优先级（低到高）：内置默认值 < 配置文件 < 命令行。
    配置文件本身的选取优先级（高到低）：
        显式 --config > $S2V_CONFIG > config/local.toml > config/default.toml
    返回 parser 以便链式调用。argv 为 None 时使用 sys.argv[1:]。

    未显式传 --config 时，解析结果的路径会写回 --config 的默认值，
    使得 args.config 始终能反映实际生效的配置文件。
    """
    parser.add_argument(
        "--config",
        default=None,
        help=(
            "Path to TOML config file (default: $S2V_CONFIG, then "
            f"{LOCAL_CONFIG} if present, else {DEFAULT_CONFIG})"
        ),
    )
    argv_list = list(sys.argv[1:] if argv is None else argv)

    # 预解析配置路径前临时关闭 required，避免 topic 等必填参数阻断预解析。
    required_state: dict[int, bool] = {}
    for action in parser._actions:
        if getattr(action, "required", False):
            required_state[id(action)] = action.required
            action.required = False
    try:
        pre, _unknown = parser.parse_known_args(argv_list)
    finally:
        for action in parser._actions:
            aid = id(action)
            if aid in required_state:
                action.required = required_state[aid]

    # 四层优先级解析：pre.config 为 None 表示命令行未显式指定。
    resolved = resolve_config_path(pre.config)

    global _ACTIVE_CONFIG
    # 记录当前生效配置路径，供 load_prompt 使用（无需显式传 config_path）。
    _ACTIVE_CONFIG = str(resolved)
    # 让未显式传 --config 时 args.config 也等于实际生效路径。
    parser.set_defaults(config=str(resolved))
    config = load_config(resolved)
    if config:
        _apply_config_values(parser, config)
    return parser


# ---------------------------------------------------------------------------
# Prompt 加载
# ---------------------------------------------------------------------------

def _prompt_path(name: str, config_path: str | Path | None) -> Path | None:
    """从配置的 [prompts] 表取指定 Prompt 文件路径；未配置或缺失返回 None。"""
    config = load_config(config_path)
    prompts = config.get("prompts")
    if not isinstance(prompts, dict):
        return None
    raw = prompts.get(name)
    if not isinstance(raw, str) or not raw.strip():
        return None
    return Path(_resolve_path(raw))


def load_prompt(name: str, fallback: str, config_path: str | Path | None = None) -> str:
    """加载 Prompt 文件；文件缺失或为空时回退到 fallback 并告警。

    name 取 structure / scenes / system。
    路径优先级：配置 [prompts].<name> > prompts/<name>.md > fallback。

    config_path 未显式指定时，优先使用最近一次 apply_config 记录的 _ACTIVE_CONFIG，
    为空时按四层优先级重新解析（resolve_config_path）。
    """
    if name not in _PROMPT_NAMES:
        _warn(f"未知 Prompt 名: {name}；使用内置 fallback")
        return fallback
    effective = config_path
    if effective is None:
        effective = _ACTIVE_CONFIG if _ACTIVE_CONFIG is not None else resolve_config_path(None)
    path = _prompt_path(name, effective)
    if path is None:
        path = PROMPTS_DIR / f"{name}.md"
    if not path.exists():
        _warn(f"Prompt 文件不存在: {path}；使用内置 fallback")
        return fallback
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        _warn(f"Prompt 文件读取失败: {path}: {exc}；使用内置 fallback")
        return fallback
    if not text.strip():
        _warn(f"Prompt 文件为空: {path}；使用内置 fallback")
        return fallback
    return text
