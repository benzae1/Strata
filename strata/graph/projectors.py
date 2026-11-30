"""Project canonical config events into graph mutations."""

from __future__ import annotations

from strata.core.events import CanonicalEvent
from strata.core.findings import Finding
from strata.core.graph import GraphEdgeMutation, GraphMutationBatch, GraphNodeMutation
from strata.core.ids import stable_hash
from strata.core.references import GraphEdgeReference, GraphNodeReference

_RESOURCE_NODE_TYPE = "Resource"


class ConfigEventProjector:
    """Convert config-emitted canonical events into deterministic graph mutations."""

    batch_name = "config-events"

    def project(self, events: list[CanonicalEvent]) -> GraphMutationBatch:
        node_mutations: dict[str, GraphNodeMutation] = {}
        edge_mutations: dict[tuple[str, str, str, tuple[str, ...]], GraphEdgeMutation] = {}

        for event in sorted(events, key=_event_sort_key):
            for node_mutation in _project_nodes(event):
                node_id = node_mutation.node.node_id
                # Several events can describe one node, so merge instead of replacing.
                node_mutations[node_id] = _merge_node_mutations(
                    node_mutations.get(node_id), node_mutation
                )
            for edge_mutation in _project_edges(event):
                edge_key = (
                    edge_mutation.edge.edge_type,
                    edge_mutation.edge.source.node_id,
                    edge_mutation.edge.target.node_id,
                    edge_mutation.edge.key_parts,
                )
                edge_mutations[edge_key] = edge_mutation

        return GraphMutationBatch(
            batch_name=self.batch_name,
            node_mutations=tuple(
                node_mutations[node_id] for node_id in sorted(node_mutations)
            ),
            edge_mutations=tuple(
                edge_mutations[edge_key] for edge_key in sorted(edge_mutations)
            ),
        )


class FindingProjector:
    """Project structured findings into graph mutations."""

    batch_name = "findings"

    def project(self, findings: list[Finding]) -> GraphMutationBatch:
        node_mutations: dict[str, GraphNodeMutation] = {}
        edge_mutations: dict[tuple[str, str, str, tuple[str, ...]], GraphEdgeMutation] = {}

        for finding in sorted(findings, key=lambda item: item.finding_id):
            finding_mutation = _node_mutation(
                finding.finding_id,
                "Finding",
                agent_name=finding.agent_name,
                confidence=str(finding.confidence),
                created_at=finding.created_at.isoformat(),
                severity=finding.severity.value,
                summary=finding.summary,
                title=finding.title,
            )
            node_mutations[finding.finding_id] = finding_mutation

            for affected_node in finding.affected_nodes:
                edge_mutation = _edge_mutation(
                    "AFFECTS",
                    finding.finding_id,
                    "Finding",
                    affected_node.node_id,
                    affected_node.node_type,
                )
                edge_key = (
                    edge_mutation.edge.edge_type,
                    edge_mutation.edge.source.node_id,
                    edge_mutation.edge.target.node_id,
                    edge_mutation.edge.key_parts,
                )
                edge_mutations[edge_key] = edge_mutation

            for evidence in finding.evidence:
                evidence_id = _finding_evidence_id(
                    finding.finding_id,
                    evidence.label,
                    evidence.value,
                )
                node_mutations[evidence_id] = _node_mutation(
                    evidence_id,
                    "Evidence",
                    evidence_type=evidence.evidence_type,
                    explanation=evidence.explanation or "",
                    label=evidence.label,
                    source_data=evidence.source_data or "",
                    source_node_id=evidence.source_node_id or "",
                    value=evidence.value,
                )
                evidence_edge = _edge_mutation(
                    "SUPPORTED_BY",
                    finding.finding_id,
                    "Finding",
                    evidence_id,
                    "Evidence",
                )
                evidence_edge_key = (
                    evidence_edge.edge.edge_type,
                    evidence_edge.edge.source.node_id,
                    evidence_edge.edge.target.node_id,
                    evidence_edge.edge.key_parts,
                )
                edge_mutations[evidence_edge_key] = evidence_edge

            for recommendation in finding.recommendations:
                recommendation_id = _finding_recommendation_id(
                    finding.finding_id,
                    recommendation.summary,
                    recommendation.action,
                )
                node_mutations[recommendation_id] = _node_mutation(
                    recommendation_id,
                    "Recommendation",
                    action=recommendation.action,
                    priority=recommendation.priority,
                    summary=recommendation.summary,
                )
                recommendation_edge = _edge_mutation(
                    "RECOMMENDS",
                    finding.finding_id,
                    "Finding",
                    recommendation_id,
                    "Recommendation",
                )
                recommendation_edge_key = (
                    recommendation_edge.edge.edge_type,
                    recommendation_edge.edge.source.node_id,
                    recommendation_edge.edge.target.node_id,
                    recommendation_edge.edge.key_parts,
                )
                edge_mutations[recommendation_edge_key] = recommendation_edge

        return GraphMutationBatch(
            batch_name=self.batch_name,
            node_mutations=tuple(
                node_mutations[node_id] for node_id in sorted(node_mutations)
            ),
            edge_mutations=tuple(
                edge_mutations[edge_key] for edge_key in sorted(edge_mutations)
            ),
        )


