"""Offline unit tests for the Ollama Story Provider.

Scope:
- Routing, defaults, env overrides and explicit-argument precedence.
- Gateway resolution: proves the WSL gateway is discovered at runtime from
  ``ip route`` instead of being hardcoded.
- Payload contract: ``think`` always sent explicitly and ``max_output_tokens``
  mapped onto ``options.num_predict`` so ScriptLLM reports the kwarg mode.
- Failure surfaces: thinking-only replies and transport errors.

No test performs a network call; transport and subprocess calls are patched.
"""

import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from story.ollama_provider import (  # noqa: E402
    DEFAULT_OLLAMA_MODEL,
    OllamaChatProvider,
    normalize_base_url,
    resolve_base_url,
)
from story.openai_provider import SYSTEM_PROMPT  # noqa: E402
from story.router import create_story_provider  # noqa: E402
from story.script_studio.llm import (  # noqa: E402
    CAPABILITY_KWARG,
    ChatRequest,
    ScriptLLM,
    probe_capabilities,
)

OLLAMA_ENV_KEYS = (
    "OLLAMA_BASE_URL",
    "OLLAMA_HOST_URL",
    "OLLAMA_HOST",
    "OLLAMA_PORT",
    "OLLAMA_MODEL",
    "OLLAMA_TIMEOUT",
    "OLLAMA_RETRIES",
    "OLLAMA_THINK",
    "OLLAMA_NUM_CTX",
)

CHAT_OK = json.dumps({"message": {"role": "assistant", "content": '{"version": "1.0"}'}})


class _EnvGuard:
    """Clear OLLAMA_* variables, optionally set some, then restore everything."""

    def __init__(self, **values):
        self._values = values
        self._saved = {}

    def __enter__(self):
        for key in OLLAMA_ENV_KEYS:
            self._saved[key] = os.environ.pop(key, None)
        for key, value in self._values.items():
            os.environ[key] = value
        return self

    def __exit__(self, *exc_info):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        return False


class _FakeResponse:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def _ok_send(payload, path="/api/chat"):
    return CHAT_OK


class OllamaRoutingTest(unittest.TestCase):
    def test_router_builds_ollama_provider(self):
        with _EnvGuard():
            provider = create_story_provider(
                "ollama", base_url="http://192.0.2.10:11434", load_env=False
            )
        self.assertIsInstance(provider, OllamaChatProvider)
        self.assertEqual(provider.name, "ollama")
        self.assertEqual(provider.model, DEFAULT_OLLAMA_MODEL)
        self.assertEqual(provider.request_url, "http://192.0.2.10:11434/api/chat")

    def test_unknown_provider_still_rejected(self):
        with self.assertRaises(ValueError):
            create_story_provider("ollama2", load_env=False)


