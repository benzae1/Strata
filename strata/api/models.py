"""API request and response models for Strata."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Minimal health response."""

    status: str


class ReadinessResponse(BaseModel):
    """Safe, structured readiness result."""

    ready: bool
    checks: list[dict[str, str]] = Field(default_factory=list)


class GraphStatsResponse(BaseModel):
    """Serialized graph statistics."""

    node_count: int
    edge_count: int
    node_counts_by_type: dict[str, int] = Field(default_factory=dict)
    edge_counts_by_type: dict[str, int] = Field(default_factory=dict)


class GraphNodeResponse(BaseModel):
    """Serialized graph node response."""

    node_id: str
    node_type: str
    labels: list[str] = Field(default_factory=list)
    properties: dict[str, str] = Field(default_factory=dict)


class GraphEdgeResponse(BaseModel):
    """Serialized graph edge response."""

    edge_type: str
    source_id: str
    target_id: str
    key_parts: list[str] = Field(default_factory=list)
    properties: dict[str, str] = Field(default_factory=dict)


class NodeNeighborsResponse(BaseModel):
    """Serialized node neighbor lookup."""

    node_id: str
    neighbors: list[GraphNodeResponse] = Field(default_factory=list)


class GraphPageResponse(BaseModel):
    """A deterministic graph page with an opaque continuation cursor."""

    nodes: list[GraphNodeResponse] = Field(default_factory=list)
    edges: list[GraphEdgeResponse] = Field(default_factory=list)
    next_cursor: str | None = None


class EvidenceItemResponse(BaseModel):
    """Serialized evidence item."""

    evidence_type: str
    label: str
    value: str
    source_node_id: str | None = None
    source_data: str | None = None
    explanation: str | None = None


class RecommendationResponse(BaseModel):
    """Serialized recommendation."""

    summary: str
    action: str
    priority: str


class FindingResponse(BaseModel):
    """Serialized finding response."""

    finding_id: str
    agent_name: str
    title: str
    severity: str
    confidence: float
    provenance: str
    verification_status: str | None = None
    affected_node_ids: list[str] = Field(default_factory=list)
    summary: str
    evidence: list[EvidenceItemResponse] = Field(default_factory=list)
    recommendations: list[RecommendationResponse] = Field(default_factory=list)
    created_at: datetime


class IngestRequest(BaseModel):
    """Request payload for ingestion."""

    config_path: str
    full: bool = False
    explain_plan: bool = False


class IngestResponse(BaseModel):
    """Serialized ingestion summary."""

    config_path: str
    project_name: str
    events_emitted: int
    nodes_upserted: int
    edges_upserted: int
    warnings: list[str] = Field(default_factory=list)
    graph_stats: GraphStatsResponse
    complete: bool = True
    plan: list[tuple[str, str]] = Field(default_factory=list)


class RunDebtAgentRequest(BaseModel):
    """Request payload for debt-agent execution."""

    config_path: str
    findings_store_path: str = ".strata/findings.json"
    use_llm: bool | None = None


class RunDebtAgentResponse(BaseModel):
    """Serialized debt-agent run summary."""

    agent_name: str
    findings_emitted: int
    findings_store_path: str
    status: str = "completed"
    reason: str | None = None
    findings: list[FindingResponse] = Field(default_factory=list)


class RunSecurityAgentRequest(BaseModel):
    """Request payload for security-agent execution."""

    config_path: str
    findings_store_path: str = ".strata/findings.json"
    use_llm: bool | None = None


class RunSecurityAgentResponse(BaseModel):
    """Serialized security-agent run summary."""

    agent_name: str
    findings_emitted: int
    findings_store_path: str
    status: str = "completed"
    reason: str | None = None
    findings: list[FindingResponse] = Field(default_factory=list)