def _merge_node_mutations(
    existing: GraphNodeMutation | None,
    incoming: GraphNodeMutation,
) -> GraphNodeMutation:
    if existing is None:
        return incoming
    return GraphNodeMutation(
        node=GraphNodeReference(
            node_id=incoming.node.node_id,
            node_type=incoming.node.node_type,
            labels=tuple(sorted({*existing.node.labels, *incoming.node.labels})),
        ),
        properties=dict(sorted({**existing.properties, **incoming.properties}.items())),
    )


def _event_sort_key(event: CanonicalEvent) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    return (event.event_type, event.subject_id, tuple(sorted(event.attributes.items())))


def _project_nodes(event: CanonicalEvent) -> list[GraphNodeMutation]:
    if event.event_type == "TeamDiscovered":
        return [
            _node_mutation(event.subject_id, "Team", name=event.attributes["name"]),
        ]
    if event.event_type == "EngineerDiscovered":
        return [
            _node_mutation(event.subject_id, "Engineer", email=event.attributes["email"]),
        ]
    if event.event_type == "ServiceDiscovered":
        return [
            _node_mutation(event.subject_id, "Service", name=event.attributes["name"]),
        ]
    if event.event_type == "CapabilityDiscovered":
        return [
            _node_mutation(event.subject_id, "Capability", name=event.attributes["name"]),
        ]
    if event.event_type == "RepositoryDiscovered":
        return [
            _node_mutation(
                event.subject_id,
                "Repository",
                name=event.attributes["name"],
                path=event.attributes["path"],
            ),
        ]
    if event.event_type == "FileDiscovered":
        return [
            _node_mutation(
                event.subject_id,
                "File",
                repository_id=event.attributes["repository_id"],
                path=event.attributes["path"],
            ),
        ]
    if event.event_type == "FileMetricsMeasured":
        return [
            _node_mutation(
                event.subject_id,
                "File",
                repository_id=event.attributes["repository_id"],
                size_bytes=event.attributes["size_bytes"],
                **_optional_attributes(event, "line_count", "coverage_ratio"),
            ),
        ]
    if event.event_type == "FileComplexityMeasured":
        return [
            _node_mutation(
                event.subject_id,
                "File",
                repository_id=event.attributes["repository_id"],
                max_cyclomatic=event.attributes["max_cyclomatic"],
                total_cyclomatic=event.attributes["total_cyclomatic"],
                max_cognitive=event.attributes["max_cognitive"],
            ),
        ]
    if event.event_type == "SecuritySignalDetected":
        return [
            _node_mutation(
                event.subject_id,
                "SecuritySignal",
                **{
                    key: event.attributes[key]
                    for key in (
                        "repository_id",
                        "file_id",
                        "tool",
                        "rule_id",
                        "severity",
                        "line",
                        "message",
                        "symbol",
                    )
                },
            ),
        ]
    if event.event_type == "ImportDiscovered":
        if "resolved_module_id" in event.attributes:
            return []
        imported_module = event.attributes["imported_module"]
        return [
            _node_mutation(
                f"module-ref:{imported_module}",
                "ModuleReference",
                name=imported_module,
            ),
        ]
    if event.event_type == "ModuleDiscovered":
        return [
            _node_mutation(
                event.subject_id,
                "Module",
                repository_id=event.attributes["repository_id"],
                file_id=event.attributes["file_id"],
                module_path=event.attributes["module_path"],
                **_optional_attributes(event, "language"),
            ),
        ]
    if event.event_type == "FunctionDiscovered":
        return [
            _node_mutation(
                event.subject_id,
                "Function",
                repository_id=event.attributes["repository_id"],
                file_id=event.attributes["file_id"],
                module_id=event.attributes["module_id"],
                qualified_name=event.attributes["qualified_name"],
                **_optional_attributes(event, "start_line", "end_line"),
            ),
        ]
    if event.event_type == "ClassDiscovered":
        return [
            _node_mutation(
                event.subject_id,
                "Class",
                repository_id=event.attributes["repository_id"],
                file_id=event.attributes["file_id"],
                module_id=event.attributes["module_id"],
                qualified_name=event.attributes["qualified_name"],
                **_optional_attributes(event, "start_line", "end_line"),
            ),
        ]
    if event.event_type == "CommitDiscovered":
        return [
            _node_mutation(
                event.subject_id,
                "Commit",
                repository_id=event.attributes["repository_id"],
                sha=event.attributes["sha"],
                authored_at=event.attributes["authored_at"],
            ),
        ]
    if event.event_type == "IncidentDiscovered":
        return [
            _node_mutation(
                event.subject_id,
                "Incident",
                incident_id=event.attributes["incident_id"],
                severity=event.attributes["severity"],
                status=event.attributes["status"],
                summary=event.attributes["summary"],
                tags=event.attributes["tags"],
                timestamp=event.attributes["timestamp"],
                title=event.attributes["title"],
            ),
        ]
    if event.event_type == "FileTouchedByCommit":
        return [
            _node_mutation(
                event.subject_id,
                "File",
                repository_id=event.attributes["repository_id"],
                path=event.attributes["path"],
            ),
        ]
    if event.event_type == "FileChurnMeasured":
        return [
            _node_mutation(
                event.subject_id,
                "File",
                repository_id=event.attributes["repository_id"],
                churn_commit_count=event.attributes["commit_count"],
                churn_window_days=event.attributes["window_days"],
            ),
        ]
    if event.event_type == "ServiceDependsOnResource":
        return [
            _node_mutation(
                event.attributes["dependency_id"],
                _RESOURCE_NODE_TYPE,
                dependency_id=event.attributes["dependency_id"],
            ),
        ]
    return []


