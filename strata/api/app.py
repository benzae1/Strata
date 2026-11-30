"""FastAPI application wiring for Strata."""

from __future__ import annotations

from pathlib import Path
from typing import cast

from fastapi import Depends, FastAPI, HTTPException, status

from strata.api.models import (
    FindingResponse,
    GraphEdgeResponse,
    GraphNodeResponse,
    GraphPageResponse,
    GraphStatsResponse,
    HealthResponse,
    IngestRequest,
    IngestResponse,
    NodeNeighborsResponse,
    ReadinessResponse,
    RunDebtAgentRequest,
    RunDebtAgentResponse,
    RunSecurityAgentRequest,
    RunSecurityAgentResponse,
)
from strata.api.services import (
    ApiService,
    MissingFindingError,
    MissingNodeError,
    build_api_service,
    serialize_edge,
    serialize_finding,
    serialize_node,
    serialize_stats,
)
from strata.application.models import AgentRunResult, RunStatus
from strata.config import ConfigError
from strata.diagnostics.readiness import check_readiness
from strata.ui.routes import create_ui_router


def create_app(*, service: ApiService | None = None) -> FastAPI:
    """Create the FastAPI app with an injectable API service."""

    app = FastAPI(
        title="Strata API",
        version="0.1.0",
        summary="API surface for Strata graph and findings data.",
    )
    app.state.api_service = service or build_api_service()

    def get_api_service() -> ApiService:
        return cast(ApiService, app.state.api_service)

    app.include_router(create_ui_router(get_api_service))

    @app.get("/health", tags=["system"], response_model=HealthResponse)
    def healthcheck(
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> HealthResponse:
        return HealthResponse.model_validate(api_service.health())

    @app.get("/readiness", tags=["system"], response_model=ReadinessResponse)
    def readiness(
        config_path: str,
        check_llm: bool = False,
    ) -> ReadinessResponse:
        """Report safe readiness information for a configured project."""

        report = check_readiness(Path(config_path), check_llm=check_llm)
        return ReadinessResponse(
            ready=report.ready,
            checks=[
                {"name": item.name, "status": item.status.value, "message": item.message}
                for item in report.checks
            ],
        )

    @app.get("/graph/stats", tags=["graph"], response_model=GraphStatsResponse)
    def graph_stats(
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> GraphStatsResponse:
        return GraphStatsResponse.model_validate(serialize_stats(api_service.graph_stats()))

    @app.get("/nodes", tags=["graph"], response_model=GraphPageResponse)
    def query_nodes(
        node_type: str | None = None,
        property_key: str | None = None,
        property_value: str | None = None,
        limit: int = 100,
        cursor: str | None = None,
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> GraphPageResponse:
        try:
            page = api_service.query_nodes(
                node_type=node_type,
                property_key=property_key,
                property_value=property_value,
                limit=limit,
                cursor=cursor,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return GraphPageResponse(
            nodes=[GraphNodeResponse.model_validate(serialize_node(node)) for node in page.nodes],
            next_cursor=page.next_cursor,
        )

    @app.get("/edges", tags=["graph"], response_model=GraphPageResponse)
    def query_edges(
        edge_type: str | None = None,
        source_id: str | None = None,
        target_id: str | None = None,
        property_key: str | None = None, property_value: str | None = None,
        limit: int = 100, cursor: str | None = None,
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> GraphPageResponse:
        try:
            page = api_service.query_edges(
                edge_type=edge_type,
                source_id=source_id,
                target_id=target_id,
                property_key=property_key,
                property_value=property_value,
                limit=limit,
                cursor=cursor,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return GraphPageResponse(
            edges=[GraphEdgeResponse.model_validate(serialize_edge(edge)) for edge in page.edges],
            next_cursor=page.next_cursor,
        )

    @app.get("/findings", tags=["findings"], response_model=list[FindingResponse])
    def list_findings(
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> list[FindingResponse]:
        return [
            FindingResponse.model_validate(serialize_finding(finding))
            for finding in api_service.list_findings()
        ]

    @app.get("/findings/{finding_id}", tags=["findings"], response_model=FindingResponse)
    def get_finding(
        finding_id: str,
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> FindingResponse:
        try:
            finding = api_service.get_finding(finding_id)
        except MissingFindingError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return FindingResponse.model_validate(serialize_finding(finding))

    @app.get(
        "/nodes/{node_id:path}/neighbors",
        tags=["graph"],
        response_model=NodeNeighborsResponse,
    )
    def get_neighbors(
        node_id: str,
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> NodeNeighborsResponse:
        try:
            neighbors = api_service.get_neighbors(node_id)
        except MissingNodeError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return NodeNeighborsResponse(
            node_id=node_id,
            neighbors=[
                GraphNodeResponse.model_validate(serialize_node(node)) for node in neighbors
            ],
        )

    @app.get("/nodes/{node_id:path}", tags=["graph"], response_model=GraphNodeResponse)
    def get_node(
        node_id: str,
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> GraphNodeResponse:
        try:
            node = api_service.get_node(node_id)
        except MissingNodeError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        return GraphNodeResponse.model_validate(serialize_node(node))

    @app.post("/ingest", tags=["graph"], response_model=IngestResponse)
    def ingest(
        request: IngestRequest,
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> IngestResponse:
        try:
            if request.full or request.explain_plan:
                summary = api_service.ingest(
                    config_path=Path(request.config_path), full=request.full,
                    explain_plan=request.explain_plan,
                )
            else:
                # Preserve the narrow existing service contract for embedders.
                summary = api_service.ingest(config_path=Path(request.config_path))
        except (ConfigError, OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return IngestResponse(
            config_path=str(summary.config_path),
            project_name=summary.project_name,
            events_emitted=summary.events_emitted,
            nodes_upserted=summary.nodes_upserted,
            edges_upserted=summary.edges_upserted,
            warnings=list(summary.warnings),
            graph_stats=GraphStatsResponse.model_validate(serialize_stats(summary.graph_stats)),
            complete=summary.complete,
            plan=list(summary.plan.extractor_actions),
        )

    @app.post("/agents/debt/run", tags=["agents"], response_model=RunDebtAgentResponse)
    def run_debt_agent(
        request: RunDebtAgentRequest,
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> RunDebtAgentResponse:
        try:
            result = api_service.run_debt_agent(
                config_path=Path(request.config_path),
                findings_store_path=Path(request.findings_store_path),
                use_llm=request.use_llm,
            )
        except (ConfigError, OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if not isinstance(result, AgentRunResult):
            result = AgentRunResult("debt", RunStatus.COMPLETED, result)
        return RunDebtAgentResponse(
            agent_name="debt",
            findings_emitted=len(result.findings),
            findings_store_path=request.findings_store_path,
            status=result.status.value,
            reason=result.reason,
            findings=[
                FindingResponse.model_validate(serialize_finding(finding))
                for finding in result.findings
            ],
        )

    @app.post("/agents/security/run", tags=["agents"], response_model=RunSecurityAgentResponse)
    def run_security_agent(
        request: RunSecurityAgentRequest,
        api_service: ApiService = Depends(get_api_service),  # noqa: B008
    ) -> RunSecurityAgentResponse:
        try:
            result = api_service.run_security_agent(
                config_path=Path(request.config_path),
                findings_store_path=Path(request.findings_store_path),
                use_llm=request.use_llm,
            )
        except (ConfigError, OSError, ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if not isinstance(result, AgentRunResult):
            result = AgentRunResult("security", RunStatus.COMPLETED, result)
        return RunSecurityAgentResponse(
            agent_name="security",
            findings_emitted=len(result.findings),
            findings_store_path=request.findings_store_path,
            status=result.status.value,
            reason=result.reason,
            findings=[
                FindingResponse.model_validate(serialize_finding(finding))
                for finding in result.findings
            ],
        )

    return app


app = create_app()
