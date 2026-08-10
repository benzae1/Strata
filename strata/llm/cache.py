"""Content-addressed LLM response cache, per-run token budgets, record mode, and audit log."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from strata.llm.client import LLMClient, LLMRequest, LLMResponse, LLMTokenUsage
from strata.llm.fake import request_hash
from strata.persistence.atomic import AtomicFile

_logger = logging.getLogger(__name__)


class BudgetExceededError(Exception):
    """Raised when the per-run token budget is exhausted before a call is made."""


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """A record of a single LLM completion call."""

    timestamp: str
    request_hash: str
    model_id: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cache_hit: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "request_hash": self.request_hash,
            "model_id": self.model_id,
            "prompt_version": self.prompt_version,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "cache_hit": self.cache_hit,
        }


def _load_json_file(path: Path) -> dict[str, Any]:
    """Load a JSON dict from disk, returning {} on absence or parse failure."""
    if not path.is_file():
        return {}
    try:
        raw: Any = AtomicFile(path).read_json()
        if isinstance(raw, dict):
            return raw
    except (json.JSONDecodeError, OSError) as exc:
        _logger.warning("Failed to read LLM JSON file %s: %s", path, exc)
    return {}


def response_to_dict(response: LLMResponse) -> dict[str, Any]:
    """Serialise an LLMResponse to a JSON-safe dict for caching/recording."""
    return {
        "text": response.text,
        "model_id": response.model_id,
        "structured_payload": response.structured_payload,
        "input_tokens": response.token_usage.input_tokens,
        "output_tokens": response.token_usage.output_tokens,
        "total_tokens": response.token_usage.total_tokens,
    }


def response_from_dict(data: dict[str, Any]) -> LLMResponse:
    """Deserialise an LLMResponse from a cached/recorded dict."""
    return LLMResponse(
        text=str(data["text"]),
        model_id=str(data["model_id"]),
        structured_payload=data.get("structured_payload"),
        token_usage=LLMTokenUsage(
            input_tokens=int(data["input_tokens"]),
            output_tokens=int(data["output_tokens"]),
            total_tokens=int(data["total_tokens"]),
        ),
    )


class CachingLLMClient:
    """Wraps any LLMClient with a content-addressed cache, token budget, record mode, and audit log.

    Cache key: SHA-256 of the full serialised request (which includes prompt_version),
    so re-runs over an identical graph slice with the same prompt version are free.

    Budget: ``max_tokens_per_run`` counts real-call tokens only (cache hits are free).
    Once the cumulative total meets or exceeds the cap, further real calls raise
    ``BudgetExceededError`` with a clear message.

    Record mode: every real response is appended to ``record_path`` in the same JSON
    format as the persistent cache, so ``FakeLLMClient.load_fixtures(record_path)`` can
    replay them deterministically in tests.

    Audit log: every call (hit or miss) is recorded as an ``AuditEntry``.  If
    ``audit_log_path`` is set, entries are also appended as JSONL lines to that file.
    """

    def __init__(
        self,
        inner: LLMClient,
        *,
        cache_path: Path | None = None,
        max_tokens_per_run: int | None = None,
        record_path: Path | None = None,
        audit_log_path: Path | None = None,
    ) -> None:
        self._inner = inner
        self._cache_path = cache_path
        self._max_tokens = max_tokens_per_run
        self._record_path = record_path
        self._audit_log_path = audit_log_path
        self._audit: list[AuditEntry] = []
        self._tokens_used: int = 0
        self._cache: dict[str, Any] = (
            _load_json_file(cache_path) if cache_path is not None else {}
        )

    # --- public interface ---

    @property
    def audit_log(self) -> tuple[AuditEntry, ...]:
        """All audit entries recorded since this client was constructed."""
        return tuple(self._audit)

    @property
    def tokens_used(self) -> int:
        """Cumulative real-call tokens consumed this run (cache hits excluded)."""
        return self._tokens_used

    def complete(self, request: LLMRequest) -> LLMResponse:
        """Complete a request, checking the cache first and enforcing the budget."""
        key = request_hash(request)
        cached_data = self._cache.get(key)

        if isinstance(cached_data, dict):
            response = response_from_dict(cached_data)
            self._record_audit(request, response, cache_hit=True)
            return response

        if self._max_tokens is not None and self._tokens_used >= self._max_tokens:
            raise BudgetExceededError(
                f"Per-run token budget of {self._max_tokens} exhausted "
                f"(used: {self._tokens_used}). Raise llm.cache.max_tokens_per_run "
                "or reduce the number of LLM calls per run."
            )

        response = self._inner.complete(request)
        self._tokens_used += response.token_usage.total_tokens
        self._record_audit(request, response, cache_hit=False)
        self._write_to_cache(key, response)
        if self._record_path is not None:
            self._write_to_record(key, response)

        return response

    # --- private helpers ---

    def _record_audit(
        self, request: LLMRequest, response: LLMResponse, *, cache_hit: bool
    ) -> None:
        entry = AuditEntry(
            timestamp=datetime.now(UTC).isoformat(),
            request_hash=request_hash(request),
            model_id=response.model_id,
            prompt_version=request.prompt_version,
            input_tokens=response.token_usage.input_tokens,
            output_tokens=response.token_usage.output_tokens,
            total_tokens=response.token_usage.total_tokens,
            cache_hit=cache_hit,
        )
        self._audit.append(entry)
        if self._audit_log_path is not None:
            self._append_audit_entry(entry)

    def _write_to_cache(self, key: str, response: LLMResponse) -> None:
        self._cache[key] = response_to_dict(response)
        if self._cache_path is None:
            return
        try:
            # Keep the response-hash map shape for fixture compatibility while
            # recording the format version alongside it.
            AtomicFile(self._cache_path).write_json(
                {"schema_version": 1, **self._cache}
            )
        except (OSError, RuntimeError) as exc:
            _logger.warning("Failed to write LLM cache to %s: %s", self._cache_path, exc)

    def _write_to_record(self, key: str, response: LLMResponse) -> None:
        record_path = self._record_path
        if record_path is None:
            return
        existing = _load_json_file(record_path)
        existing[key] = response_to_dict(response)
        try:
            AtomicFile(record_path).write_json(
                {"schema_version": 1, **existing}
            )
        except (OSError, RuntimeError) as exc:
            _logger.warning(
                "Failed to write LLM fixture record to %s: %s", record_path, exc
            )

    def _append_audit_entry(self, entry: AuditEntry) -> None:
        try:
            line = json.dumps(entry.to_dict())
            with self._audit_log_path.open("a", encoding="utf-8") as fh:  # type: ignore[union-attr]
                fh.write(line + "\n")
        except OSError as exc:
            _logger.warning(
                "Failed to append to LLM audit log %s: %s", self._audit_log_path, exc
            )