class OllamaHostResolutionTest(unittest.TestCase):
    def test_defaults_to_loopback_outside_wsl(self):
        with _EnvGuard(), mock.patch("story.ollama_provider.is_wsl", return_value=False):
            provider = OllamaChatProvider(load_env=False)
        self.assertEqual(provider.base_url, "http://127.0.0.1:11434")
        self.assertFalse(provider.think)

    def test_wsl_gateway_is_resolved_from_route_table(self):
        completed = mock.Mock(
            returncode=0,
            stdout="default via 10.9.8.7 dev eth0 proto kernel \n",
            stderr="",
        )
        with (
            _EnvGuard(),
            mock.patch("story.ollama_provider.is_wsl", return_value=True),
            mock.patch("story.ollama_provider.subprocess.run", return_value=completed) as runner,
        ):
            self.assertEqual(resolve_base_url(None, 11434), "http://10.9.8.7:11434")
            provider = OllamaChatProvider(load_env=False)
        self.assertEqual(provider.base_url, "http://10.9.8.7:11434")
        # resolve_base_url() plus the constructor each hit the route table once.
        self.assertEqual(runner.call_count, 2)

    def test_unparsable_route_table_falls_back_to_loopback(self):
        completed = mock.Mock(returncode=1, stdout="", stderr="ip: not found")
        with (
            _EnvGuard(),
            mock.patch("story.ollama_provider.is_wsl", return_value=True),
            mock.patch("story.ollama_provider.subprocess.run", return_value=completed),
        ):
            self.assertEqual(resolve_base_url(None), "http://127.0.0.1:11434")

    def test_env_base_url_wins_over_detection(self):
        with (
            _EnvGuard(OLLAMA_BASE_URL="http://203.0.113.7:12000"),
            mock.patch("story.ollama_provider.is_wsl", return_value=True),
            mock.patch("story.ollama_provider.subprocess.run") as runner,
        ):
            provider = OllamaChatProvider(load_env=False)
        self.assertEqual(provider.base_url, "http://203.0.113.7:12000")
        runner.assert_not_called()

    def test_host_url_alias_gains_default_port(self):
        with _EnvGuard(OLLAMA_HOST_URL="203.0.113.8"):
            provider = OllamaChatProvider(load_env=False)
        self.assertEqual(provider.base_url, "http://203.0.113.8:11434")

    def test_bind_address_env_is_ignored(self):
        with (
            _EnvGuard(OLLAMA_HOST="0.0.0.0:11434"),
            mock.patch("story.ollama_provider.is_wsl", return_value=False),
        ):
            provider = OllamaChatProvider(load_env=False)
        self.assertEqual(provider.base_url, "http://127.0.0.1:11434")

    def test_explicit_arguments_win_over_env(self):
        with _EnvGuard(
            OLLAMA_BASE_URL="http://198.51.100.1:11434",
            OLLAMA_MODEL="env-model",
            OLLAMA_TIMEOUT="9",
            OLLAMA_RETRIES="5",
            OLLAMA_THINK="true",
        ):
            provider = OllamaChatProvider(
                base_url="192.0.2.44",
                model="explicit-model",
                timeout=5,
                retries=2,
                think=False,
                load_env=False,
            )
        self.assertEqual(provider.base_url, "http://192.0.2.44:11434")
        self.assertEqual(provider.model, "explicit-model")
        self.assertEqual(provider.timeout, 5.0)
        self.assertEqual(provider._retries, 2)
        self.assertFalse(provider.think)

    def test_normalize_base_url_variants(self):
        self.assertEqual(normalize_base_url("host.example"), "http://host.example:11434")
        self.assertEqual(normalize_base_url("host.example:1234"), "http://host.example:1234")
        self.assertEqual(
            normalize_base_url("http://host.example:4321/"), "http://host.example:4321"
        )
        with self.assertRaises(ValueError):
            normalize_base_url("   ")

    def test_gateway_ip_is_not_hardcoded_in_source(self):
        source = (ROOT / "scripts" / "story" / "ollama_provider.py").read_text(encoding="utf-8")
        self.assertIn("ip route show default", source)
        self.assertNotIn("172.25.208.1", source)
        self.assertNotIn("172.25.", source)


class OllamaPayloadTest(unittest.TestCase):
    def setUp(self):
        self._guard = _EnvGuard()
        self._guard.__enter__()
        self.provider = OllamaChatProvider(
            base_url="http://127.0.0.1:11434", load_env=False, retries=0
        )

    def tearDown(self):
        self._guard.__exit__(None, None, None)

    def test_payload_disables_thinking_explicitly(self):
        payload = self.provider.build_payload("sys", "user", 0.3, 4096)
        self.assertEqual(payload["model"], DEFAULT_OLLAMA_MODEL)
        self.assertIs(payload["stream"], False)
        self.assertIs(payload["think"], False)
        self.assertEqual(payload["messages"][0], {"role": "system", "content": "sys"})
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "user"})
        self.assertEqual(payload["options"]["temperature"], 0.3)
        self.assertEqual(payload["options"]["num_predict"], 4096)

    def test_num_predict_absent_without_budget(self):
        payload = self.provider.build_payload("sys", "user")
        self.assertNotIn("num_predict", payload["options"])

    def test_num_ctx_only_sent_when_configured(self):
        self.assertNotIn("num_ctx", self.provider.build_payload("s", "u")["options"])
        with _EnvGuard(OLLAMA_NUM_CTX="8192"):
            configured = OllamaChatProvider(base_url="http://127.0.0.1:11434", load_env=False)
        self.assertEqual(configured.build_payload("s", "u")["options"]["num_ctx"], 8192)

    def test_think_env_can_be_turned_on_explicitly(self):
        with _EnvGuard(OLLAMA_THINK="true"):
            provider = OllamaChatProvider(base_url="http://127.0.0.1:11434", load_env=False)
        self.assertIs(provider.build_payload("s", "u")["think"], True)

    def test_generate_uses_story_system_prompt(self):
        captured = {}

        def fake_send(payload, path="/api/chat"):
            captured["payload"] = payload
            return CHAT_OK

        with mock.patch.object(self.provider, "_send", side_effect=fake_send):
            out = self.provider.generate("火箭发射")

        self.assertEqual(json.loads(out)["version"], "1.0")
        self.assertEqual(captured["payload"]["messages"][0]["content"], SYSTEM_PROMPT)
        self.assertEqual(captured["payload"]["messages"][1]["content"], "火箭发射")


