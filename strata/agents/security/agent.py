"""Deterministic security candidate generation and LLM verification."""

from __future__ import annotations

from strata.agents.hybrid import HybridAgent
from strata.agents.security.candidates import (
    _evaluate_file_candidate,
    _SecurityCandidateRecord,
)
from strata.agents.security.code_findings import build_code_findings
from strata.agents.security.context import _GraphSecurityContext
from strata.agents.security.verification import (
    SecurityCandidateDismissal,
    _verify_candidate,
)
from strata.agents.security.verification import (
    _allowed_node_ids as _allowed_node_ids,
)
from strata.agents.security.verification import (
    _apply_verification_payload as _apply_verification_payload,
)
from strata.agents.security.verification import (
    _build_verification_request as _build_verification_request,
)
from strata.agents.security.verification import (
    _collect_source_slices as _collect_source_slices,
)
from strata.agents.security.verification import (
    _reasoning_within_source_slices as _reasoning_within_source_slices,
)
from strata.agents.security.verification import (
    _validate_verification_payload as _validate_verification_payload,
)
from strata.agents.security.verification import (
    _VerificationPayload as _VerificationPayload,
)
from strata.agents.security.verification import (
    _VerificationReasoning as _VerificationReasoning,
)
from strata.agents.security.verification import (
    _VerificationResult as _VerificationResult,
)
from strata.config.models import StrataConfig
from strata.core.findings import Finding
from strata.diagnostics.models import Diagnostic, DiagnosticSeverity
from strata.graph.store import GraphStore
from strata.llm.client import LLMClient
from strata.llm.source import SourceLocator


class DeterministicSecurityCandidateAgent(HybridAgent):
    """Surface low-confidence candidates, then optionally verify them with an LLM."""

    name = "security"

    def __init__(
        self,
        *,
        llm: LLMClient | None = None,
        source_locator: SourceLocator | None = None,
    ) -> None:
        super().__init__(llm=llm)
        self._source_locator = source_locator
        self._last_dismissals: tuple[SecurityCandidateDismissal, ...] = ()

    @property
    def last_dismissals(self) -> tuple[SecurityCandidateDismissal, ...]:
        """Return the dismissals recorded during the most recent verified run."""

        return self._last_dismissals

    def analyze(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        if not config.agents.security.enabled:
            return ()

        context = _GraphSecurityContext.from_store(graph_store)
        code_findings = build_code_findings(context)
        candidates: list[_SecurityCandidateRecord] = []
        file_nodes = sorted(
            graph_store.list_nodes(node_type="File"), key=lambda node: node.node_id
        )

        for file_node in file_nodes:
            record = _evaluate_file_candidate(
                file_node=file_node, context=context, config=config)
            if record is not None:
                candidates.append(record)

        candidates.sort(
            key=lambda record: (
                -record.score,
                record.finding.finding_id,
            )
        )
        # Code matches come first so LLM verification spends its budget on them.
        return code_findings + tuple(record.finding for record in candidates)

    def run(
        self,
        *,
        graph_store: GraphStore,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        deterministic = self.analyze(graph_store=graph_store, config=config)
        self._diagnostics.clear()
        self._last_dismissals = ()
        if self.llm is None or not self._agent_llm_config(config).enabled:
            return deterministic
        return self.generate(
            graph_store=graph_store,
            deterministic=deterministic,
            llm=self.llm,
            config=config,
        )

    def generate(
        self,
        *,
        graph_store: GraphStore,
        deterministic: tuple[Finding, ...],
        llm: LLMClient,
        config: StrataConfig,
    ) -> tuple[Finding, ...]:
        llm_config = config.llm
        if not llm_config.enabled or llm_config.model is None or llm_config.prompt_version is None:
            return deterministic

        agent_llm = config.agents.security.llm
        if not deterministic:
            return ()

        locator = self._source_locator or SourceLocator(config)
        model_id = agent_llm.model or llm_config.model
        verification_cap = min(agent_llm.max_findings, len(deterministic))
        retained: list[Finding] = []
        dismissals: list[SecurityCandidateDismissal] = []

        for index, candidate in enumerate(deterministic):
            if index >= verification_cap:
                retained.append(candidate)
                continue

            try:
                verified = _verify_candidate(
                    candidate,
                    graph_store=graph_store,
                    locator=locator,
                    llm=llm,
                    model_id=model_id,
                    max_tokens=llm_config.max_output_tokens,
                    prompt_version=llm_config.prompt_version,
                    confidence_cap=agent_llm.confidence_cap,
                )
            except Exception as exc:
                self.report_llm_failure(f"verification of {candidate.finding_id}", exc)
                retained.append(candidate)
                continue

            if verified.dismissal is not None:
                dismissals.append(verified.dismissal)
                # Dismissed candidates leave the results, so the decision must stay visible.
                self._diagnostics.append(
                    Diagnostic(
                        code="agent.security.llm_dismissed",
                        severity=DiagnosticSeverity.WARNING,
                        component="agent.security",
                        message=f"LLM dismissed '{candidate.title}': {verified.dismissal.reason}",
                        context={"finding_id": candidate.finding_id},
                    )
                )
                continue
            if verified.retained is not None:
                retained.append(verified.retained)
                continue
            retained.append(candidate)

        self._last_dismissals = tuple(dismissals)
        return tuple(retained)
