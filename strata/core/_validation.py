"""Validation helpers for core domain models."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TypeVar

T = TypeVar("T")


def require_non_empty_text(value: str, *, field_name: str) -> str:
    """Return a stripped string or raise when the value is empty."""

    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    return normalized


def require_non_empty_collection(values: Iterable[T], *, field_name: str) -> tuple[T, ...]:
    """Return an immutable non-empty tuple or raise when the collection is empty."""

    normalized = tuple(values)
    if not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    return normalized


def require_probability(value: float, *, field_name: str) -> float:
    """Validate a probability-like value in the inclusive range [0, 1]."""

    if value < 0.0 or value > 1.0:
        raise ValueError(f"{field_name} must be between 0.0 and 1.0.")
    return value
