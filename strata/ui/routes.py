"""Jinja2-rendered UI routes for Strata."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from strata.api.services import (
    ApiService,
    MissingFindingError,
    finding_provenance,
    finding_verification_status,
)
from strata.core.findings import Severity

_TEMPLATES_DIR = Path(__file__).parent / "templates"

_SEVERITY_ORDER = {
    Severity.CRITICAL: 0,
    Severity.HIGH: 1,
    Severity.MEDIUM: 2,
    Severity.LOW: 3,
}


def create_ui_router(get_service: Callable[[], ApiService]) -> APIRouter:
    """Return an APIRouter for the Jinja2 UI, bound to the given service provider."""

    router = APIRouter(prefix="/ui", include_in_schema=False)
    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

    def _render(
        request: Request, template: str, context: dict[str, Any], status_code: int = 200
    ) -> HTMLResponse:
        return templates.TemplateResponse(request, template, context, status_code=status_code)

    @router.get("/", response_class=HTMLResponse)
    def findings_list(
        request: Request,
        api_service: ApiService = Depends(get_service),  # noqa: B008
    ) -> HTMLResponse:
        findings = sorted(
            api_service.list_findings(),
            key=lambda f: (_SEVERITY_ORDER.get(f.severity, 9), -f.confidence),
        )
        return _render(
            request,
            "findings.html",
            {
                "findings": findings,
                "agent_runs": sorted(
                    api_service.list_agent_runs(),
                    key=lambda record: record.agent_name,
                ),
                "active": "findings",
                "finding_provenance": finding_provenance,
                "finding_verification_status": finding_verification_status,
            },
        )

    @router.get("/findings/{finding_id:path}", response_class=HTMLResponse)
    def finding_detail(
        finding_id: str,
        request: Request,
        api_service: ApiService = Depends(get_service),  # noqa: B008
    ) -> HTMLResponse:
        try:
            finding = api_service.get_finding(finding_id)
        except MissingFindingError:
            return _render(
                request,
                "error.html",
                {"message": f"Finding not found: {finding_id}", "active": "findings"},
                status_code=404,
            )
        return _render(
            request,
            "finding_detail.html",
            {
                "finding": finding,
                "active": "findings",
                "finding_provenance": finding_provenance,
                "finding_verification_status": finding_verification_status,
            },
        )

    @router.get("/graph", response_class=HTMLResponse)
    def graph_stats(
        request: Request,
        api_service: ApiService = Depends(get_service),  # noqa: B008
    ) -> HTMLResponse:
        stats = api_service.graph_stats()
        return _render(request, "graph_stats.html", {"stats": stats, "active": "graph"})

    return router
