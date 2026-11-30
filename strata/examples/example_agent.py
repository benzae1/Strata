"""
Example agent: flags services with too many declared dependencies.

This is a compilable template. To create a real agent:
  1. Copy this file to strata/agents/my_agent.py
  2. Rename the class and set a unique `name`
  3. Replace the stub analysis with real graph queries
  4. Export the class from strata/agents/__init__.py
  5. Call it from the API service layer or CLI the same way OwnershipWeightedDebtAgent is called

See docs/agents.md for the full guide.
"""

from __future__ import annotations

from strata.config.models import StrataConfig
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.references import GraphNodeReference
from strata.graph.store import GraphStore

_DEFAULT_THRESHOLD = 3


class ExampleHighDependencyAgent:
    """Flag services that have more outbound DEPENDS_ON edges than a threshold.

    This is a documentation example, not a production agent.
    """

    name = "example-high-dependency"

    def run(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        """Return one finding per service that exceeds the dependency threshold."""

        findings: list[Finding] = []

        for node in graph_store.list_nodes(node_type="Service"):
            dep_edges = [
                edge
                for edge in graph_store.list_edges(edge_type="DEPENDS_ON")
                if edge.source_id == node.node_id
            ]
            if len(dep_edges) < _DEFAULT_THRESHOLD:
                continue

            service_name = node.properties.get("name", node.node_id)
            dep_count = len(dep_edges)

            findings.append(
                Finding.create(
                    agent_name=self.name,
                    rule_id="high-dependency-count",
                    title=f"{service_name} has {dep_count} declared dependencies",
                    severity=Severity.MEDIUM,
                    confidence=0.80,
                    affected_nodes=(
                        GraphNodeReference(
                            node_id=node.node_id,
                            node_type=node.node_type,
                            labels=node.labels,
                        ),
                    ),
                    summary=(
                        f"{service_name} declares {dep_count} external dependencies. "
                        f"Services with more than {_DEFAULT_THRESHOLD} dependencies "
                        "tend to have wider blast radius when a dependency goes down."
                    ),
                    evidence=(
                        EvidenceItem(
                            evidence_type="dependency-count",
                            label="Dependency count",
                            value=str(dep_count),
                            source_node_id=node.node_id,
                            explanation=f"Threshold is {_DEFAULT_THRESHOLD}.",
                        ),
                    ),
                    recommendations=(
                        Recommendation(
                            summary="Audit and reduce dependencies",
                            action=(
                                f"Review the {dep_count} dependencies of {service_name}. "
                                "Remove or consolidate those that are not strictly required."
                            ),
                            priority="medium",
                        ),
                    ),
                )
            )

        return tuple(findings)