def _project_edges(event: CanonicalEvent) -> list[GraphEdgeMutation]:
    if event.event_type == "EngineerAssignedToTeam":
        return [
            _edge_mutation(
                "SUPPORTS",
                event.subject_id,
                "Engineer",
                event.attributes["team_id"],
                "Team",
            ),
        ]
    if event.event_type == "TeamOwnsService":
        return [
            _edge_mutation(
                "OWNS",
                event.attributes["team_id"],
                "Team",
                event.subject_id,
                "Service",
            ),
        ]
    if event.event_type == "ServiceDependsOnResource":
        return [
            _edge_mutation(
                "DEPENDS_ON",
                event.subject_id,
                "Service",
                event.attributes["dependency_id"],
                _RESOURCE_NODE_TYPE,
            ),
        ]
    if event.event_type == "ServiceImplementsCapability":
        return [
            _edge_mutation(
                "IMPLEMENTS",
                event.subject_id,
                "Service",
                event.attributes["capability_id"],
                "Capability",
            ),
        ]
    if event.event_type == "RepositoryMappedToService":
        return [
            _edge_mutation(
                "IMPLEMENTS",
                event.subject_id,
                "Repository",
                event.attributes["service_id"],
                "Service",
            ),
        ]
    if event.event_type == "FileDiscovered":
        return [
            _edge_mutation(
                "CONTAINS",
                event.attributes["repository_id"],
                "Repository",
                event.subject_id,
                "File",
            ),
        ]
    if event.event_type == "SecuritySignalDetected":
        return [
            _edge_mutation(
                "HAS_SIGNAL",
                event.attributes["file_id"],
                "File",
                event.subject_id,
                "SecuritySignal",
            ),
        ]
    if event.event_type == "ModuleDiscovered":
        return [
            _edge_mutation(
                "CONTAINS",
                event.attributes["file_id"],
                "File",
                event.subject_id,
                "Module",
            ),
        ]
    if event.event_type == "ImportDiscovered":
        resolved = event.attributes.get("resolved_module_id")
        if resolved is not None:
            return [_edge_mutation(
                "IMPORTS", event.subject_id, "Module", resolved, "Module",
                key_parts=(event.attributes["imported_module"], event.attributes["import_kind"]),
                specifier=event.attributes["imported_module"],
                import_kind=event.attributes["import_kind"],
            )]
        return [
            _edge_mutation(
                "IMPORTS",
                event.subject_id,
                "Module",
                f"module-ref:{event.attributes['imported_module']}",
                "ModuleReference",
            ),
        ]
    if event.event_type == "FunctionDiscovered":
        return [
            _edge_mutation(
                "CONTAINS",
                event.attributes["module_id"],
                "Module",
                event.subject_id,
                "Function",
            ),
        ]
    if event.event_type == "ClassDiscovered":
        return [
            _edge_mutation(
                "CONTAINS",
                event.attributes["module_id"],
                "Module",
                event.subject_id,
                "Class",
            ),
        ]
    if event.event_type == "FunctionCallDiscovered":
        return [
            _edge_mutation(
                "CALLS",
                event.subject_id,
                "Function",
                event.attributes["callee_function_id"],
                "Function",
            ),
        ]
    if event.event_type == "ClassInheritanceDiscovered":
        return [
            _edge_mutation(
                "INHERITS",
                event.subject_id,
                "Class",
                event.attributes["base_class_id"],
                "Class",
            ),
        ]
    if event.event_type == "CommitDiscovered":
        return [
            _edge_mutation(
                "CONTAINS",
                event.attributes["repository_id"],
                "Repository",
                event.subject_id,
                "Commit",
            ),
        ]
    if event.event_type == "CommitAuthoredByEngineer":
        return [
            _edge_mutation(
                "AUTHORED",
                event.attributes["engineer_id"],
                "Engineer",
                event.subject_id,
                "Commit",
            ),
        ]
    if event.event_type == "FileTouchedByCommit":
        return [
            _edge_mutation(
                "TOUCHED",
                event.attributes["commit_id"],
                "Commit",
                event.subject_id,
                "File",
            ),
            _edge_mutation(
                "CONTAINS",
                event.attributes["repository_id"],
                "Repository",
                event.subject_id,
                "File",
            ),
        ]
    if event.event_type == "IncidentRelatedToService":
        return [
            _edge_mutation(
                "RELATED_TO_INCIDENT",
                event.subject_id,
                "Incident",
                event.attributes["service_id"],
                "Service",
            ),
        ]
    if event.event_type == "IncidentRelatedToRepository":
        return [
            _edge_mutation(
                "RELATED_TO_INCIDENT",
                event.subject_id,
                "Incident",
                event.attributes["repository_id"],
                "Repository",
            ),
        ]
    if event.event_type == "IncidentRelatedToFile":
        return [
            _edge_mutation(
                "RELATED_TO_INCIDENT",
                event.subject_id,
                "Incident",
                event.attributes["file_id"],
                "File",
            ),
        ]
    return []


