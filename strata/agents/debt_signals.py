"""Pure scoring functions for ownership-weighted technical debt signals."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from strata.config.models import DebtWeightsConfig
from strata.core._validation import require_probability

_MIN_CONCENTRATION_COMMITS = 5
_MAX_CONCENTRATION_RISK = 0.7


@dataclass(frozen=True, slots=True)
class SignalScore:
    """A normalized signal score with explicit missing-data metadata."""

    score: float
    is_missing: bool = False
    missing_fields: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "score",
            require_probability(self.score, field_name="score"),
        )
        object.__setattr__(
            self,
            "missing_fields",
            tuple(sorted(set(self.missing_fields))),
        )


@dataclass(frozen=True, slots=True)
class ComplexitySignalInput:
    """Intermediate inputs for complexity risk scoring."""

    cyclomatic_complexity: float | None = None
    cognitive_complexity: float | None = None
    line_count: int | None = None


@dataclass(frozen=True, slots=True)
class ChurnSignalInput:
    """Intermediate inputs for churn risk scoring."""

    commit_count: int | None = None
    window_days: int | None = None


@dataclass(frozen=True, slots=True)
class OwnershipSignalInput:
    """Intermediate inputs for ownership risk scoring."""

    contributor_count: int | None = None
    primary_owner_share: float | None = None
    commit_count: int | None = None
    owner_commit_share: float | None = None


@dataclass(frozen=True, slots=True)
class TestGapSignalInput:
    """Intermediate inputs for test-gap risk scoring."""

    __test__: ClassVar[bool] = False
    direct_test_count: int | None = None
    nearby_test_count: int | None = None
    coverage_ratio: float | None = None


@dataclass(frozen=True, slots=True)
class IncidentSignalInput:
    """Intermediate inputs for incident-correlation risk scoring."""

    incident_count: int | None = None
    recent_incident_count: int | None = None


@dataclass(frozen=True, slots=True)
class SystemImportanceSignalInput:
    """Intermediate inputs for system-importance scoring."""

    dependent_service_count: int | None = None
    capability_count: int | None = None
    is_critical_path: bool | None = None


@dataclass(frozen=True, slots=True)
class DebtSignalSet:
    """Normalized debt-signal scores available for transparent aggregation."""

    complexity: SignalScore
    churn: SignalScore
    ownership_risk: SignalScore
    test_gap: SignalScore
    incident: SignalScore
    system_importance: SignalScore


@dataclass(frozen=True, slots=True)
class WeightedDebtScore:
    """Weighted debt score plus structured component metadata."""

    score: float
    component_scores: dict[str, float]
    missing_signals: tuple[str, ...] = field(default_factory=tuple)
    ignored_signals: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "score",
            require_probability(self.score, field_name="score"),
        )
        object.__setattr__(
            self,
            "missing_signals",
            tuple(sorted(set(self.missing_signals))),
        )
        object.__setattr__(
            self,
            "ignored_signals",
            tuple(sorted(set(self.ignored_signals))),
        )


def calculate_complexity_score(signal: ComplexitySignalInput) -> SignalScore:
    """Return normalized complexity risk from file-level structural metrics."""

    return _average_available(
        (
            _score_ratio(signal.cyclomatic_complexity, max_value=20.0),
            _score_ratio(signal.cognitive_complexity, max_value=30.0),
            _score_ratio(signal.line_count, max_value=500.0),
        ),
        missing_fields=(
            "cyclomatic_complexity",
            "cognitive_complexity",
            "line_count",
        ),
    )


def calculate_churn_score(signal: ChurnSignalInput) -> SignalScore:
    """Return normalized churn risk from recent change frequency."""

    missing_fields: list[str] = []
    if signal.commit_count is None:
        missing_fields.append("commit_count")
    if signal.window_days is None:
        missing_fields.append("window_days")

    if signal.commit_count is None or signal.window_days is None:
        return SignalScore(score=0.0, is_missing=True, missing_fields=tuple(missing_fields))

    if signal.commit_count < 0:
        raise ValueError("commit_count must be greater than or equal to zero.")
    if signal.window_days <= 0:
        raise ValueError("window_days must be greater than zero.")

    commits_per_30_days = signal.commit_count * (30.0 / float(signal.window_days))
    return SignalScore(score=min(commits_per_30_days / 12.0, 1.0))


def calculate_ownership_risk_score(signal: OwnershipSignalInput) -> SignalScore:
    """Return the worst of three ownership risks.

    Changes spread over many people, dependence on a single person, and changes made
    mostly from outside the declared owning team are separate failure modes, so one
    healthy measure must not average away another.
    """

    ownership_share_component = _score_inverted_probability(signal.primary_owner_share)
    contributor_component = None
    if signal.contributor_count is not None:
        if signal.contributor_count < 0:
            raise ValueError("contributor_count must be greater than or equal to zero.")
        contributor_component = min(signal.contributor_count / 8.0, 1.0)

    spread = _average_available(
        (
            ownership_share_component,
            contributor_component,
        ),
        missing_fields=(
            "primary_owner_share",
            "contributor_count",
        ),
    )
    outsider = _score_inverted_probability(signal.owner_commit_share)
    if spread.is_missing and outsider is None:
        return spread
    return SignalScore(
        score=max(spread.score, _concentration_risk(signal), outsider or 0.0),
        missing_fields=spread.missing_fields,
    )


def _concentration_risk(signal: OwnershipSignalInput) -> float:
    """Score dependence on one person, scaled by how much they changed the file."""

    if signal.primary_owner_share is None:
        return 0.0
    dominance = max(signal.primary_owner_share - 0.75, 0.0) / 0.25
    commits = _MIN_CONCENTRATION_COMMITS if signal.commit_count is None else signal.commit_count
    return _MAX_CONCENTRATION_RISK * dominance * min(commits / _MIN_CONCENTRATION_COMMITS, 1.0)


def calculate_test_gap_score(signal: TestGapSignalInput) -> SignalScore:
    """Return normalized test-gap risk from direct, nearby, and coverage signals."""

    direct_test_component = None
    if signal.direct_test_count is not None:
        if signal.direct_test_count < 0:
            raise ValueError("direct_test_count must be greater than or equal to zero.")
        direct_test_component = 0.0 if signal.direct_test_count > 0 else 1.0

    nearby_test_component = None
    if signal.nearby_test_count is not None:
        if signal.nearby_test_count < 0:
            raise ValueError("nearby_test_count must be greater than or equal to zero.")
        nearby_test_component = 1.0 - min(signal.nearby_test_count / 5.0, 1.0)

    coverage_component = None
    if signal.coverage_ratio is not None:
        coverage_component = _score_inverted_probability(signal.coverage_ratio)

    return _average_available(
        (
            direct_test_component,
            nearby_test_component,
            coverage_component,
        ),
        missing_fields=(
            "direct_test_count",
            "nearby_test_count",
            "coverage_ratio",
        ),
    )


def calculate_incident_correlation_score(signal: IncidentSignalInput) -> SignalScore:
    """Return normalized incident risk from total and recent incident counts."""

    total_component = None
    if signal.incident_count is not None:
        if signal.incident_count < 0:
            raise ValueError("incident_count must be greater than or equal to zero.")
        total_component = min(signal.incident_count / 5.0, 1.0)

    recent_component = None
    if signal.recent_incident_count is not None:
        if signal.recent_incident_count < 0:
            raise ValueError("recent_incident_count must be greater than or equal to zero.")
        recent_component = min(signal.recent_incident_count / 3.0, 1.0)

    return _average_available(
        (
            total_component,
            recent_component,
        ),
        missing_fields=(
            "incident_count",
            "recent_incident_count",
        ),
    )


def calculate_system_importance_score(signal: SystemImportanceSignalInput) -> SignalScore:
    """Return normalized system-importance score from service and capability context."""

    dependency_component = None
    if signal.dependent_service_count is not None:
        if signal.dependent_service_count < 0:
            raise ValueError("dependent_service_count must be greater than or equal to zero.")
        dependency_component = min(signal.dependent_service_count / 6.0, 1.0)

    capability_component = None
    if signal.capability_count is not None:
        if signal.capability_count < 0:
            raise ValueError("capability_count must be greater than or equal to zero.")
        capability_component = min(signal.capability_count / 3.0, 1.0)

    critical_path_component = None
    if signal.is_critical_path is not None:
        critical_path_component = 1.0 if signal.is_critical_path else 0.0

    return _average_available(
        (
            dependency_component,
            capability_component,
            critical_path_component,
        ),
        missing_fields=(
            "dependent_service_count",
            "capability_count",
            "is_critical_path",
        ),
    )


def calculate_weighted_debt_score(
    signals: DebtSignalSet,
    *,
    weights: DebtWeightsConfig | None = None,
) -> WeightedDebtScore:
    """Return the transparent weighted debt score from normalized signal scores.

    ``system_importance`` is calculated separately but intentionally excluded from the
    default aggregate until the debt agent uses it as a ranking or prioritization context.
    Missing signals are left out of the average: unknown is not the same as no risk.
    """

    resolved_weights = weights or DebtWeightsConfig()
    weighted_components = {
        "complexity": (signals.complexity, resolved_weights.complexity),
        "churn": (signals.churn, resolved_weights.churn),
        "ownership_risk": (signals.ownership_risk, resolved_weights.ownership_risk),
        "test_gap": (signals.test_gap, resolved_weights.test_gap),
        "incident": (signals.incident, resolved_weights.incident),
    }
    if sum(weight for _, weight in weighted_components.values()) <= 0.0:
        raise ValueError("At least one debt weight must be greater than zero.")

    available = [
        (signal, weight) for signal, weight in weighted_components.values() if not signal.is_missing
    ]
    total_weight = sum(weight for _, weight in available)
    weighted_sum = sum(signal.score * weight for signal, weight in available)
    return WeightedDebtScore(
        score=min(weighted_sum / total_weight, 1.0) if total_weight > 0.0 else 0.0,
        component_scores={
            "complexity": signals.complexity.score,
            "churn": signals.churn.score,
            "ownership_risk": signals.ownership_risk.score,
            "test_gap": signals.test_gap.score,
            "incident": signals.incident.score,
            "system_importance": signals.system_importance.score,
        },
        missing_signals=tuple(
            name for name, (signal, _) in weighted_components.items() if signal.is_missing
        ),
        ignored_signals=("system_importance",),
    )


def _average_available(
    values: tuple[float | None, ...],
    *,
    missing_fields: tuple[str, ...],
) -> SignalScore:
    available_values = tuple(value for value in values if value is not None)
    if not available_values:
        return SignalScore(score=0.0, is_missing=True, missing_fields=missing_fields)
    missing = tuple(
        field_name
        for field_name, value in zip(missing_fields, values, strict=True)
        if value is None
    )
    return SignalScore(
        score=sum(available_values) / len(available_values),
        is_missing=False,
        missing_fields=missing,
    )


def _score_ratio(value: float | int | None, *, max_value: float) -> float | None:
    if value is None:
        return None
    if value < 0:
        raise ValueError("Signal inputs must be greater than or equal to zero.")
    return min(float(value) / max_value, 1.0)


def _score_inverted_probability(value: float | None) -> float | None:
    if value is None:
        return None
    return 1.0 - require_probability(value, field_name="probability_input")
