"""Tests for the Windows installer helpers."""

from __future__ import annotations

from strata.install.windows import editable_install_target


def test_editable_install_target_without_extras() -> None:
    assert editable_install_target(extras=()) == "."


def test_editable_install_target_with_extras() -> None:
    assert editable_install_target(extras=("dev", "llm-openai")) == ".[dev,llm-openai]"


def test_editable_install_target_ignores_blank_entries() -> None:
    assert editable_install_target(extras=("dev", " ", "llm-openai")) == ".[dev,llm-openai]"
