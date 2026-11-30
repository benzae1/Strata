"""Tests for Strata's provider-neutral LLM client layer."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable
from types import ModuleType, SimpleNamespace

import pytest

from strata.llm.client import LLMClient, LLMRequest, LLMResponse, LLMTokenUsage
from strata.llm.fake import FakeLLMClient, request_hash
from strata.llm.providers import (
    PROVIDER_REGISTRY,
    AnthropicClient,
    LocalOpenAIClient,
    OpenAIClient,
    get_provider_class,
)


def test_fake_llm_client_satisfies_protocol_and_is_deterministic() -> None:
    request = _sample_request()
    response = _sample_response()
    client = FakeLLMClient()
    client.add_response(request, response)

    first = _invoke_client(client, request)
    second = _invoke_client(client, request)

    assert isinstance(client, LLMClient)
    assert first == response
    assert second == response
    assert request_hash(request) == request_hash(request)


def test_llm_request_validation_is_strict() -> None:
    with pytest.raises(ValueError, match="system_prompt must not be empty"):
        LLMRequest(
            system_prompt=" ",
            user_content="user",
            model_id="gpt-test",
            max_tokens=128,
            prompt_version="v1",
        )

    with pytest.raises(ValueError, match="max_tokens must be greater than zero"):
        LLMRequest(
            system_prompt="system",
            user_content="user",
            model_id="gpt-test",
            max_tokens=0,
            prompt_version="v1",
        )


def test_llm_response_validation_is_strict() -> None:
    with pytest.raises(ValueError, match="text must not be empty"):
        LLMResponse(
            text=" ",
            model_id="gpt-test",
            token_usage=LLMTokenUsage(input_tokens=1, output_tokens=1, total_tokens=2),
        )

    with pytest.raises(ValueError, match="total_tokens must be at least"):
        LLMTokenUsage(input_tokens=2, output_tokens=3, total_tokens=4)


def test_importing_neutral_llm_modules_does_not_load_provider_sdks() -> None:
    for module_name in list(sys.modules):
        if module_name.startswith("strata.llm") or module_name in {"openai", "anthropic"}:
            sys.modules.pop(module_name, None)

    importlib.import_module("strata.llm.client")
    importlib.import_module("strata.llm.fake")
    importlib.import_module("strata.llm.providers")

    assert "openai" not in sys.modules
    assert "anthropic" not in sys.modules


def test_provider_registry_resolves_known_providers_and_rejects_unknown() -> None:
    assert PROVIDER_REGISTRY["anthropic"] is AnthropicClient
    assert PROVIDER_REGISTRY["openai"] is OpenAIClient
    assert PROVIDER_REGISTRY["local"] is LocalOpenAIClient
    assert get_provider_class("openai") is OpenAIClient

    with pytest.raises(ValueError, match="Unknown LLM provider 'unknown'"):
        get_provider_class("unknown")


@pytest.mark.parametrize(
    ("client", "module_name", "extra_name"),
    [
        (AnthropicClient(api_key_env="ANTHROPIC_API_KEY"), "anthropic", "llm-anthropic"),
        (OpenAIClient(api_key_env="OPENAI_API_KEY"), "openai", "llm-openai"),
        (
            LocalOpenAIClient(base_url="http://localhost:11434/v1"),
            "openai",
            "llm-openai",
        ),
    ],
)
def test_missing_provider_extra_errors_are_actionable(
    monkeypatch: pytest.MonkeyPatch,
    client: LLMClient,
    module_name: str,
    extra_name: str,
) -> None:
    original_import_module = importlib.import_module

    def _raise_for_provider(name: str, package: str | None = None) -> ModuleType:
        if name == module_name:
            raise ImportError(f"missing {module_name}")
        return original_import_module(name, package)

    monkeypatch.setattr(importlib, "import_module", _raise_for_provider)

    with pytest.raises(RuntimeError, match=extra_name):
        client.complete(_sample_request())


def test_openai_adapter_maps_sdk_response_without_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    fake_module = ModuleType("openai")
    fake_module.OpenAI = _build_fake_openai_factory("plain text response")
    monkeypatch.setitem(sys.modules, "openai", fake_module)

    response = OpenAIClient().complete(_sample_request())

    assert response.text == "plain text response"
    assert response.model_id == "sdk-model"
    assert response.token_usage.total_tokens == 15
    assert response.structured_payload is None


def test_local_adapter_maps_chat_completions_response_without_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_module = ModuleType("openai")
    fake_module.OpenAI = _build_fake_chat_factory("local model reply")
    monkeypatch.setitem(sys.modules, "openai", fake_module)

    response = LocalOpenAIClient(base_url="http://localhost:11434/v1").complete(
        _sample_request()
    )

    assert response.text == "local model reply"
    assert response.model_id == "chat-model"
    assert response.token_usage.input_tokens == 8
    assert response.token_usage.output_tokens == 4
    assert response.token_usage.total_tokens == 12
    assert response.structured_payload is None


def test_local_adapter_maps_structured_chat_response_without_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_payload: dict[str, object] = {}
    fake_module = ModuleType("openai")
    fake_module.OpenAI = _build_fake_chat_factory(
        '{"summary": "local structured"}',
        on_create=lambda payload: captured_payload.update(payload),
    )
    monkeypatch.setitem(sys.modules, "openai", fake_module)

    request = LLMRequest(
        system_prompt="You are strict JSON.",
        user_content="Return a summary.",
        model_id="gemma3:27b",
        max_tokens=128,
        prompt_version="v1",
        json_schema={
            "type": "object",
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
        },
    )
    response = LocalOpenAIClient(base_url="http://localhost:11434/v1").complete(request)

    assert response.structured_payload == {"summary": "local structured"}
    assert response.text == '{"summary": "local structured"}'
    assert captured_payload["response_format"] == {"type": "json_object"}
    assert captured_payload["messages"] == [
        {"role": "system", "content": "You are strict JSON."},
        {"role": "user", "content": "Return a summary."},
    ]


def test_anthropic_adapter_maps_structured_sdk_response_without_network(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    fake_module = ModuleType("anthropic")
    fake_module.Anthropic = _build_fake_anthropic_factory()
    monkeypatch.setitem(sys.modules, "anthropic", fake_module)
    request = LLMRequest(
        system_prompt="You are strict JSON.",
        user_content="Return a summary.",
        model_id="claude-sonnet-4-6",
        max_tokens=128,
        prompt_version="v1",
        json_schema={
            "type": "object",
            "properties": {"summary": {"type": "string"}},
            "required": ["summary"],
        },
    )

    response = AnthropicClient().complete(request)

    assert response.structured_payload == {"summary": "structured"}
    assert response.text == '{"summary": "structured"}'
    assert response.token_usage.total_tokens == 10


def _invoke_client(client: LLMClient, request: LLMRequest) -> LLMResponse:
    return client.complete(request)


def _sample_request() -> LLMRequest:
    return LLMRequest(
        system_prompt="You are helpful.",
        user_content="Summarize this.",
        model_id="test-model",
        max_tokens=128,
        prompt_version="2026-07-test-v1",
    )


def _sample_response() -> LLMResponse:
    return LLMResponse(
        text="Summary",
        model_id="test-model",
        token_usage=LLMTokenUsage(input_tokens=10, output_tokens=4, total_tokens=14),
    )


def _build_fake_openai_factory(output_text: str) -> type[object]:
    class _FakeOpenAI:
        def __init__(self, *, api_key: str, base_url: str | None = None) -> None:
            self.api_key = api_key
            self.base_url = base_url
            self.responses = SimpleNamespace(create=self._create)

        def _create(self, **_: object) -> object:
            return SimpleNamespace(
                output_text=output_text,
                model="sdk-model",
                usage=SimpleNamespace(input_tokens=10, output_tokens=5, total_tokens=15),
            )

    return _FakeOpenAI


def _build_fake_chat_factory(
    content: str,
    *,
    on_create: Callable[[dict[str, object]], None] | None = None,
) -> type[object]:
    """Fake OpenAI client returning a Chat Completions-shaped response."""

    class _FakeOpenAI:
        def __init__(self, *, api_key: str, base_url: str | None = None) -> None:
            self.api_key = api_key
            self.base_url = base_url
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(create=self._create)
            )

        def _create(self, **payload: object) -> object:
            if on_create is not None:
                on_create(payload)
            return SimpleNamespace(
                model="chat-model",
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content=content),
                    )
                ],
                usage=SimpleNamespace(
                    prompt_tokens=8, completion_tokens=4, total_tokens=12
                ),
            )

    return _FakeOpenAI


def _build_fake_anthropic_factory() -> type[object]:
    class _FakeAnthropic:
        def __init__(self, *, api_key: str) -> None:
            self.api_key = api_key
            self.messages = SimpleNamespace(create=self._create)

        def _create(self, **_: object) -> object:
            return SimpleNamespace(
                model="claude-sonnet-4-6",
                content=[
                    SimpleNamespace(
                        type="tool_use",
                        input={"summary": "structured"},
                    )
                ],
                usage=SimpleNamespace(input_tokens=6, output_tokens=4),
            )

    return _FakeAnthropic
