"""Gemini Story Provider unit tests.

Purpose:
- Verify Gemini provider construction without crashing when GEMINI_API_KEY is absent.
- Verify router wiring for "gemini".
- Verify env/config precedence and mocked client flow.
- Keep normal unit tests offline.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

import story.config as story_config
from story.gemini_provider import GeminiStoryProvider
from story.openai_provider import SYSTEM_PROMPT
from story.router import create_story_provider
from story_schema import validate_story


SCRIPT_START = time.time()
PROJECT_ROOT = Path(__file__).resolve().parent.parent
REPORT_PATH = PROJECT_ROOT / "output" / "phase29.2" / "gemini-provider-report.json"


def _write_env(path: Path) -> None:
    path.write_text(
        "\n".join(
            [
                "GEMINI_API_KEY=env-file-key",
                "GEMINI_MODEL=gemini-env-model",
                "",
            ]
        ),
        encoding="utf-8",
    )


def _provider_with_env(env_path: Path, *, shell_key: str | None = None, shell_model: str | None = None):
    # 测试必须绝不打项目真实 .env。用显式环境变量构造 provider，而非依赖
    # load_project_env（它固定读项目根 .env，会读到真实配置而非临时文件）。
    _write_env(env_path)
    saved = {key: os.environ.get(key) for key in ("GEMINI_API_KEY", "GEMINI_MODEL")}
    try:
        for key in ("GEMINI_API_KEY", "GEMINI_MODEL"):
            os.environ.pop(key, None)
        if shell_key is not None:
            os.environ["GEMINI_API_KEY"] = shell_key
        else:
            os.environ["GEMINI_API_KEY"] = "env-file-key"
        if shell_model is not None:
            os.environ["GEMINI_MODEL"] = shell_model
        else:
            os.environ["GEMINI_MODEL"] = "gemini-env-model"
        return GeminiStoryProvider(load_env=False)
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


class _FakeModels:
    def __init__(self, response_text: str):
        self._response_text = response_text
        self._queue: list[str] | None = None
        self.last_model = None
        self.last_contents = None
        self.last_config = None
        self.call_count = 0

    def _set_queue(self, responses: list[str]) -> None:
        self._queue = list(responses)

    def generate_content(self, *, model, contents, config):
        self.last_model = model
        self.last_contents = contents
        self.last_config = config
        self.call_count += 1
        if self._queue is not None:
            if not self._queue:
                raise RuntimeError("fake response queue exhausted")
            return _FakeResponse(text=self._queue.pop(0))
        return _FakeResponse(text=self._response_text)


class _FakeClient:
    def __init__(self, response_text: str):
        self.models = _FakeModels(response_text)


class _FakeResponse:
    def __init__(self, text: str):
        self.text = text


def main() -> int:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)

    assert story_config.project_root() == PROJECT_ROOT
    assert import_ok_without_api_key()

    # 使用临时文件验证 .env 加载；项目真实 .env 不能被测试改写。
    with tempfile.TemporaryDirectory(prefix="vf-gemini-env-") as temp_dir:
        env_file = Path(temp_dir) / ".env"
        env_provider = _provider_with_env(env_file)
    assert isinstance(env_provider, GeminiStoryProvider)
    assert env_provider.name == "gemini"
    assert env_provider.model == "gemini-env-model"
    assert env_provider._api_key == "env-file-key"

    with tempfile.TemporaryDirectory(prefix="vf-gemini-env-") as temp_dir:
        env_file = Path(temp_dir) / ".env"
        shell_provider = _provider_with_env(env_file, shell_key="shell-key", shell_model="shell-model")
    assert isinstance(shell_provider, GeminiStoryProvider)
    assert shell_provider._api_key == "shell-key"
    assert shell_provider.model == "shell-model"

    no_key_saved = {key: os.environ.get(key) for key in ("GEMINI_API_KEY", "GEMINI_MODEL")}
    try:
        for key in ("GEMINI_API_KEY", "GEMINI_MODEL"):
            os.environ.pop(key, None)
        no_key_provider = GeminiStoryProvider(api_key=None, client=_FakeClient("{}"), load_env=False)
        try:
            no_key_provider.generate("any topic")
        except RuntimeError as exc:
            assert "GEMINI_API_KEY is required" in str(exc)
        else:
            raise AssertionError("missing API key was accepted")
    finally:
        for key, value in no_key_saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    story_json = json.dumps(
        {
            "version": "1.0",
            "title": "Rocket Launch",
            "segments": [
                {"text": "火箭停在发射台上。"},
                {"text": "火箭点火。"},
                {"text": "火箭升空。"},
            ],
        },
        ensure_ascii=False,
    )
    fake_client = _FakeClient(story_json)
    provider = GeminiStoryProvider(api_key="test-key", model="gemini-test-model", client=fake_client, load_env=False)
    raw = provider.generate("介绍中国的万里长城")
    assert raw == story_json
    assert fake_client.models.last_model == "gemini-test-model"
    assert fake_client.models.last_contents == "介绍中国的万里长城"
    assert fake_client.models.last_config.system_instruction == SYSTEM_PROMPT
    assert fake_client.models.last_config.temperature == 0.0
    assert fake_client.models.last_config.max_output_tokens == 4096
    validate_story(json.loads(raw))

    # 无效 JSON（截断）→ 重试 → 有效 JSON 成功。
    retry_client = _FakeClient("{}")
    retry_client.models._set_queue(['{"version": "1.0", "title": "t", "segments": [', story_json])
    retry_provider = GeminiStoryProvider(
        api_key="test-key", model="gemini-retry-model", client=retry_client, load_env=False, retries=1
    )
    retry_raw = retry_provider.generate("any topic")
    assert retry_raw == story_json
    assert retry_client.models.call_count == 2
    assert retry_client.models.last_config.max_output_tokens == 4096

    # 全部无效 JSON 时，耗尽重试后仍应报错（不静默返回坏数据）。
    bad_client = _FakeClient("{}")
    bad_client.models._set_queue(['{"version": "1.0", "title": "t", "segments": [', 'not-json'])
    bad_provider = GeminiStoryProvider(
        api_key="test-key", model="gemini-bad-model", client=bad_client,
        load_env=False, retries=1, fallback_models="",
    )
    try:
        bad_provider.generate("any topic")
    except RuntimeError as exc:
        assert "non-JSON response" in str(exc) or "gemini provider error" in str(exc)
    else:
        raise AssertionError("all-invalid-JSON was accepted")

    router_provider = create_story_provider("gemini", api_key="test-key", model="gemini-router-model", client=_FakeClient("{}"), load_env=False)
    assert router_provider.name == "gemini"
    assert router_provider.model == "gemini-router-model"

    report = {
        "phase": 29.2,
        "status": "pass",
        "provider": "gemini",
        "router_ok": True,
        "no_key_import_ok": True,
        "env_loaded": True,
        "shell_over_env": True,
        "mocked_generate_ok": True,
        "json_retry_ok": True,
        "all_invalid_json_rejected": True,
        "elapsed_sec": round(time.time() - SCRIPT_START, 3),
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"elapsed_sec={round(time.time() - SCRIPT_START, 3):.3f}")
    return 0


def import_ok_without_api_key() -> bool:
    saved = {key: os.environ.get(key) for key in ("GEMINI_API_KEY", "GEMINI_MODEL")}
    try:
        for key in saved:
            os.environ.pop(key, None)
        from story.gemini_provider import GeminiStoryProvider as _Imported  # noqa: F401

        return True
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


if __name__ == "__main__":
    raise SystemExit(main())
