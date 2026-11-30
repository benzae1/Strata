"""OpenAI-backed LLM adapter."""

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
        "OpenAI support requires the optional 'llm-openai' extra. "
        "Install it with `pip install strata[llm-openai]`."
    )


class OpenAIClient(LLMClient):
    """Thin adapter around the OpenAI Responses API."""

    def __init__(
        self,
        *,
        api_key_env: str = "OPENAI_API_KEY",
        default_model: str | None = None,
    ) -> None:
        self._api_key_env = require_non_empty_text(api_key_env, field_name="api_key_env")
        self._default_model = default_model.strip() if default_model is not None else None

    def complete(self, request: LLMRequest) -> LLMResponse:
        client = self._build_sdk_client()
        response = client.responses.create(**self._build_payload(request))
        text = _extract_openai_text(response)
        structured_payload = _extract_structured_payload(text, request.json_schema)
        usage = getattr(response, "usage", None)
        return LLMResponse(
            text=text,
            structured_payload=structured_payload,
            model_id=_response_model_id(response, fallback=request.model_id),
            token_usage=LLMTokenUsage(
                input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
                output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
                total_tokens=int(getattr(usage, "total_tokens", 0) or 0),
            ),
        )

    def _build_sdk_client(self) -> Any:
        try:
            openai_module = importlib.import_module("openai")
        except ImportError as exc:
            raise _missing_dependency_error() from exc

        api_key = os.environ.get(self._api_key_env)
        if api_key is None or not api_key.strip():
            raise RuntimeError(
                f"OpenAI API key not found. Set the {self._api_key_env} environment variable."
            )
        return openai_module.OpenAI(api_key=api_key)

    def _build_payload(self, request: LLMRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": request.model_id or self._default_model,
            "instructions": request.system_prompt,
            "input": request.user_content,
            "max_output_tokens": request.max_tokens,
        }
        if request.json_schema is None:
            payload["text"] = {"format": {"type": "text"}}
        else:
            payload["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "strata_response",
                    "schema": dict(request.json_schema),
                    "strict": True,
                }
            }
        return payload


def _extract_openai_text(response: Any) -> str:
    output_text = getattr(response, "output_text", None)
    if isinstance(output_text, str) and output_text.strip():
        return output_text
    output = getattr(response, "output", [])
    text_segments: list[str] = []
    for item in output:
        for content_item in getattr(item, "content", []):
            if getattr(content_item, "type", None) == "output_text":
                text_value = getattr(content_item, "text", "")
                if isinstance(text_value, str) and text_value.strip():
                    text_segments.append(text_value)
    if text_segments:
        return "\n".join(text_segments)
    raise RuntimeError("OpenAI response did not contain text output.")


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
        raise RuntimeError("OpenAI structured response was not valid JSON.") from exc


def _response_model_id(response: Any, *, fallback: str) -> str:
    model_value = getattr(response, "model", None)
    if isinstance(model_value, str) and model_value.strip():
        return model_value
    return fallback
