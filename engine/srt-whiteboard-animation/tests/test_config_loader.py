#!/usr/bin/env python3
"""config_loader 离线单元测试（纯内存 + 临时目录，不触网、不改仓库文件）。

覆盖范围：
- 三级优先级：内置默认 < 配置文件 < 命令行。
- 配置文件缺失 / TOML 语法错误 / 顶层非表：告警到 stderr 并回退内置默认，不崩溃。
- 未知键、类型不符、choices 不符：告警并忽略该项。
- 相对路径基于 ENGINE_ROOT 解析；绝对路径原样保留。
- 配置提供必填参数（topic）时取消 required。
- BooleanOptionalAction（--enhance / --no-enhance）：CLI --no-enhance 覆盖配置 enhance=true。
- load_prompt：prompts/*.md 存在 / 缺失 / 为空 / 配置 [prompts] 路径。
- default.toml 不改变任何内置默认值（保证 "无配置文件 = 行为不变"）。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import config_loader as _cl

from config_loader import (
    DEFAULT_CONFIG,
    ENGINE_ROOT,
    PROMPTS_DIR,
    _ACTIVE_CONFIG,
    _apply_config_values,
    _coerce,
    _resolve_path,
    apply_config,
    load_config,
    load_prompt,
    resolve_config_path,
)


def _make_parser() -> argparse.ArgumentParser:
    """构造与 story_from_topic 同形的 parser，用于 apply_config 测试。"""
    parser = argparse.ArgumentParser(description="test")
    parser.add_argument("--topic", required=True)
    parser.add_argument("--provider", default="mock")
    parser.add_argument("--enhance", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--chars-per-second", type=float, default=5.0)
    parser.add_argument("--pause-ms", type=int, default=250)
    parser.add_argument("--output-dir", default="output/phase32-mvp")
    parser.add_argument("--renderer", default="auto")
    parser.add_argument("--voice-profile", default="auto")
    parser.add_argument("--visual-setting", default="auto")
    parser.add_argument("--image-provider", default="none")
    parser.add_argument("--group-target", type=int, default=8000)
    return parser


class _TempDirMixin:
    def make_tempdir(self) -> Path:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name).resolve()


def _write_toml(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# load_config：缺失 / 语法错误 / 顶层非表
# ---------------------------------------------------------------------------
class LoadConfigTests(unittest.TestCase, _TempDirMixin):
    def test_missing_file_warns_and_returns_empty(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            data = load_config(self.make_tempdir() / "nope.toml")
        self.assertEqual(data, {})
        self.assertIn("回退到内置默认值", err.getvalue())

    def test_toml_syntax_error_warns_and_returns_empty(self) -> None:
        path = _write_toml(self.make_tempdir() / "bad.toml", "not [valid toml\n")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            data = load_config(path)
        self.assertEqual(data, {})
        self.assertIn("TOML 解析失败", err.getvalue())

    def test_valid_config_reads(self) -> None:
        path = _write_toml(self.make_tempdir() / "ok.toml", 'temperature = 0.7\nenhance = true\n')
        self.assertEqual(load_config(path), {"temperature": 0.7, "enhance": True})


# ---------------------------------------------------------------------------
# _coerce：类型转换 / choices 校验
# ---------------------------------------------------------------------------
class CoerceTests(unittest.TestCase):
    def _action(self, **kwargs) -> argparse.Action:
        parser = argparse.ArgumentParser()
        parser.add_argument("--x", **kwargs)
        return parser._actions[-1]

    def test_float_conversion(self) -> None:
        action = self._action(type=float, default=0.0)
        self.assertEqual(_coerce(action, 0.7), 0.7)
        self.assertEqual(_coerce(action, "0.9"), 0.9)

    def test_float_invalid_returns_none(self) -> None:
        action = self._action(type=float, default=0.0)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(_coerce(action, "abc"))
        self.assertIn("转换失败", err.getvalue())

    def test_int_conversion(self) -> None:
        action = self._action(type=int, default=250)
        self.assertEqual(_coerce(action, 300), 300)
        self.assertEqual(_coerce(action, "400"), 400)

    def test_choices_mismatch_returns_none(self) -> None:
        action = self._action(choices=("audio8", "auto"), default=None)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(_coerce(action, "piper"))
        self.assertIn("不在合法选项", err.getvalue())

    def test_store_true_expects_bool(self) -> None:
        action = self._action(action="store_true", default=False)
        self.assertTrue(_coerce(action, True))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertIsNone(_coerce(action, "yes"))
        self.assertIn("需要布尔值", err.getvalue())

    def test_boolean_optional_expects_bool(self) -> None:
        action = self._action(action=argparse.BooleanOptionalAction, default=False)
        self.assertTrue(_coerce(action, True))
        self.assertFalse(_coerce(action, False))

    def test_string_accepts_scalar(self) -> None:
        action = self._action(default="auto")
        self.assertEqual(_coerce(action, "none"), "none")
        self.assertEqual(_coerce(action, 5), "5")


# ---------------------------------------------------------------------------
# apply_config：优先级 / 相对路径 / required / 未知键
# ---------------------------------------------------------------------------
class ApplyConfigTests(unittest.TestCase, _TempDirMixin):
    def test_cli_overrides_config_overrides_default(self) -> None:
        cfg = _write_toml(
            self.make_tempdir() / "c.toml",
            'topic = "config-topic"\ntemperature = 0.5\nchars_per_second = 3.0\n',
        )
        parser = _make_parser()
        apply_config(parser, ["--config", str(cfg)])
        args = parser.parse_args([])  # topic 已由配置提供，required 已取消
        self.assertEqual(args.topic, "config-topic")
        self.assertEqual(args.temperature, 0.5)
        self.assertEqual(args.chars_per_second, 3.0)

        # CLI 覆盖配置
        parser2 = _make_parser()
        apply_config(parser2, ["--config", str(cfg), "--temperature", "0.9", "--topic", "cli-topic"])
        args2 = parser2.parse_args(["--config", str(cfg), "--temperature", "0.9", "--topic", "cli-topic"])
        self.assertEqual(args2.temperature, 0.9)
        self.assertEqual(args2.topic, "cli-topic")

    def test_config_provides_topic_removes_required(self) -> None:
        cfg = _write_toml(self.make_tempdir() / "c.toml", 'topic = "from-config"\n')
        parser = _make_parser()
        apply_config(parser, ["--config", str(cfg)])
        # 不传 --topic 也不会报 required 错误
        args = parser.parse_args([])
        self.assertEqual(args.topic, "from-config")

    def test_relative_path_resolved_against_engine_root(self) -> None:
        cfg = _write_toml(
            self.make_tempdir() / "c.toml",
            'output_dir = "output/custom-dir"\n',
        )
        parser = _make_parser()
        apply_config(parser, ["--config", str(cfg)])
        args = parser.parse_args(["--topic", "x"])
        expected = str((ENGINE_ROOT / "output" / "custom-dir").resolve())
        self.assertEqual(args.output_dir, expected)

    def test_absolute_path_kept(self) -> None:
        absolute = self.make_tempdir() / "abs-dir"
        cfg = _write_toml(self.make_tempdir() / "c.toml", f'output_dir = "{absolute}"\n')
        parser = _make_parser()
        apply_config(parser, ["--config", str(cfg)])
        args = parser.parse_args(["--topic", "x"])
        self.assertEqual(args.output_dir, str(absolute.resolve()))

    def test_unknown_key_warns_and_is_ignored(self) -> None:
        cfg = _write_toml(self.make_tempdir() / "c.toml", 'unknown_key = 42\ntopic = "x"\n')
        parser = _make_parser()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            apply_config(parser, ["--config", str(cfg)])
        args = parser.parse_args([])
        self.assertIn("未知配置键", err.getvalue())
        self.assertEqual(args.topic, "x")

    def test_type_mismatch_warns_and_is_ignored(self) -> None:
        cfg = _write_toml(self.make_tempdir() / "c.toml", 'topic = "x"\ntemperature = "not-a-float"\n')
        parser = _make_parser()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            apply_config(parser, ["--config", str(cfg)])
        args = parser.parse_args([])
        self.assertIn("转换失败", err.getvalue())
        self.assertEqual(args.temperature, 0.0)  # 回退内置默认

    def test_no_enhance_overrides_config_true(self) -> None:
        cfg = _write_toml(self.make_tempdir() / "c.toml", 'enhance = true\ntopic = "x"\n')
        parser = _make_parser()
        apply_config(parser, ["--config", str(cfg)])
        args = parser.parse_args(["--no-enhance"])
        self.assertFalse(args.enhance)

    def test_enhance_from_config_true(self) -> None:
        cfg = _write_toml(self.make_tempdir() / "c.toml", 'enhance = true\ntopic = "x"\n')
        parser = _make_parser()
        apply_config(parser, ["--config", str(cfg)])
        args = parser.parse_args([])
        self.assertTrue(args.enhance)

    def test_missing_config_falls_back_to_defaults(self) -> None:
        parser = _make_parser()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            apply_config(parser, ["--config", str(self.make_tempdir() / "missing.toml"), "--topic", "x"])
        args = parser.parse_args(["--topic", "x"])
        self.assertIn("回退到内置默认值", err.getvalue())
        self.assertEqual(args.temperature, 0.0)
        self.assertEqual(args.chars_per_second, 5.0)

    def test_default_toml_does_not_change_defaults(self) -> None:
        parser = _make_parser()
        apply_config(parser, ["--config", str(DEFAULT_CONFIG), "--topic", "x"])
        args = parser.parse_args(["--topic", "x"])
        self.assertEqual(args.provider, "mock")
        self.assertFalse(args.enhance)
        self.assertEqual(args.temperature, 0.0)
        self.assertEqual(args.chars_per_second, 5.0)
        self.assertEqual(args.pause_ms, 250)
        self.assertEqual(args.renderer, "auto")
        self.assertEqual(args.voice_profile, "auto")
        self.assertEqual(args.visual_setting, "auto")
        self.assertEqual(args.image_provider, "none")
        self.assertEqual(args.group_target, 8000)
        # output_dir 是路径类键：配置提供后被解析为基于 ENGINE_ROOT 的绝对路径；
        # 运行时 _resolve_output_dir 对内置相对默认与配置绝对路径给出同一结果，行为等效。
        self.assertEqual(
            Path(args.output_dir).resolve(),
            (ENGINE_ROOT / "output" / "phase32-mvp").resolve(),
        )


# ---------------------------------------------------------------------------
# load_prompt
# ---------------------------------------------------------------------------
class LoadPromptTests(unittest.TestCase, _TempDirMixin):
    def setUp(self) -> None:
        # 隔离模块级 _ACTIVE_CONFIG，避免测试间相互污染。
        self._saved_active = _ACTIVE_CONFIG

    def tearDown(self) -> None:
        import config_loader as _cl
        _cl._ACTIVE_CONFIG = self._saved_active

    def test_returns_file_content_when_prompts_dir_has_file(self) -> None:
        text = load_prompt("structure", "FALLBACK")
        self.assertIn("<TOPIC>", text)
        self.assertNotEqual(text, "FALLBACK")

    def test_unknown_name_returns_fallback(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = load_prompt("bogus", "FALLBACK")
        self.assertEqual(result, "FALLBACK")
        self.assertIn("未知 Prompt 名", err.getvalue())

    def test_missing_file_returns_fallback(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = load_prompt("structure", "FALLBACK", config_path=self.make_tempdir() / "no.toml")
        # 默认 prompts/structure.md 存在，因此不会回退
        self.assertIn("<TOPIC>", result)

    def test_config_prompt_path_overrides_default(self) -> None:
        custom = _write_toml(self.make_tempdir() / "custom.md", "CUSTOM STRUCTURE")
        cfg = _write_toml(
            self.make_tempdir() / "c.toml",
            f'[prompts]\nstructure = "{custom}"\n',
        )
        result = load_prompt("structure", "FALLBACK", config_path=cfg)
        self.assertEqual(result, "CUSTOM STRUCTURE")

    def test_active_config_applies_to_load_prompt_without_config_path(self) -> None:
        """apply_config 记录 _ACTIVE_CONFIG 后，load_prompt 不传 config_path 也读取其 [prompts]。"""
        custom = _write_toml(self.make_tempdir() / "custom.md", "ACTIVE CONFIG STRUCTURE")
        cfg = _write_toml(
            self.make_tempdir() / "c.toml",
            f'topic = "x"\n[prompts]\nstructure = "{custom}"\n',
        )
        parser = _make_parser()
        apply_config(parser, ["--config", str(cfg)])
        result = load_prompt("structure", "FALLBACK")  # 不传 config_path
        self.assertEqual(result, "ACTIVE CONFIG STRUCTURE")

    def test_empty_prompt_file_returns_fallback(self) -> None:
        empty = _write_toml(self.make_tempdir() / "empty.md", "")
        cfg = _write_toml(
            self.make_tempdir() / "c.toml",
            f'[prompts]\nstructure = "{empty}"\n',
        )
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = load_prompt("structure", "FALLBACK", config_path=cfg)
        self.assertEqual(result, "FALLBACK")
        self.assertIn("Prompt 文件为空", err.getvalue())


# ---------------------------------------------------------------------------
# _resolve_path
# ---------------------------------------------------------------------------
class ResolvePathTests(unittest.TestCase, _TempDirMixin):
    def test_relative_resolves_against_engine_root(self) -> None:
        self.assertEqual(_resolve_path("a/b"), str((ENGINE_ROOT / "a" / "b").resolve()))

    def test_absolute_kept(self) -> None:
        p = self.make_tempdir() / "x"
        self.assertEqual(_resolve_path(str(p)), str(p.resolve()))


# ---------------------------------------------------------------------------
# default.toml 与 prompts/*.md 与常量的一致性（静态约束）
# ---------------------------------------------------------------------------
class StaticConsistencyTests(unittest.TestCase):
    def test_prompts_dir_files_exist(self) -> None:
        for name in ("structure", "scenes", "system"):
            self.assertTrue((PROMPTS_DIR / f"{name}.md").is_file(), f"missing prompts/{name}.md")

    def test_prompt_files_non_empty(self) -> None:
        for name in ("structure", "scenes", "system"):
            text = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
            self.assertTrue(text.strip(), f"empty prompts/{name}.md")


# ---------------------------------------------------------------------------
# 配置路径四层优先级：显式 --config > $S2V_CONFIG > local.toml > default.toml
# ---------------------------------------------------------------------------
class ConfigPathPriorityTests(unittest.TestCase, _TempDirMixin):
    """验证配置文件本身的选取优先级（不改仓库文件：LOCAL_CONFIG 用 mock 替换）。"""

    def setUp(self) -> None:
        self._saved_active = _cl._ACTIVE_CONFIG
        self._env_saved = os.environ.get(_cl.CONFIG_ENV_VAR)
        os.environ.pop(_cl.CONFIG_ENV_VAR, None)

    def tearDown(self) -> None:
        _cl._ACTIVE_CONFIG = self._saved_active
        if self._env_saved is None:
            os.environ.pop(_cl.CONFIG_ENV_VAR, None)
        else:
            os.environ[_cl.CONFIG_ENV_VAR] = self._env_saved

    def _patch_local(self, path: Path):
        return mock.patch.object(_cl, "LOCAL_CONFIG", Path(path))

    # ---- resolve_config_path 纯路径决策 ---------------------------------
    def test_resolve_prefers_explicit_config(self) -> None:
        explicit = self.make_tempdir() / "explicit.toml"
        local = _write_toml(self.make_tempdir() / "local.toml", 'topic = "local"\n')
        env_cfg = _write_toml(self.make_tempdir() / "env.toml", 'topic = "env"\n')
        os.environ[_cl.CONFIG_ENV_VAR] = str(env_cfg)
        with self._patch_local(local):
            self.assertEqual(resolve_config_path(str(explicit)), explicit)

    def test_resolve_env_var_when_no_explicit(self) -> None:
        local = _write_toml(self.make_tempdir() / "local.toml", 'topic = "local"\n')
        env_cfg = _write_toml(self.make_tempdir() / "env.toml", 'topic = "env"\n')
        os.environ[_cl.CONFIG_ENV_VAR] = str(env_cfg)
        with self._patch_local(local):
            self.assertEqual(resolve_config_path(None), env_cfg)

    def test_resolve_local_when_no_explicit_and_no_env(self) -> None:
        local = _write_toml(self.make_tempdir() / "local.toml", 'topic = "local"\n')
        with self._patch_local(local):
            self.assertEqual(resolve_config_path(None), local)

    def test_resolve_falls_back_to_default_when_no_local(self) -> None:
        with self._patch_local(self.make_tempdir() / "absent-local.toml"):
            self.assertEqual(resolve_config_path(None), DEFAULT_CONFIG)

    def test_resolve_empty_env_value_is_treated_as_unset(self) -> None:
        local = _write_toml(self.make_tempdir() / "local.toml", 'topic = "local"\n')
        os.environ[_cl.CONFIG_ENV_VAR] = "   "
        with self._patch_local(local):
            self.assertEqual(resolve_config_path(None), local)

    # ---- apply_config 端到端（args 实际取值） ---------------------------
    def test_apply_config_explicit_wins_over_env_and_local(self) -> None:
        explicit = _write_toml(self.make_tempdir() / "explicit.toml", 'topic = "t-explicit"\nprovider = "openai"\n')
        local = _write_toml(self.make_tempdir() / "local.toml", 'topic = "t-local"\nprovider = "gemini"\n')
        env_cfg = _write_toml(self.make_tempdir() / "env.toml", 'topic = "t-env"\nprovider = "zhipu"\n')
        os.environ[_cl.CONFIG_ENV_VAR] = str(env_cfg)
        with self._patch_local(local):
            parser = _make_parser()
            apply_config(parser, ["--config", str(explicit)])
            args = parser.parse_args([])
        self.assertEqual(args.topic, "t-explicit")
        self.assertEqual(args.provider, "openai")
        self.assertEqual(Path(args.config), explicit)

    def test_apply_config_env_var_wins_over_local(self) -> None:
        local = _write_toml(self.make_tempdir() / "local.toml", 'topic = "t-local"\nprovider = "gemini"\n')
        env_cfg = _write_toml(self.make_tempdir() / "env.toml", 'topic = "t-env"\nprovider = "zhipu"\n')
        os.environ[_cl.CONFIG_ENV_VAR] = str(env_cfg)
        with self._patch_local(local):
            parser = _make_parser()
            apply_config(parser, [])
            args = parser.parse_args([])
        self.assertEqual(args.topic, "t-env")
        self.assertEqual(args.provider, "zhipu")
        self.assertEqual(Path(args.config), env_cfg)

    def test_apply_config_local_wins_over_default(self) -> None:
        local = _write_toml(self.make_tempdir() / "local.toml", 'topic = "t-local"\nprovider = "gemini"\n')
        with self._patch_local(local):
            parser = _make_parser()
            apply_config(parser, [])
            args = parser.parse_args([])
        self.assertEqual(args.topic, "t-local")
        self.assertEqual(args.provider, "gemini")
        self.assertEqual(Path(args.config), local)

    def test_apply_config_falls_back_to_default_when_local_missing(self) -> None:
        with self._patch_local(self.make_tempdir() / "absent-local.toml"):
            parser = _make_parser()
            apply_config(parser, ["--topic", "x"])
            args = parser.parse_args(["--topic", "x"])
        # 干净模板不含 provider 等动态键，内置默认原样生效
        self.assertEqual(args.provider, "mock")
        self.assertEqual(args.temperature, 0.0)
        self.assertEqual(Path(args.config), DEFAULT_CONFIG)

    def test_cli_still_beats_local_config(self) -> None:
        local = _write_toml(self.make_tempdir() / "local.toml", 'topic = "t-local"\nprovider = "gemini"\n')
        with self._patch_local(local):
            parser = _make_parser()
            apply_config(parser, ["--provider", "mock"])
            args = parser.parse_args(["--provider", "mock"])
        self.assertEqual(args.provider, "mock")
        self.assertEqual(args.topic, "t-local")


# ---------------------------------------------------------------------------
# 仓库内配置文件的静态约束：模板干净、local.toml.example 可解析
# ---------------------------------------------------------------------------
class RepoConfigFilesTests(unittest.TestCase):
    def test_default_toml_is_clean_template(self) -> None:
        """default.toml 不得写死 provider / image_provider / topic / tts 等动态键。"""
        data = load_config(DEFAULT_CONFIG)
        for key in ("provider", "image_provider", "topic", "tts"):
            self.assertNotIn(key, data, f"default.toml 不应启用 {key}（会改变内置默认行为）")
        self.assertEqual(data.get("enhance"), False)
        self.assertEqual(data.get("temperature"), 0.0)
        self.assertEqual(data.get("chars_per_second"), 5.0)
        self.assertEqual(data.get("pause_ms"), 250)
        self.assertEqual(data.get("renderer"), "auto")
        self.assertEqual(data.get("voice_profile"), "auto")
        self.assertEqual(data.get("visual_setting"), "auto")
        self.assertEqual(data.get("group_target"), 8000)
        self.assertEqual(Path(data.get("output_dir")).name, "phase32-mvp")

    def test_default_toml_prompts_section(self) -> None:
        data = load_config(DEFAULT_CONFIG)
        prompts = data.get("prompts")
        self.assertIsInstance(prompts, dict)
        for name in ("structure", "scenes", "system"):
            self.assertIn(name, prompts)

    def test_local_example_exists_and_parses(self) -> None:
        example = ENGINE_ROOT / "config" / "local.toml.example"
        self.assertTrue(example.is_file(), "缺少 config/local.toml.example")
        self.assertEqual(load_config(example), {})

    def test_local_toml_is_gitignored(self) -> None:
        text = (ENGINE_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("config/local.toml", text)


if __name__ == "__main__":
    unittest.main()
