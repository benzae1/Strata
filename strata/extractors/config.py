"""Extractor that emits canonical events from validated Strata config."""

from __future__ import annotations

from strata.core.events import CanonicalEvent
from strata.core.ids import capability_id, engineer_id, repo_id, service_id, team_id
from strata.extractors.base import ExtractContext


class ConfigExtractor:
    """Emit canonical events from validated configuration data."""

    name = "config"

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        events: list[CanonicalEvent] = []
        seen: set[tuple[str, str, tuple[tuple[str, str], ...]]] = set()

        def append_event(event_type: str, subject_id: str, **attributes: str) -> None:
            normalized_attributes = dict(sorted(attributes.items()))
            event_key = (event_type, subject_id, tuple(normalized_attributes.items()))
            if event_key in seen:
                return
            seen.add(event_key)
            events.append(
                CanonicalEvent(
                    event_type=event_type,
                    source_name=context.source_name,
                    subject_id=subject_id,
                    observed_at=context.observed_at,
                    attributes=normalized_attributes,
                )
            )

        for team in context.config.teams:
            team_ref = team_id(team.team_id)
            append_event("TeamDiscovered", team_ref, name=team.name)
            for member in team.members:
                engineer_ref = engineer_id(member)
                append_event("EngineerDiscovered", engineer_ref, email=member)
                append_event(
                    "EngineerAssignedToTeam",
                    engineer_ref,
                    team_id=team_ref,
                )

        for service in context.config.services:
            service_ref = service_id(service.service_id)
            append_event("ServiceDiscovered", service_ref, name=service.name)
            append_event(
                "TeamOwnsService",
                service_ref,
                team_id=team_id(service.owns.team),
            )
            for dependency in service.depends_on:
                append_event(
                    "ServiceDependsOnResource",
                    service_ref,
                    dependency_id=f"resource:{dependency}",
                )

        for capability in context.config.capabilities:
            capability_ref = capability_id(capability.capability_id)
            append_event("CapabilityDiscovered", capability_ref, name=capability.name)
            for declared_service in capability.implemented_by:
                append_event(
                    "ServiceImplementsCapability",
                    service_id(declared_service),
                    capability_id=capability_ref,
                )

        for repository in context.config.repositories:
            repository_ref = repo_id(repository.name)
            append_event(
                "RepositoryDiscovered",
                repository_ref,
                name=repository.name,
                path=repository.path.as_posix(),
            )
            append_event(
                "RepositoryMappedToService",
                repository_ref,
                service_id=service_id(repository.service),
            )

        return events
