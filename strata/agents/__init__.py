"""Analysis agents and scoring helpers for Strata."""

from strata.agents.debt import OwnershipWeightedDebtAgent
from strata.agents.debt_signals import (
    ChurnSignalInput,
    ComplexitySignalInput,
    DebtSignalSet,
    IncidentSignalInput,
    OwnershipSignalInput,
    SignalScore,
    SystemImportanceSignalInput,
    TestGapSignalInput,
    WeightedDebtScore,
    calculate_churn_score,
    calculate_complexity_score,
    calculate_incident_correlation_score,
    calculate_ownership_risk_score,
    calculate_system_importance_score,
    calculate_test_gap_score,
    calculate_weighted_debt_score,
)
from strata.agents.hybrid import (
    HybridAgent,
    cap_confidence,
    enforce_grounding,
    llm_finding_id,
    provenance_evidence,
)

__all__ = [
    "ChurnSignalInput",
    "ComplexitySignalInput",
    "DebtSignalSet",
    "HybridAgent",
    "IncidentSignalInput",
    "OwnershipSignalInput",
    "OwnershipWeightedDebtAgent",
    "SignalScore",
    "SystemImportanceSignalInput",
    "TestGapSignalInput",
    "WeightedDebtScore",
    "calculate_churn_score",
    "calculate_complexity_score",
    "calculate_incident_correlation_score",
    "calculate_ownership_risk_score",
    "calculate_system_importance_score",
    "calculate_test_gap_score",
    "calculate_weighted_debt_score",
    "cap_confidence",
    "enforce_grounding",
    "llm_finding_id",
    "provenance_evidence",
]
