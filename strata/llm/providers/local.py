"""OpenAI-compatible local LLM adapter (Chat Completions API)."""

from __future__ import annotations

import importlib
import json
import os
from collections.abc import Mapping
from typing import Any

from strata.core._validation import require_non_empty_text
from strata.llm.client import JSONValue, LLMClient, LLMRequest, LLMResponse, LLMTokenUsage


def _missing_dependency_error() -> RuntimeError:
    return RuntimeError(
        "Local OpenAI-compatible support requires the optional 'llm-openai' extra. "
        "Install it with `pip install strata[llm-openai]`."
    )


class LocalOpenAIClient(LLMClient):
    """Adapter for OpenAI-compatible local model servers (Ollama, LM Studio, vLLM, etc.).

    Uses the Chat Completions API (POST /v1/chat/completions), which all
    OpenAI-compatible servers implement.  Structured output is requested via
    ``response_format: {"type": "json_object"}`` rather than strict json_schema,
    since most local servers do not support the strict schema variant.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key_env: str = "LOCAL_OPENAI_API_KEY",
        default_model: str | None = None,
    ) -> None:
        self._base_url = require_non_empty_text(base_url, field_name="base_url")
        self._api_key_env = require_non_empty_text(api_key_env, field_name="api_key_env")
        self._default_model = default_model.strip() if default_model is not None else None

    def complete(self, request: LLMRequest) -> LLMResponse:
        client = self._build_sdk_client()
        payload: dict[str, Any] = {
            "model": request.model_id or self._default_model,
            "messages": [
                {"role": "system", "content": request.system_prompt},
                {"role": "user", "content": request.user_content},
            ],
            "max_tokens": request.max_tokens,
        }
        if request.json_schema is not None:
            payload["response_format"] = {"type": "json_object"}

        response = client.chat.completions.create(**payload)
        text = _extract_chat_text(response)
        usage = getattr(response, "usage", None)
        return LLMResponse(
            text=text,
            structured_payload=_extract_structured_payload(text, request.json_schema),
            model_id=_response_model_id(response, fallback=request.model_id),
            token_usage=LLMTokenUsage(
                input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
                output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
                total_tokens=int(getattr(usage, "total_tokens", 0) or 0),
            ),
        )

    def _build_sdk_client(self) -> Any:
        try:
            openai_module = importlib.import_module("openai")
        except ImportError as exc:
            raise _missing_dependency_error() from exc

        api_key = os.environ.get(self._api_key_env, "local-placeholder-key")
        return openai_module.OpenAI(api_key=api_key, base_url=self._base_url)


def _extract_chat_text(response: Any) -> str:
    """Extract the assistant message text from a Chat Completions response."""
    choices = getattr(response, "choices", [])
    if choices:
        message = getattr(choices[0], "message", None)
        if message is not None:
            content = getattr(message, "content", None)
            if isinstance(content, str) and content.strip():
                return content
    raise RuntimeError(
        "Local model response did not contain text output. "
        "Check that the model is running and the base_url is correct."
    )


def _extract_structured_payload(
    text: str,
    json_schema: Mapping[str, JSONValue] | None,
) -> JSONValue | None:
    if json_schema is None:
        return None
    try:
        payload: JSONValue = json.loads(text)
        return payload
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            "Local model structured response was not valid JSON. "
            "The model may not support json_object response format."
        ) from exc


def _response_model_id(response: Any, *, fallback: str) -> str:
    model_value = getattr(response, "model", None)
    if isinstance(model_value, str) and model_value.strip():
        return model_value
    return fallback
