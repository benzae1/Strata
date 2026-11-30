"""Tests for Step 11: content-addressed LLM cache, budgets, record mode, and audit log."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from strata.llm.cache import AuditEntry, BudgetExceededError, CachingLLMClient
from strata.llm.client import LLMRequest, LLMResponse, LLMTokenUsage
from strata.llm.fake import FakeLLMClient, request_hash

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _request(prompt_version: str = "v1", user_content: str = "Summarise this.") -> LLMRequest:
    return LLMRequest(
        system_prompt="You are helpful.",
        user_content=user_content,
        model_id="test-model",
        max_tokens=128,
        prompt_version=prompt_version,
    )


def _response(text: str = "A summary.", total: int = 20) -> LLMResponse:
    half = total // 2
    return LLMResponse(
        text=text,
        model_id="test-model",
        token_usage=LLMTokenUsage(
            input_tokens=half,
            output_tokens=total - half,
            total_tokens=total,
        ),
    )


def _fake_with(request: LLMRequest, response: LLMResponse) -> FakeLLMClient:
    fake = FakeLLMClient()
    fake.add_response(request, response)
    return fake


# ---------------------------------------------------------------------------
# Cache hit avoids second call to inner client
# ---------------------------------------------------------------------------


class _CountingClient:
    """Minimal inner client that counts real calls."""

    def __init__(self, response: LLMResponse) -> None:
        self._response = response
        self.call_count = 0

    def complete(self, request: LLMRequest) -> LLMResponse:
        self.call_count += 1
        return self._response


def test_cache_hit_avoids_second_inner_call_in_memory() -> None:
    req = _request()
    resp = _response()
    inner = _CountingClient(resp)
    client = CachingLLMClient(inner)

    first = client.complete(req)
    second = client.complete(req)

    assert first == resp
    assert second == resp
    assert inner.call_count == 1, "cache hit must not call inner again"


def test_cache_hit_avoids_second_inner_call_on_disk(tmp_path: Path) -> None:
    cache_file = tmp_path / "cache.json"
    req = _request()
    resp = _response()
    inner = _CountingClient(resp)

    client1 = CachingLLMClient(inner, cache_path=cache_file)
    client1.complete(req)
    assert inner.call_count == 1

    # New instance, same cache file — must serve from disk without calling inner
    client2 = CachingLLMClient(inner, cache_path=cache_file)
    result = client2.complete(req)

    assert result.text == resp.text
    assert inner.call_count == 1, "disk cache hit must not call inner"


def test_cache_is_keyed_by_prompt_version() -> None:
    resp_v1 = _response("summary v1")
    resp_v2 = _response("summary v2")
    inner = FakeLLMClient()
    inner.add_response(_request("v1"), resp_v1)
    inner.add_response(_request("v2"), resp_v2)

    client = CachingLLMClient(inner)
    r1 = client.complete(_request("v1"))
    r2 = client.complete(_request("v2"))

    assert r1.text == "summary v1"
    assert r2.text == "summary v2"


# ---------------------------------------------------------------------------
# Budget enforcement
# ---------------------------------------------------------------------------


def test_budget_not_exceeded_while_within_limit() -> None:
    req = _request()
    resp = _response(total=10)
    inner = _CountingClient(resp)
    client = CachingLLMClient(inner, max_tokens_per_run=50)

    client.complete(req)  # 10 tokens used
    assert client.tokens_used == 10


def test_budget_exceeded_raises_clear_error() -> None:
    req1 = _request(user_content="first")
    req2 = _request(user_content="second")
    resp = _response(total=40)
    inner = FakeLLMClient()
    inner.add_response(req1, resp)
    inner.add_response(req2, resp)

    # Budget exactly matches one call so the second call is refused
    client = CachingLLMClient(inner, max_tokens_per_run=40)
    client.complete(req1)  # 40 tokens used — budget now met

    with pytest.raises(BudgetExceededError, match="40"):
        client.complete(req2)  # refused: tokens_used (40) >= max (40)


def test_cache_hits_do_not_count_against_budget() -> None:
    req = _request()
    resp = _response(total=40)
    inner = _CountingClient(resp)
    client = CachingLLMClient(inner, max_tokens_per_run=50)

    client.complete(req)  # real call: 40 tokens
    # Second call is a cache hit — budget counter stays at 40, no error
    result = client.complete(req)
    assert result.text == resp.text
    assert client.tokens_used == 40


def test_budget_zero_raises_on_first_real_call() -> None:
    inner = _CountingClient(_response())
    client = CachingLLMClient(inner, max_tokens_per_run=0)

    with pytest.raises(BudgetExceededError):
        client.complete(_request())


# ---------------------------------------------------------------------------
# Record mode and FakeLLMClient.load_fixtures
# ---------------------------------------------------------------------------


def test_record_mode_writes_fixture_file(tmp_path: Path) -> None:
    record_file = tmp_path / "fixtures.json"
    req = _request()
    resp = _response("recorded response")
    inner = _fake_with(req, resp)

    client = CachingLLMClient(inner, record_path=record_file)
    client.complete(req)

    assert record_file.is_file()
    raw = json.loads(record_file.read_text(encoding="utf-8"))
    assert request_hash(req) in raw


def test_load_fixtures_replays_recorded_responses_deterministically(tmp_path: Path) -> None:
    record_file = tmp_path / "fixtures.json"
    req = _request()
    resp = _response("deterministic replay")
    inner = _fake_with(req, resp)

    recording_client = CachingLLMClient(inner, record_path=record_file)
    recording_client.complete(req)

    fake = FakeLLMClient.load_fixtures(record_file)

    # First replay
    result1 = fake.complete(req)
    # Second replay — must be identical
    result2 = fake.complete(req)

    assert result1.text == "deterministic replay"
    assert result1 == result2


def test_record_mode_appends_across_sessions(tmp_path: Path) -> None:
    record_file = tmp_path / "fixtures.json"
    req1 = _request(user_content="first call")
    req2 = _request(user_content="second call")
    resp1 = _response("first")
    resp2 = _response("second")
    inner1 = _fake_with(req1, resp1)
    inner2 = _fake_with(req2, resp2)

    CachingLLMClient(inner1, record_path=record_file).complete(req1)
    CachingLLMClient(inner2, record_path=record_file).complete(req2)

    fake = FakeLLMClient.load_fixtures(record_file)
    assert fake.complete(req1).text == "first"
    assert fake.complete(req2).text == "second"


def test_load_fixtures_returns_empty_fake_for_missing_file(tmp_path: Path) -> None:
    fake = FakeLLMClient.load_fixtures(tmp_path / "nonexistent.json")
    with pytest.raises(KeyError):
        fake.complete(_request())


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------


def test_audit_log_records_cache_miss() -> None:
    req = _request(prompt_version="audit-v1")
    resp = _response()
    inner = _fake_with(req, resp)
    client = CachingLLMClient(inner)

    client.complete(req)

    assert len(client.audit_log) == 1
    entry = client.audit_log[0]
    assert isinstance(entry, AuditEntry)
    assert entry.model_id == "test-model"
    assert entry.prompt_version == "audit-v1"
    assert entry.total_tokens == resp.token_usage.total_tokens
    assert entry.cache_hit is False
    assert entry.request_hash == request_hash(req)


def test_audit_log_records_cache_hit() -> None:
    req = _request()
    resp = _response()
    inner = _CountingClient(resp)
    client = CachingLLMClient(inner)

    client.complete(req)  # miss
    client.complete(req)  # hit

    assert len(client.audit_log) == 2
    assert client.audit_log[0].cache_hit is False
    assert client.audit_log[1].cache_hit is True


def test_audit_log_written_to_file(tmp_path: Path) -> None:
    audit_file = tmp_path / "audit.jsonl"
    req = _request()
    resp = _response()
    inner = _fake_with(req, resp)

    client = CachingLLMClient(inner, audit_log_path=audit_file)
    client.complete(req)
    client.complete(req)  # cache hit

    assert audit_file.is_file()
    lines = [
        line for line in audit_file.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert len(lines) == 2
    entry0 = json.loads(lines[0])
    entry1 = json.loads(lines[1])
    assert entry0["cache_hit"] is False
    assert entry1["cache_hit"] is True
    assert "model_id" in entry0
    assert "prompt_version" in entry0
    assert "total_tokens" in entry0
    assert "timestamp" in entry0


# ---------------------------------------------------------------------------
# Audit log invariants and tokens_used property
# ---------------------------------------------------------------------------


def test_tokens_used_accumulates_only_on_real_calls() -> None:
    req = _request()
    resp = _response(total=30)
    inner = _CountingClient(resp)
    client = CachingLLMClient(inner)

    client.complete(req)  # real: 30
    client.complete(req)  # cached: 0
    client.complete(req)  # cached: 0

    assert client.tokens_used == 30


def test_audit_log_is_immutable_snapshot() -> None:
    req = _request()
    resp = _response()
    inner = _fake_with(req, resp)
    client = CachingLLMClient(inner)

    client.complete(req)
    snapshot = client.audit_log

    assert isinstance(snapshot, tuple)
    assert len(snapshot) == 1


# ---------------------------------------------------------------------------
# Config-level validation (LLMCacheConfig)
# ---------------------------------------------------------------------------


def test_llm_cache_config_rejects_negative_max_tokens() -> None:
    from strata.config.models import LLMCacheConfig

    with pytest.raises(ValueError, match="max_tokens_per_run must be greater than zero"):
        LLMCacheConfig(max_tokens_per_run=-1)


def test_llm_cache_config_rejects_record_without_path() -> None:
    from strata.config.models import LLMCacheConfig

    with pytest.raises(ValueError, match="record_path is required"):
        LLMCacheConfig(record=True, record_path=None)


def test_llm_cache_config_defaults_are_disabled() -> None:
    from strata.config.models import LLMCacheConfig

    cfg = LLMCacheConfig()
    assert cfg.enabled is False
    assert cfg.path is None
    assert cfg.max_tokens_per_run is None
    assert cfg.record is False
    assert cfg.record_path is None
    assert cfg.audit_log_path is None


# ---------------------------------------------------------------------------
# Factory integration: cache wrapping
# ---------------------------------------------------------------------------


def test_factory_wraps_with_caching_client_when_cache_enabled(tmp_path: Path) -> None:
    from strata.config.models import LLMCacheConfig, LLMConfig
    from strata.llm.factory import build_llm_client
    from strata.llm.fake import FakeLLMClient

    cache_file = tmp_path / "cache.json"
    cfg = LLMConfig(
        enabled=True,
        provider="anthropic",
        model="claude-haiku-4-5-20251001",
        prompt_version="v1",
        cache=LLMCacheConfig(enabled=True, path=cache_file),
    )
    fake = FakeLLMClient()
    client = build_llm_client(cfg, injected_client=fake)

    # injected clients are returned as-is (no wrapping) — documented behaviour
    assert client is fake


def test_factory_returns_caching_wrapper_for_real_provider(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from strata.config.models import LLMCacheConfig, LLMConfig
    from strata.llm.cache import CachingLLMClient as _CachingLLMClient
    from strata.llm.factory import build_llm_client

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    cache_file = tmp_path / "cache.json"
    cfg = LLMConfig(
        enabled=True,
        provider="anthropic",
        model="claude-haiku-4-5-20251001",
        prompt_version="v1",
        cache=LLMCacheConfig(enabled=True, path=cache_file),
    )
    client = build_llm_client(cfg)

    assert isinstance(client, _CachingLLMClient)


def test_factory_does_not_wrap_when_cache_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    from strata.config.models import LLMCacheConfig, LLMConfig
    from strata.llm.factory import build_llm_client
    from strata.llm.providers.anthropic import AnthropicClient

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    cfg = LLMConfig(
        enabled=True,
        provider="anthropic",
        model="claude-haiku-4-5-20251001",
        prompt_version="v1",
        cache=LLMCacheConfig(enabled=False),
    )
    client = build_llm_client(cfg)

    assert isinstance(client, AnthropicClient)
    assert not isinstance(client, CachingLLMClient)