class OllamaScriptLLMTest(unittest.TestCase):
    def setUp(self):
        self._guard = _EnvGuard()
        self._guard.__enter__()
        self.provider = OllamaChatProvider(
            base_url="http://127.0.0.1:11434", load_env=False, retries=0
        )

    def tearDown(self):
        self._guard.__exit__(None, None, None)

    def test_probe_reports_kwarg_capability(self):
        caps = probe_capabilities(self.provider)
        self.assertTrue(caps.has_chat)
        self.assertEqual(caps.max_output_tokens, CAPABILITY_KWARG)
        self.assertTrue(caps.honours_max_output_tokens)

    def test_script_llm_forwards_budget_as_num_predict(self):
        captured = {}

        def fake_send(payload, path="/api/chat"):
            captured["payload"] = payload
            return CHAT_OK

        llm = ScriptLLM(self.provider, provider_name="ollama")
        with mock.patch.object(self.provider, "_send", side_effect=fake_send):
            outcome = llm.chat_with_retries(
                ChatRequest(system="sys", user="topic", max_output_tokens=4096),
                max_attempts=1,
            )

        self.assertEqual(json.loads(outcome.text)["version"], "1.0")
        self.assertEqual(captured["payload"]["options"]["num_predict"], 4096)
        self.assertIs(captured["payload"]["think"], False)


class OllamaFailureTest(unittest.TestCase):
    def setUp(self):
        self._guard = _EnvGuard()
        self._guard.__enter__()
        self.provider = OllamaChatProvider(
            base_url="http://127.0.0.1:11434", load_env=False, retries=1
        )

    def tearDown(self):
        self._guard.__exit__(None, None, None)

    def test_thinking_only_reply_raises(self):
        body = json.dumps({"message": {"role": "assistant", "content": "", "thinking": "思考中"}})
        with mock.patch.object(self.provider, "_send", return_value=body):
            with self.assertRaises(RuntimeError) as ctx:
                self.provider.chat("sys", "user")
        self.assertIn("think", str(ctx.exception).lower())

    def test_transport_error_is_retried_once(self):
        calls = {"n": 0}

        def fake_urlopen(request, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise urllib.error.URLError("connection refused")
            return _FakeResponse(CHAT_OK)

        with (
            mock.patch("story.ollama_provider.urllib.request.urlopen", side_effect=fake_urlopen),
            mock.patch("story.ollama_provider.time.sleep"),
        ):
            self.assertEqual(json.loads(self.provider.chat("sys", "user"))["version"], "1.0")
        self.assertEqual(calls["n"], 2)

    def test_persistent_transport_error_names_base_url(self):
        with (
            mock.patch(
                "story.ollama_provider.urllib.request.urlopen",
                side_effect=urllib.error.URLError("connection refused"),
            ),
            mock.patch("story.ollama_provider.time.sleep"),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                self.provider.chat("sys", "user")
        self.assertIn("http://127.0.0.1:11434", str(ctx.exception))

    def test_rejected_think_field_falls_back_to_fieldless_retry(self):
        payloads = []

        def fake_send(payload, path="/api/chat"):
            payloads.append(dict(payload))
            if len(payloads) == 1:
                raise RuntimeError(
                    'ollama provider HTTP error 400: {"error":"unknown field \\"think\\""}'
                )
            return CHAT_OK

        with mock.patch.object(self.provider, "_send", side_effect=fake_send):
            out = self.provider.chat("sys", "user")

        self.assertEqual(json.loads(out)["version"], "1.0")
        self.assertEqual(len(payloads), 2)
        self.assertIn("think", payloads[0])
        self.assertNotIn("think", payloads[1])

    def test_list_models_reads_tags(self):
        body = json.dumps({"models": [{"name": "qwen3:4b"}, {"model": "llama3:8b"}]})
        with mock.patch.object(self.provider, "_send", return_value=body):
            self.assertEqual(self.provider.list_models(), ["qwen3:4b", "llama3:8b"])

    def test_invalid_numeric_env_rejected(self):
        with _EnvGuard(OLLAMA_RETRIES="many"):
            with self.assertRaises(ValueError):
                OllamaChatProvider(base_url="http://127.0.0.1:11434", load_env=False)


if __name__ == "__main__":
    unittest.main()
