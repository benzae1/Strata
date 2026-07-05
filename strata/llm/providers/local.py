"""OpenAI-compatible local LLM adapter."""

from __future__ import annotations

import importlib
import os
from typing import Any

from strata.core._validation import require_non_empty_text
from strata.llm.client import LLMClient, LLMRequest, LLMResponse, LLMTokenUsage
from strata.llm.providers.openai import _extract_openai_text, _extract_structured_payload


def _missing_dependency_error() -> RuntimeError:
    return RuntimeError(
        "Local OpenAI-compatible support requires the optional 'llm-openai' extra. "
        "Install it with `pip install strata[llm-openai]`."
    )


class LocalOpenAIClient(LLMClient):
    """Adapter for OpenAI-compatible local model servers."""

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
        response = client.responses.create(
            model=request.model_id or self._default_model,
            instructions=request.system_prompt,
            input=request.user_content,
            max_output_tokens=request.max_tokens,
            text=(
                {"format": {"type": "text"}}
                if request.json_schema is None
                else {
                    "format": {
                        "type": "json_schema",
                        "name": "strata_response",
                        "schema": dict(request.json_schema),
                        "strict": True,
                    }
                }
            ),
        )
        text = _extract_openai_text(response)
        usage = getattr(response, "usage", None)
        return LLMResponse(
            text=text,
            structured_payload=_extract_structured_payload(text, request.json_schema),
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

        api_key = os.environ.get(self._api_key_env, "local-placeholder-key")
        return openai_module.OpenAI(api_key=api_key, base_url=self._base_url)


def _response_model_id(response: Any, *, fallback: str) -> str:
    model_value = getattr(response, "model", None)
    if isinstance(model_value, str) and model_value.strip():
        return model_value
    return fallback
