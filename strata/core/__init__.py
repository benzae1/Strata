"""Shared contracts and domain models for Strata."""

from strata.core.agents import AgentContext, AgentRunRecord
from strata.core.events import CanonicalEvent
from strata.core.extractors import ExtractorResult
from strata.core.findings import (
    EvidenceItem,
    Finding,
    FindingLocation,
    FindingReference,
    Recommendation,
    Severity,
)
from strata.core.graph import (
    GraphEdgeMutation,
    GraphMutationBatch,
    GraphNodeMutation,
    SnapshotScope,
)
from strata.core.references import GraphEdgeReference, GraphNodeReference

__all__ = [
    "AgentContext",
    "AgentRunRecord",
    "CanonicalEvent",
    "EvidenceItem",
    "ExtractorResult",
    "Finding",
    "FindingReference",
    "FindingLocation",
    "GraphEdgeMutation",
    "GraphEdgeReference",
    "GraphMutationBatch",
    "GraphNodeMutation",
    "GraphNodeReference",
    "Recommendation",
    "SnapshotScope",
    "Severity",
]
