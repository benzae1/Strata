"""Deterministic ID helpers for Strata entities."""

from __future__ import annotations

import re
from collections.abc import Iterable
from hashlib import sha256
from pathlib import PurePosixPath
from urllib.parse import quote

_WHITESPACE_PATTERN = re.compile(r"\s+")


def _normalize_token(value: str) -> str:
    normalized = _WHITESPACE_PATTERN.sub("-", value.strip().lower())
    normalized = normalized.replace("_", "-")
    normalized = re.sub(r"-{2,}", "-", normalized)
    if not normalized:
        raise ValueError("ID components must not be empty.")
    return normalized


def _normalize_path(value: str) -> str:
    slash_normalized = value.replace("\\", "/").strip()
    posix_path = PurePosixPath(slash_normalized)
    normalized = str(posix_path).replace("//", "/")
    normalized = normalized.strip("/")
    normalized = _WHITESPACE_PATTERN.sub("-", normalized.lower())
    if not normalized or normalized == ".":
        raise ValueError("Path components must not be empty.")
    return normalized


def _normalize_qualified_name(value: str) -> str:
    segments = [segment for segment in value.strip().split(".") if segment.strip()]
    if not segments:
        raise ValueError("Qualified names must not be empty.")
    return ".".join(_normalize_token(segment) for segment in segments)


def _normalize_email(value: str) -> str:
    collapsed = _WHITESPACE_PATTERN.sub("", value.strip().lower())
    if "@" not in collapsed:
        raise ValueError("Email IDs must contain '@'.")
    local_part, _, domain = collapsed.partition("@")
    if not local_part or not domain:
        raise ValueError("Email IDs must include local and domain parts.")
    return f"{local_part}@{domain}"


def repo_id(repo_name: str) -> str:
    return f"repo:{_normalize_token(repo_name)}"


def file_id(repo_name: str, relative_path: str) -> str:
    return f"file:{_normalize_token(repo_name)}:{_normalize_path(relative_path)}"


def module_id(repo_name: str, module_path: str) -> str:
    return f"module:{_normalize_token(repo_name)}:{_normalize_path(module_path)}"


def function_id(repo_name: str, relative_path: str, qualified_name: str) -> str:
    return (
        f"function:{_normalize_token(repo_name)}:{_normalize_path(relative_path)}:"
        f"{_normalize_qualified_name(qualified_name)}"
    )


def class_id(repo_name: str, relative_path: str, qualified_name: str) -> str:
    return (
        f"class:{_normalize_token(repo_name)}:{_normalize_path(relative_path)}:"
        f"{_normalize_qualified_name(qualified_name)}"
    )


def script_symbol_id(
    repo_name: str, relative_path: str, qualified_name: str, *, is_class: bool
) -> str:
    """Build an ID for a case-sensitive JavaScript or TypeScript symbol."""
    kind = "class" if is_class else "function"
    return f"{kind}:{_normalize_token(repo_name)}:{_normalize_path(relative_path)}:" + quote(
        qualified_name, safe="._$#"
    )


def service_id(service_name: str) -> str:
    return f"service:{_normalize_token(service_name)}"


def team_id(team_name: str) -> str:
    return f"team:{_normalize_token(team_name)}"


def engineer_id(email: str) -> str:
    return f"engineer:{_normalize_email(email)}"


def commit_id(repo_name: str, sha: str) -> str:
    return f"commit:{_normalize_token(repo_name)}:{_normalize_token(sha)}"


def incident_id(incident_name: str) -> str:
    return f"incident:{_normalize_token(incident_name)}"


def capability_id(capability_name: str) -> str:
    return f"capability:{_normalize_token(capability_name)}"


def stable_hash(parts: Iterable[str]) -> str:
    digest = sha256()
    normalized_parts = tuple(_normalize_token(part) for part in parts)
    if not normalized_parts:
        raise ValueError("Stable hashes require at least one input part.")
    for part in normalized_parts:
        digest.update(part.encode("utf-8"))
        digest.update(b"\x1f")
    return digest.hexdigest()[:16]


def finding_id(agent_name: str, finding_key_parts: Iterable[str]) -> str:
    agent = _normalize_token(agent_name)
    return f"finding:{agent}:{stable_hash(finding_key_parts)}"


def security_signal_id(file_ref: str, *parts: str) -> str:
    return f"signal:{stable_hash((file_ref, *(part or '-' for part in parts)))}"
