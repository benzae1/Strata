"""Tests for the FastAPI graph and findings API."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from strata.api.app import app, create_app
from strata.api.services import ApiService
from strata.core.findings import EvidenceItem, Finding, Recommendation, Severity
from strata.core.graph import GraphEdgeMutation, GraphMutationBatch, GraphNodeMutation
from strata.core.references import GraphEdgeReference, GraphNodeReference
from strata.graph import InMemoryGraphStore, LocalFindingStore


def _git_available() -> bool:
    return shutil.which("git") is not None


def _run_git(repo_path: Path, *args: str, env: dict[str, str] | None = None) -> None:
    subprocess.run(
        ["git", "-C", str(repo_path), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def test_app_imports() -> None:
    assert isinstance(app, FastAPI)
    assert app.title == "Strata API"


def test_health_endpoint_works() -> None:
    client = TestClient(create_app())

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_graph_stats_endpoint_returns_counts(tmp_path: Path) -> None:
    client = TestClient(create_app(service=_seeded_service(tmp_path)))

    response = client.get("/graph/stats")

    assert response.status_code == 200
    body = response.json()
    assert body["node_count"] >= 2
    assert body["edge_count"] >= 1
    assert body["node_counts_by_type"]["File"] == 1


def test_findings_endpoints_return_structured_json(tmp_path: Path) -> None:
    service = _seeded_service(tmp_path)
    finding = _sample_finding()
    service.findings_store.save_findings((finding,))
    client = TestClient(create_app(service=service))

    list_response = client.get("/findings")
    show_response = client.get(f"/findings/{finding.finding_id}")

    assert list_response.status_code == 200
    assert list_response.json()[0]["finding_id"] == finding.finding_id
    assert list_response.json()[0]["provenance"] == "llm-verified"
    assert list_response.json()[0]["confidence"] == finding.confidence
    assert list_response.json()[0]["evidence"]
    assert show_response.status_code == 200
    assert show_response.json()["recommendations"]


def test_findings_missing_returns_404(tmp_path: Path) -> None:
    client = TestClient(create_app(service=_seeded_service(tmp_path)))

    response = client.get("/findings/finding:debt:missing")

    assert response.status_code == 404
    assert "Finding not found" in response.json()["detail"]


def test_node_lookup_and_neighbors_work(tmp_path: Path) -> None:
    client = TestClient(create_app(service=_seeded_service(tmp_path)))

    node_response = client.get("/nodes/file:billing-service:billing/payment_rules.py")
    neighbors_response = client.get(
        "/nodes/repo:billing-service/neighbors"
    )

    assert node_response.status_code == 200
    assert node_response.json()["node_type"] == "File"
    assert neighbors_response.status_code == 200
    assert neighbors_response.json()["neighbors"]


def test_missing_node_returns_404(tmp_path: Path) -> None:
    client = TestClient(create_app(service=_seeded_service(tmp_path)))

    response = client.get("/nodes/file:missing")

    assert response.status_code == 404
    assert "Node not found" in response.json()["detail"]


@pytest.mark.skipif(not _git_available(), reason="git CLI is required for ingest endpoint test")
def test_post_ingest_calls_existing_ingestion_service(tmp_path: Path) -> None:
    config_path = _write_api_fixture_config(tmp_path)
    client = TestClient(create_app())

    response = client.post("/ingest", json={"config_path": str(config_path)})

    assert response.status_code == 200
    body = response.json()
    assert body["project_name"] == "demo-commerce"
    assert body["graph_stats"]["node_count"] > 0


@pytest.mark.skipif(not _git_available(), reason="git CLI is required for debt-agent endpoint test")
def test_post_debt_agent_run_calls_existing_agent_service(tmp_path: Path) -> None:
    config_path = _write_api_fixture_config(tmp_path)
    client = TestClient(create_app())

    response = client.post(
        "/agents/debt/run",
        json={
            "config_path": str(config_path),
            "findings_store_path": str(tmp_path / "findings.json"),
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["agent_name"] == "debt"
    assert body["findings_emitted"] >= 1
    assert body["findings"][0]["evidence"]


def test_post_security_agent_run_calls_existing_agent_service(tmp_path: Path) -> None:
    config_path = _write_security_api_fixture_config(tmp_path)
    client = TestClient(create_app())

    response = client.post(
        "/agents/security/run",
        json={
            "config_path": str(config_path),
            "findings_store_path": str(tmp_path / "findings.json"),
            "use_llm": False,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["agent_name"] == "security"
    assert body["findings_emitted"] >= 1
    assert body["findings"][0]["provenance"] == "deterministic"
    assert body["findings"][0]["verification_status"] == "unverified"


def test_routes_delegate_to_service_methods_without_reimplementing_logic(tmp_path: Path) -> None:
    service = _SpyApiService(tmp_path)
    client = TestClient(create_app(service=service))

    ingest_response = client.post("/ingest", json={"config_path": str(tmp_path / "strata.yml")})
    agent_response = client.post(
        "/agents/debt/run",
        json={
            "config_path": str(tmp_path / "strata.yml"),
            "findings_store_path": str(tmp_path / "findings.json"),
        },
    )
    security_response = client.post(
        "/agents/security/run",
        json={
            "config_path": str(tmp_path / "strata.yml"),
            "findings_store_path": str(tmp_path / "security-findings.json"),
            "use_llm": False,
        },
    )

    assert ingest_response.status_code == 200
    assert agent_response.status_code == 200
    assert security_response.status_code == 200
    assert service.ingest_calls == 1
    assert service.run_agent_calls == 1
    assert service.run_security_agent_calls == 1


class _SpyApiService(ApiService):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(
            graph_store=InMemoryGraphStore(),
            findings_store=LocalFindingStore(tmp_path / "findings.json"),
        )
        self.ingest_calls = 0
        self.run_agent_calls = 0
        self.run_security_agent_calls = 0

    def ingest(self, config_path: Path):  # type: ignore[override]
        self.ingest_calls += 1
        return _fake_ingestion_summary(config_path)

    def run_debt_agent(
        self,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> tuple[Finding, ...]:
        self.run_agent_calls += 1
        return (_sample_finding(),)

    def run_security_agent(
        self,
        *,
        config_path: Path,
        findings_store_path: Path,
        use_llm: bool | None = None,
    ) -> tuple[Finding, ...]:
        self.run_security_agent_calls += 1
        return (_sample_security_finding(),)


def _seeded_service(tmp_path: Path) -> ApiService:
    store = InMemoryGraphStore()
    store.apply_mutations(
        GraphMutationBatch(
            batch_name="seed",
            node_mutations=(
                _node_mutation(
                    "repo:billing-service",
                    "Repository",
                    name="billing-service",
                    path="/workspace/billing-service",
                ),
                _node_mutation(
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                    repository_id="repo:billing-service",
                    path="billing/payment_rules.py",
                ),
            ),
            edge_mutations=(
                _edge_mutation(
                    "CONTAINS",
                    "repo:billing-service",
                    "Repository",
                    "file:billing-service:billing/payment_rules.py",
                    "File",
                ),
            ),
        )
    )
    return ApiService(
        graph_store=store,
        findings_store=LocalFindingStore(tmp_path / "findings.json"),
    )


def _sample_finding() -> Finding:
    file_node = GraphNodeReference(
        node_id="file:billing-service:billing/payment_rules.py",
        node_type="File",
    )
    return Finding.create(
        agent_name="debt",
        title="billing/payment_rules.py is high-risk technical debt",
        severity=Severity.HIGH,
        confidence=0.9,
        affected_nodes=(file_node,),
        summary=(
            "billing/payment_rules.py is high-risk debt because it has high churn, "
            "weak ownership, no nearby tests, and is linked to two recent incidents."
        ),
        evidence=(
            EvidenceItem(
                evidence_type="churn",
                label="Recent churn",
                value="8 commits in 30 days",
                source_node_id=file_node.node_id,
            ),
            EvidenceItem(
                evidence_type="provenance",
                label="Finding provenance",
                value="llm-verified",
                source_data="model=gpt-5-mini;prompt_version=2026-07-security-v1",
            ),
        ),
        recommendations=(
            Recommendation(
                summary="Split payment rules logic",
                action="Extract the retry path and add focused regression tests.",
                priority="high",
            ),
        ),
    )


def _sample_security_finding() -> Finding:
    file_node = GraphNodeReference(
        node_id="file:auth-service:auth/permissions.py",
        node_type="File",
    )
    return Finding.create(
        agent_name="security",
        title="Security review candidate: auth/permissions.py",
        severity=Severity.LOW,
        confidence=0.41,
        affected_nodes=(file_node,),
        summary="The auth permissions file is a deterministic review candidate.",
        evidence=(
            EvidenceItem(
                evidence_type="verification-status",
                label="Verification status",
                value="unverified",
                source_node_id=file_node.node_id,
            ),
        ),
        recommendations=(
            Recommendation(
                summary="Review the candidate",
                action="Inspect the permission flow manually.",
                priority="medium",
            ),
        ),
    )


def _fake_ingestion_summary(config_path: Path):
    from strata.graph.ingestion import IngestionSummary
    from strata.graph.models import GraphStats

    return IngestionSummary(
        config_path=config_path,
        project_name="demo-commerce",
        events_emitted=1,
        nodes_upserted=1,
        edges_upserted=0,
        warnings=(),
        graph_stats=GraphStats(node_count=1, edge_count=0),
    )


def _write_api_fixture_config(tmp_path: Path) -> Path:
    repo_path = tmp_path / "billing-service"
    billing_dir = repo_path / "billing"
    billing_dir.mkdir(parents=True)
    _run_git(repo_path, "init")
    _run_git(repo_path, "config", "user.name", "Local Tester")
    _run_git(repo_path, "config", "user.email", "local@example.com")

    payment_rules = billing_dir / "payment_rules.py"
    payment_rules.write_text(
        "\n".join(
            [
                "def load_rules():",
                "    return [1, 2, 3]",
                "",
                "def apply_rules(amount, retries, gateway, ledger, flags):",
                "    total = amount",
                "    if retries > 3:",
                "        total += 1",
                "    if gateway == 'fallback':",
                "        total += 2",
                "    if ledger == 'stale':",
                "        total += 3",
                "    if flags.get('vip'):",
                "        total += 4",
                "    return total",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    _run_git(repo_path, "add", ".")
    _run_git(
        repo_path,
        "commit",
        "-m",
        "initial payment rules",
        env={
            "GIT_AUTHOR_NAME": "Alice Example",
            "GIT_AUTHOR_EMAIL": "alice@example.com",
            "GIT_COMMITTER_NAME": "Alice Example",
            "GIT_COMMITTER_EMAIL": "alice@example.com",
        },
    )

    payment_rules.write_text(
        payment_rules.read_text(encoding="utf-8") + "\n# tweak\n",
        encoding="utf-8",
    )
    _run_git(repo_path, "add", ".")
    _run_git(
        repo_path,
        "commit",
        "-m",
        "adjust retries",
        env={
            "GIT_AUTHOR_NAME": "Bob Example",
            "GIT_AUTHOR_EMAIL": "bob@example.com",
            "GIT_COMMITTER_NAME": "Bob Example",
            "GIT_COMMITTER_EMAIL": "bob@example.com",
        },
    )

    incident_path = tmp_path / "incidents.json"
    incident_path.write_text(
        """
