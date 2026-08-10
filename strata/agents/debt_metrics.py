"""Deterministic metric collection for debt analysis."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import PurePosixPath

from strata.agents.debt_context import _GraphDebtContext
from strata.graph.models import GraphNode


@dataclass(frozen=True, slots=True)
class _FileDebtMetrics:
    file_node: GraphNode
    repository_id: str
    repository_path: str
    service_id: str | None
    service_name: str | None
    line_count: int | None
    function_count: int
    class_count: int
    import_count: int
    churn_commit_count: int | None
    churn_window_days: int | None
    contributor_count: int | None
    primary_owner_share: float | None
    direct_test_count: int
    nearby_test_count: int
    related_incident_ids: tuple[str, ...]
    recent_incident_count: int
    capability_count: int | None
    dependent_service_count: int | None
    is_critical_path: bool | None


def _collect_file_metrics(
    file_node: GraphNode,
    context: _GraphDebtContext,
) -> _FileDebtMetrics:
    repository_id = file_node.properties.get("repository_id", "")
    repository_path = file_node.properties.get(
        "path",
        file_node.node_id,
    )
    line_count = _optional_int(
        file_node.properties.get("line_count")
    )
    churn_commit_count = _optional_int(
        file_node.properties.get("churn_commit_count")
    )
    churn_window_days = _optional_int(
        file_node.properties.get("churn_window_days")
    )

    module_ids = tuple(
        edge.target_id
        for edge in context.outgoing(
            file_node.node_id,
            edge_type="CONTAINS",
        )
        if (
            target := context.get_node(edge.target_id)
        ) is not None
        and target.node_type == "Module"
    )

    function_count = 0
    class_count = 0
    import_count = 0

    for module_id in module_ids:
        for edge in context.outgoing(module_id):
            if edge.edge_type == "CONTAINS":
                target_node = context.get_node(
                    edge.target_id
                )
                if target_node is None:
                    continue

                if target_node.node_type == "Function":
                    function_count += 1

                if target_node.node_type == "Class":
                    class_count += 1

            if edge.edge_type == "IMPORTS":
                import_count += 1

    touched_commits = tuple(
        edge.source_id
        for edge in context.incoming(
            file_node.node_id,
            edge_type="TOUCHED",
        )
    )

    author_counter: Counter[str] = Counter()

    for commit_id in touched_commits:
        for authored_edge in context.incoming(
            commit_id,
            edge_type="AUTHORED",
        ):
            author_counter[authored_edge.source_id] += 1

    contributor_count = (
        len(author_counter)
        if author_counter
        else None
    )

    primary_owner_share = None

    if author_counter:
        primary_owner_share = (
            max(author_counter.values())
            / sum(author_counter.values())
        )

    repository_test_files = [
        node
        for node in context.nodes_by_id.values()
        if node.node_type == "File"
        and node.properties.get("repository_id")
        == repository_id
        and _is_test_file(node)
    ]

    direct_test_count, nearby_test_count = (
        _count_related_tests(
            file_node,
            repository_test_files,
        )
    )

    service_id = _resolve_repository_service_id(
        repository_id,
        context,
    )

    service_name = None

    if service_id is not None:
        service_node = context.get_node(service_id)
        if service_node is not None:
            service_name = service_node.properties.get(
                "name"
            )

    related_incident_ids = _collect_related_incidents(
        file_node=file_node,
        repository_id=repository_id,
        service_id=service_id,
        context=context,
    )

    recent_incident_count = _count_recent_incidents(
        related_incident_ids,
        context,
    )

    capability_count = _count_service_capabilities(
        service_id,
        context,
    )

    dependent_service_count = _count_service_dependents(
        service_id,
        context,
    )

    is_critical_path = None

    if (
        capability_count is not None
        or recent_incident_count > 0
    ):
        is_critical_path = bool(
            (capability_count or 0) > 0
            or recent_incident_count > 0
        )

    return _FileDebtMetrics(
        file_node=file_node,
        repository_id=repository_id,
        repository_path=repository_path,
        service_id=service_id,
        service_name=service_name,
        line_count=line_count,
        function_count=function_count,
        class_count=class_count,
        import_count=import_count,
        churn_commit_count=churn_commit_count,
        churn_window_days=churn_window_days,
        contributor_count=contributor_count,
        primary_owner_share=primary_owner_share,
        direct_test_count=direct_test_count,
        nearby_test_count=nearby_test_count,
        related_incident_ids=related_incident_ids,
        recent_incident_count=recent_incident_count,
        capability_count=capability_count,
        dependent_service_count=dependent_service_count,
        is_critical_path=is_critical_path,
    )


def _is_test_file(file_node: GraphNode) -> bool:
    path = file_node.properties.get(
        "path",
        "",
    ).lower()
    name = PurePosixPath(path).name

    return (
        "/tests/" in f"/{path}/"
        or name.startswith("test_")
        or name.endswith("_test.py")
        or name.endswith("_spec.py")
    )


def _resolve_repository_service_id(
    repository_id: str,
    context: _GraphDebtContext,
) -> str | None:
    for edge in context.outgoing(
        repository_id,
        edge_type="IMPLEMENTS",
    ):
        target_node = context.get_node(edge.target_id)

        if (
            target_node is not None
            and target_node.node_type == "Service"
        ):
            return target_node.node_id

    return None


def _count_related_tests(
    file_node: GraphNode,
    repository_test_files: list[GraphNode],
) -> tuple[int, int]:
    file_path = PurePosixPath(
        file_node.properties.get("path", "")
    )
    file_stem = file_path.stem.replace("_", "")

    direct = 0
    nearby = 0

    for test_node in repository_test_files:
        test_path = PurePosixPath(
            test_node.properties.get("path", "")
        )
        test_stem = test_path.stem.replace("_", "")

        shared_parent = (
            test_path.parent == file_path.parent
        )
        mentions_file = (
            bool(file_stem)
            and file_stem in test_stem
        )

        if shared_parent or mentions_file:
            nearby += 1

        if mentions_file:
            direct += 1

    return direct, nearby


def _collect_related_incidents(
    *,
    file_node: GraphNode,
    repository_id: str,
    service_id: str | None,
    context: _GraphDebtContext,
) -> tuple[str, ...]:
    incident_ids: set[str] = set()

    for edge in context.incoming(
        file_node.node_id,
        edge_type="RELATED_TO_INCIDENT",
    ):
        incident_ids.add(edge.source_id)

    for edge in context.incoming(
        repository_id,
        edge_type="RELATED_TO_INCIDENT",
    ):
        incident_ids.add(edge.source_id)

    if service_id is not None:
        for edge in context.incoming(
            service_id,
            edge_type="RELATED_TO_INCIDENT",
        ):
            incident_ids.add(edge.source_id)

    return tuple(sorted(incident_ids))


def _count_recent_incidents(
    incident_ids: tuple[str, ...],
    context: _GraphDebtContext,
) -> int:
    incident_timestamps: list[datetime] = []

    for incident_id in incident_ids:
        incident_node = context.get_node(incident_id)

        if incident_node is None:
            continue

        timestamp_value = incident_node.properties.get(
            "timestamp"
        )

        if timestamp_value is None:
            continue

        incident_timestamps.append(
            datetime.fromisoformat(
                timestamp_value.replace(
                    "Z",
                    "+00:00",
                )
            )
        )

    if not incident_timestamps:
        return 0

    newest = max(incident_timestamps)
    cutoff = newest - timedelta(days=90)

    return sum(
        1
        for value in incident_timestamps
        if value >= cutoff
    )


def _count_service_capabilities(
    service_id: str | None,
    context: _GraphDebtContext,
) -> int | None:
    if service_id is None:
        return None

    capability_edges = [
        edge
        for edge in context.outgoing(
            service_id,
            edge_type="IMPLEMENTS",
        )
        if (
            target := context.get_node(edge.target_id)
        ) is not None
        and target.node_type == "Capability"
    ]

    return len(capability_edges)


def _count_service_dependents(
    service_id: str | None,
    context: _GraphDebtContext,
) -> int | None:
    if service_id is None:
        return None

    dependent_repositories = [
        edge.source_id
        for edge in context.incoming(
            service_id,
            edge_type="IMPLEMENTS",
        )
        if (
            source := context.get_node(edge.source_id)
        ) is not None
        and source.node_type == "Repository"
    ]

    return len(dependent_repositories)


def _optional_int(
    value: str | None,
) -> int | None:
    if value is None or value == "":
        return None

    return int(value)
