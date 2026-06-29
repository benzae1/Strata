"""Smoke tests for the FastAPI application."""

from fastapi import FastAPI

from strata.api.app import app


def test_app_imports() -> None:
    assert isinstance(app, FastAPI)
    assert app.title == "Strata API"
