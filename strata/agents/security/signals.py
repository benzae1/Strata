"""Pure scoring helpers for deterministic security candidate generation."""

from __future__ import annotations

from dataclasses import dataclass, field

from strata.config.models import SecurityWeightsConfig
from strata.core._validation import require_probability


@dataclass(frozen=True, slots=True)
class SignalScore:
    """A normalized security signal score with explicit missing-data metadata."""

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
class SecuritySignalSet:
    """Normalized security signal scores for transparent aggregation."""

    sensitive_dependency: SignalScore
    call_path: SignalScore
    risky_change_surface: SignalScore
    unsafe_import: SignalScore
    risky_inheritance: SignalScore


@dataclass(frozen=True, slots=True)
class WeightedSecurityScore:
    """Weighted security candidate score plus structured component metadata."""

    score: float
    component_scores: dict[str, float]
    missing_signals: tuple[str, ...] = field(default_factory=tuple)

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


def calculate_weighted_security_score(
    signals: SecuritySignalSet,
    *,
    weights: SecurityWeightsConfig | None = None,
) -> WeightedSecurityScore:
    """Return the transparent weighted score from normalized security signals."""

    resolved_weights = weights or SecurityWeightsConfig()
    weighted_components = {
        "sensitive_dependency": (
            signals.sensitive_dependency,
            resolved_weights.sensitive_dependency,
        ),
        "call_path": (signals.call_path, resolved_weights.call_path),
        "risky_change_surface": (
            signals.risky_change_surface,
            resolved_weights.risky_change_surface,
        ),
        "unsafe_import": (signals.unsafe_import, resolved_weights.unsafe_import),
        "risky_inheritance": (
            signals.risky_inheritance,
            resolved_weights.risky_inheritance,
        ),
    }
    total_weight = sum(weight for _, weight in weighted_components.values())
    if total_weight <= 0.0:
        raise ValueError("At least one security weight must be greater than zero.")

    weighted_sum = sum(
        signal.score * weight for signal, weight in weighted_components.values()
    )
    return WeightedSecurityScore(
        score=min(weighted_sum / total_weight, 1.0),
        component_scores={
            name: signal.score for name, (signal, _) in weighted_components.items()
        },
        missing_signals=tuple(
            name for name, (signal, _) in weighted_components.items() if signal.is_missing
        ),
    )
