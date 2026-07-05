"""Deterministic fake LLM client for tests."""

from __future__ import annotations

import json
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path

from strata.llm.client import JSONValue, LLMClient, LLMRequest, LLMResponse


def request_hash(request: LLMRequest) -> str:
    """Return a deterministic hash for an LLM request."""

    payload: dict[str, JSONValue] = {
        "system_prompt": request.system_prompt,
        "user_content": request.user_content,
        "model_id": request.model_id,
        "max_tokens": request.max_tokens,
        "prompt_version": request.prompt_version,
        "json_schema": request.json_schema,
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return sha256(serialized.encode("utf-8")).hexdigest()


class FakeLLMClient(LLMClient):
    """A canned-response LLM client keyed by request hash."""

    def __init__(self, responses_by_hash: Mapping[str, LLMResponse] | None = None) -> None:
        self._responses_by_hash: dict[str, LLMResponse] = dict(responses_by_hash or {})

    def add_response(self, request: LLMRequest, response: LLMResponse) -> None:
        """Register a canned response for the provided request."""

        self._responses_by_hash[request_hash(request)] = response

    def complete(self, request: LLMRequest) -> LLMResponse:
        response_key = request_hash(request)
        try:
            return self._responses_by_hash[response_key]
        except KeyError as exc:
            raise KeyError(
                "FakeLLMClient has no canned response for request hash "
                f"{response_key}. Register one with add_response()."
            ) from exc

    @classmethod
    def load_fixtures(cls, path: Path) -> "FakeLLMClient":
        """Load canned responses from a cache/record JSON file written by CachingLLMClient."""
        from strata.llm.cache import _load_json_file, response_from_dict

        raw = _load_json_file(path)
        responses: dict[str, LLMResponse] = {}
        for key, data in raw.items():
            if isinstance(data, dict):
                responses[key] = response_from_dict(data)
        return cls(responses)

