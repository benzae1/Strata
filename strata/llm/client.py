"""Provider-neutral LLM request and response contracts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, TypeAlias, runtime_checkable

from strata.core._validation import require_non_empty_text

JSONScalar: TypeAlias = str | int | float | bool | None
JSONValue: TypeAlias = JSONScalar | Mapping[str, "JSONValue"] | Sequence["JSONValue"]


def _validate_json_value(value: JSONValue, *, field_name: str) -> None:
    if isinstance(value, str | int | float | bool) or value is None:
        return
    if isinstance(value, Mapping):
        for key, nested in value.items():
            require_non_empty_text(str(key), field_name=f"{field_name}.keys")
            _validate_json_value(nested, field_name=f"{field_name}[{key}]")
        return
    if isinstance(value, Sequence) and not isinstance(value, str):
        for index, nested in enumerate(value):
            _validate_json_value(nested, field_name=f"{field_name}[{index}]")
        return
    raise ValueError(f"{field_name} must be JSON-serializable.")


@dataclass(frozen=True, slots=True)
class LLMRequest:
    """A provider-neutral completion request."""

    system_prompt: str
    user_content: str
    model_id: str
    max_tokens: int
    prompt_version: str
    json_schema: Mapping[str, JSONValue] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "system_prompt",
            require_non_empty_text(self.system_prompt, field_name="system_prompt"),
        )
        object.__setattr__(
            self,
            "user_content",
            require_non_empty_text(self.user_content, field_name="user_content"),
        )
        object.__setattr__(
            self,
            "model_id",
            require_non_empty_text(self.model_id, field_name="model_id"),
        )
        object.__setattr__(
            self,
            "prompt_version",
            require_non_empty_text(self.prompt_version, field_name="prompt_version"),
        )
        if self.max_tokens <= 0:
            raise ValueError("max_tokens must be greater than zero.")
        if self.json_schema is not None:
            _validate_json_value(self.json_schema, field_name="json_schema")


@dataclass(frozen=True, slots=True)
class LLMTokenUsage:
    """Provider-neutral token accounting."""

    input_tokens: int
    output_tokens: int
    total_tokens: int

    def __post_init__(self) -> None:
        if self.input_tokens < 0:
            raise ValueError("input_tokens must be zero or greater.")
        if self.output_tokens < 0:
            raise ValueError("output_tokens must be zero or greater.")
        if self.total_tokens < 0:
            raise ValueError("total_tokens must be zero or greater.")
        if self.total_tokens < self.input_tokens + self.output_tokens:
            raise ValueError("total_tokens must be at least input_tokens + output_tokens.")


@dataclass(frozen=True, slots=True)
class LLMResponse:
    """A provider-neutral completion response."""

    text: str
    model_id: str
    token_usage: LLMTokenUsage
    structured_payload: JSONValue | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "text", require_non_empty_text(self.text, field_name="text"))
        object.__setattr__(
            self,
            "model_id",
            require_non_empty_text(self.model_id, field_name="model_id"),
        )
        if self.structured_payload is not None:
            _validate_json_value(self.structured_payload, field_name="structured_payload")


@runtime_checkable
class LLMClient(Protocol):
    """A minimal provider-neutral completion interface."""

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Complete a request and return a neutral response."""

