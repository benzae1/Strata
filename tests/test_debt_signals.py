"""Unit tests for pure debt-signal scoring functions."""

from __future__ import annotations

import pytest

from strata.agents import (
    ChurnSignalInput,
    ComplexitySignalInput,
    DebtSignalSet,
    IncidentSignalInput,
    OwnershipSignalInput,
    SignalScore,
    SystemImportanceSignalInput,
    TestGapSignalInput,
    calculate_churn_score,
    calculate_complexity_score,
    calculate_incident_correlation_score,
    calculate_ownership_risk_score,
    calculate_system_importance_score,
    calculate_test_gap_score,
    calculate_weighted_debt_score,
)
from strata.config import DebtWeightsConfig


def test_complexity_score_is_normalized_and_uses_available_inputs() -> None:
    score = calculate_complexity_score(
        ComplexitySignalInput(
            cyclomatic_complexity=10.0,
            cognitive_complexity=15.0,
            line_count=250,
        )
    )

    assert score.score == pytest.approx(0.5)
    assert score.is_missing is False
    assert score.missing_fields == ()


def test_churn_score_normalizes_commit_rate_over_time() -> None:
    score = calculate_churn_score(
        ChurnSignalInput(
            commit_count=6,
            window_days=30,
        )
    )

    assert score.score == pytest.approx(0.5)
    assert score.is_missing is False


def test_ownership_risk_score_combines_share_and_contributor_spread() -> None:
    score = calculate_ownership_risk_score(
        OwnershipSignalInput(
            contributor_count=4,
            primary_owner_share=0.25,
        )
    )

    assert score.score == pytest.approx((0.75 + 0.5) / 2.0)
    assert score.is_missing is False


def test_test_gap_score_penalizes_missing_tests_and_low_coverage() -> None:
    score = calculate_test_gap_score(
        TestGapSignalInput(
            direct_test_count=0,
            nearby_test_count=1,
            coverage_ratio=0.2,
        )
    )

    assert score.score == pytest.approx((1.0 + 0.8 + 0.8) / 3.0)
    assert score.is_missing is False


def test_incident_correlation_score_combines_total_and_recent_incidents() -> None:
    score = calculate_incident_correlation_score(
        IncidentSignalInput(
            incident_count=2,
            recent_incident_count=1,
        )
    )

    assert score.score == pytest.approx(((2.0 / 5.0) + (1.0 / 3.0)) / 2.0)
    assert score.is_missing is False


def test_system_importance_score_combines_service_capability_and_criticality() -> None:
    score = calculate_system_importance_score(
        SystemImportanceSignalInput(
            dependent_service_count=3,
            capability_count=1,
            is_critical_path=True,
        )
    )

    assert score.score == pytest.approx(((3.0 / 6.0) + (1.0 / 3.0) + 1.0) / 3.0)
    assert score.is_missing is False


def test_missing_data_behavior_is_explicit_and_predictable() -> None:
    complexity = calculate_complexity_score(ComplexitySignalInput())
    churn = calculate_churn_score(ChurnSignalInput(commit_count=None, window_days=30))
    test_gap = calculate_test_gap_score(TestGapSignalInput(coverage_ratio=0.5))

    assert complexity.score == 0.0
    assert complexity.is_missing is True
    assert complexity.missing_fields == (
        "cognitive_complexity",
        "cyclomatic_complexity",
        "line_count",
    )
    assert churn.score == 0.0
    assert churn.is_missing is True
    assert churn.missing_fields == ("commit_count",)
    assert test_gap.score == pytest.approx(0.5)
    assert test_gap.is_missing is False
    assert test_gap.missing_fields == ("direct_test_count", "nearby_test_count")


def test_weighted_score_uses_default_formula_and_stays_normalized() -> None:
    signals = DebtSignalSet(
        complexity=SignalScore(score=0.8),
        churn=SignalScore(score=0.4),
        ownership_risk=SignalScore(score=0.5),
        test_gap=SignalScore(score=0.6),
        incident=SignalScore(score=0.2),
        system_importance=SignalScore(score=0.9),
    )

    weighted = calculate_weighted_debt_score(signals)

    assert weighted.score == pytest.approx(
        (0.25 * 0.8) + (0.25 * 0.4) + (0.20 * 0.5) + (0.15 * 0.6) + (0.15 * 0.2)
    )
    assert weighted.ignored_signals == ("system_importance",)


def test_weighted_score_accepts_configurable_weights() -> None:
    signals = DebtSignalSet(
        complexity=SignalScore(score=1.0),
        churn=SignalScore(score=0.0),
        ownership_risk=SignalScore(score=0.0),
        test_gap=SignalScore(score=0.0),
        incident=SignalScore(score=0.0),
        system_importance=SignalScore(score=0.5),
    )
    weights = DebtWeightsConfig(
        complexity=1.0,
        churn=0.0,
        ownership_risk=0.0,
        test_gap=0.0,
        incident=0.0,
    )

    weighted = calculate_weighted_debt_score(signals, weights=weights)

    assert weighted.score == 1.0
    assert weighted.component_scores["system_importance"] == 0.5


def test_weighted_score_marks_missing_signals_without_failing() -> None:
    signals = DebtSignalSet(
        complexity=SignalScore(score=0.0, is_missing=True, missing_fields=("line_count",)),
        churn=SignalScore(score=0.3),
        ownership_risk=SignalScore(score=0.2),
        test_gap=SignalScore(score=0.1),
        incident=SignalScore(score=0.0, is_missing=True, missing_fields=("incident_count",)),
        system_importance=SignalScore(score=0.7),
    )

    weighted = calculate_weighted_debt_score(signals)

    assert weighted.score == pytest.approx(
        ((0.25 * 0.3) + (0.20 * 0.2) + (0.15 * 0.1)) / (0.25 + 0.20 + 0.15)
    )
    assert weighted.missing_signals == ("complexity", "incident")


def test_invalid_signal_inputs_are_rejected() -> None:
    with pytest.raises(ValueError, match="window_days must be greater than zero"):
        calculate_churn_score(ChurnSignalInput(commit_count=1, window_days=0))

    with pytest.raises(ValueError, match="must be between 0.0 and 1.0"):
        calculate_ownership_risk_score(
            OwnershipSignalInput(contributor_count=2, primary_owner_share=1.2)
        )