[
  {
    "incident_id": "INC-901",
    "title": "Billing rules incident",
    "severity": "high",
    "timestamp": "2026-06-28T10:00:00Z",
    "status": "resolved",
    "linked_services": ["billing"],
    "linked_repositories": ["billing-service"],
    "linked_files": ["billing-service:billing/payment_rules.py"],
    "tags": ["payments"],
    "summary": "Retries failed in payment rules."
  },
  {
    "incident_id": "INC-902",
    "title": "Billing rules incident 2",
    "severity": "high",
    "timestamp": "2026-06-29T10:00:00Z",
    "status": "resolved",
    "linked_services": ["billing"],
    "linked_repositories": ["billing-service"],
    "linked_files": ["billing-service:billing/payment_rules.py"],
    "tags": ["payments"],
    "summary": "Queue retries regressed."
  }
]
""".strip(),
        encoding="utf-8",
    )

    config_path = tmp_path / "strata.yml"
    config_path.write_text(
        f"""
system:
  name: demo-commerce

repositories:
  - name: billing-service
    path: {repo_path.as_posix()}
    service: billing

services:
  - id: billing
    name: Billing Service
    owns:
      team: payments

teams:
  - id: payments
    name: Payments Team
    members:
      - alice@example.com
      - bob@example.com

