"""Anthropic-backed LLM adapter."""

from __future__ import annotations

import importlib
import json
import os
from collections.abc import Mapping
from typing import Any

from strata.core._validation import require_non_empty_text
from strata.llm.client import JSONValue, LLMClient, LLMRequest, LLMResponse, LLMTokenUsage

DEFAULT_ANTHROPIC_MODELS: tuple[str, ...] = (
    "claude-opus-4-8",
    "claude-sonnet-4-6",
    "claude-haiku-4-5-20251001",
)


def _missing_dependency_error() -> RuntimeError:
    return RuntimeError(
        "Anthropic support requires the optional 'llm-anthropic' extra. "
        "Install it with `pip install strata[llm-anthropic]`."
    )


class AnthropicClient(LLMClient):
    """Thin adapter around the Anthropic SDK."""

    def __init__(
        self,
        *,
        api_key_env: str = "ANTHROPIC_API_KEY",
        default_model: str | None = None,
    ) -> None:
        self._api_key_env = require_non_empty_text(api_key_env, field_name="api_key_env")
        self._default_model = default_model.strip() if default_model is not None else None

    def complete(self, request: LLMRequest) -> LLMResponse:
        try:
            anthropic_module = importlib.import_module("anthropic")
        except ImportError as exc:
            raise _missing_dependency_error() from exc

        api_key = os.environ.get(self._api_key_env)
        if api_key is None or not api_key.strip():
            raise RuntimeError(
                f"Anthropic API key not found. Set the {self._api_key_env} environment variable."
            )

        anthropic_client = anthropic_module.Anthropic(api_key=api_key)
        response = anthropic_client.messages.create(**self._build_payload(request))
        text = _extract_text_from_message(response)
        structured_payload = _extract_structured_payload(response, request.json_schema)
        return LLMResponse(
            text=text,
            structured_payload=structured_payload,
            model_id=_response_model_id(response, fallback=request.model_id),
            token_usage=LLMTokenUsage(
                input_tokens=int(getattr(getattr(response, "usage", None), "input_tokens", 0)),
                output_tokens=int(getattr(getattr(response, "usage", None), "output_tokens", 0)),
                total_tokens=(
                    int(getattr(getattr(response, "usage", None), "input_tokens", 0))
                    + int(getattr(getattr(response, "usage", None), "output_tokens", 0))
                ),
            ),
        )

    def _build_payload(self, request: LLMRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": request.model_id or self._default_model,
            "max_tokens": request.max_tokens,
            "system": request.system_prompt,
            "messages": [{"role": "user", "content": request.user_content}],
        }
        if request.json_schema is not None:
            payload["tools"] = [
                {
                    "name": "structured_response",
                    "description": (
                        "Return the final answer using the provided JSON schema with no omissions."
                    ),
                    "input_schema": dict(request.json_schema),
                }
            ]
            payload["tool_choice"] = {"type": "tool", "name": "structured_response"}
        return payload


def _extract_text_from_message(message: Any) -> str:
    text_segments: list[str] = []
    for block in getattr(message, "content", []):
        if getattr(block, "type", None) == "text":
            text_value = getattr(block, "text", "")
            if isinstance(text_value, str) and text_value.strip():
                text_segments.append(text_value)
    if text_segments:
        return "\n".join(text_segments)

    for block in getattr(message, "content", []):
        if getattr(block, "type", None) == "tool_use":
            block_input = getattr(block, "input", None)
            if isinstance(block_input, Mapping):
                return json.dumps(dict(block_input), sort_keys=True)
    raise RuntimeError("Anthropic response did not contain text output or structured content.")


def _extract_structured_payload(
    message: Any,
    json_schema: Mapping[str, JSONValue] | None,
) -> JSONValue | None:
    if json_schema is None:
        return None
    for block in getattr(message, "content", []):
        if getattr(block, "type", None) == "tool_use":
            block_input = getattr(block, "input", None)
            if isinstance(block_input, Mapping):
                return dict(block_input)
    parsed_from_text = _try_parse_json(_extract_text_from_message(message))
    return parsed_from_text


def _try_parse_json(text: str) -> JSONValue | None:
    try:
        parsed: JSONValue = json.loads(text)
    except json.JSONDecodeError:
        return None
    return parsed


def _response_model_id(message: Any, *, fallback: str) -> str:
    model_value = getattr(message, "model", None)
    if isinstance(model_value, str) and model_value.strip():
        return model_value
    return fallback