def _optional_attributes(event: CanonicalEvent, *names: str) -> dict[str, str]:
    return {name: event.attributes[name] for name in names if name in event.attributes}


def _node_mutation(node_id: str, node_type: str, **properties: str) -> GraphNodeMutation:
    return GraphNodeMutation(
        node=GraphNodeReference(
            node_id=node_id,
            node_type=node_type,
            labels=(node_type,),
        ),
        properties=dict(sorted(properties.items())),
    )


def _edge_mutation(
    edge_type: str,
    source_id: str,
    source_type: str,
    target_id: str,
    target_type: str,
    *,
    key_parts: tuple[str, ...] = (),
    **properties: str,
) -> GraphEdgeMutation:
    return GraphEdgeMutation(
        edge=GraphEdgeReference(
            edge_type=edge_type,
            source=GraphNodeReference(
                node_id=source_id,
                node_type=source_type,
                labels=(source_type,),
            ),
            target=GraphNodeReference(
                node_id=target_id,
                node_type=target_type,
                labels=(target_type,),
            ),
            key_parts=key_parts,
        ),
        properties=properties,
    )


def _finding_evidence_id(finding_id: str, label: str, value: str) -> str:
    return f"evidence:{stable_hash((finding_id, label, value))}"


def _finding_recommendation_id(finding_id: str, summary: str, action: str) -> str:
    return f"recommendation:{stable_hash((finding_id, summary, action))}"
