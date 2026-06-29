"""Unit tests for deterministic core ID helpers."""

from strata.core.ids import (
    capability_id,
    class_id,
    commit_id,
    engineer_id,
    file_id,
    finding_id,
    function_id,
    incident_id,
    module_id,
    repo_id,
    service_id,
    stable_hash,
    team_id,
)


def test_repo_id_normalizes_whitespace_and_case() -> None:
    assert repo_id("  Billing Service  ") == "repo:billing-service"


def test_file_id_normalizes_slashes_and_case() -> None:
    assert (
        file_id("Billing Service", r"Src\Payments\Rules.py")
        == "file:billing-service:src/payments/rules.py"
    )


def test_module_id_normalizes_redundant_path_markers() -> None:
    assert module_id("Billing Service", "./src//payments") == "module:billing-service:src/payments"


def test_function_id_normalizes_qualified_names() -> None:
    assert (
        function_id("Billing Service", "src/rules.py", "Payments.Apply Rule")
        == "function:billing-service:src/rules.py:payments.apply-rule"
    )


def test_class_id_normalizes_path_and_symbol_name() -> None:
    assert (
        class_id("Billing Service", r"src\Rules.py", "Payments.Rule Engine")
        == "class:billing-service:src/rules.py:payments.rule-engine"
    )


def test_service_id_normalizes_tokens() -> None:
    assert service_id(" Payments API ") == "service:payments-api"


def test_team_id_normalizes_tokens() -> None:
    assert team_id(" Core Platform ") == "team:core-platform"


def test_engineer_id_normalizes_email() -> None:
    assert (
        engineer_id("  Alice.Example+OnCall@Example.COM  ")
        == "engineer:alice.example+oncall@example.com"
    )


def test_commit_id_normalizes_repo_and_sha() -> None:
    assert commit_id("Billing Service", " AbCd1234 ") == "commit:billing-service:abcd1234"


def test_incident_id_normalizes_tokens() -> None:
    assert incident_id(" SEV 1 - Payments ") == "incident:sev-1-payments"


def test_capability_id_normalizes_tokens() -> None:
    assert capability_id(" Invoice Management ") == "capability:invoice-management"


def test_stable_hash_is_deterministic_for_equivalent_inputs() -> None:
    assert stable_hash([" Payments API ", "Critical Path"]) == stable_hash(
        ["payments-api", "critical path"]
    )


def test_finding_id_is_deterministic_for_equivalent_inputs() -> None:
    assert finding_id("Debt", [" Payment Rules ", "High Churn "]) == finding_id(
        " debt ",
        ["payment-rules", "high churn"],
    )