capabilities:
  - id: payments
    name: Payments
    implemented_by:
      - billing

incidents:
  - path: {incident_path.as_posix()}

agents:
  debt:
    enabled: true
    thresholds:
      high_risk: 0.45
      medium_risk: 0.2

extractors:
  git:
    enabled: true
    churn_window_days: 30
    strict_paths: false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return config_path


def _write_security_api_fixture_config(tmp_path: Path) -> Path:
    repo_path = tmp_path / "auth-service"
    auth_dir = repo_path / "auth"
    auth_dir.mkdir(parents=True)
    (auth_dir / "permissions.py").write_text(
        "\n".join(
            [
                "import pickle",
                "",
                "class BasePermission:",
                "    pass",
                "",
                "class PermissionGuard(BasePermission):",
                "    pass",
                "",
                "def load_policy(payload: bytes):",
                "    return pickle.loads(payload)",
                "",
                "def check_permission(payload: bytes):",
                "    return load_policy(payload)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    config_path = tmp_path / "security-strata.yml"
    config_path.write_text(
        f"""
system:
  name: demo-security

repositories:
  - name: auth-service
    path: {repo_path.as_posix()}
    service: auth

services:
  - id: auth
    name: Auth Service
    owns:
      team: identity
    depends_on:
      - vault-auth-secrets

teams:
  - id: identity
    name: Identity Team

capabilities: []
incidents: []

agents:
  debt:
    enabled: true
    thresholds:
      high_risk: 0.75
      medium_risk: 0.5
  security:
    enabled: true
    thresholds:
      high_priority: 0.75
      candidate: 0.45
    llm:
      enabled: false

extractors:
  git:
    enabled: false
""".strip()
        + "\n",
        encoding="utf-8",
    )
    return config_path


def _node_mutation(node_id: str, node_type: str, **properties: str) -> GraphNodeMutation:
    return GraphNodeMutation(
        node=GraphNodeReference(node_id=node_id, node_type=node_type, labels=(node_type,)),
        properties=properties,
    )


def _edge_mutation(
    edge_type: str,
    source_id: str,
    source_type: str,
    target_id: str,
    target_type: str,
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
        )
    )
