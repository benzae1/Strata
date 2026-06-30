"""
Example extractor: emits DeploymentDiscovered events from config.

This is a compilable template. To create a real extractor:
  1. Copy this file to strata/extractors/my_source.py
  2. Rename the class and set a unique `name`
  3. Replace the stub logic with your data-source reads
  4. Export the class from strata/extractors/__init__.py
  5. Register it in IngestionService (strata/graph/ingestion.py) or inject via constructor

See docs/extractors.md for the full guide.
"""

from __future__ import annotations

from strata.core.events import CanonicalEvent
from strata.core.ids import service_id
from strata.extractors.base import ExtractContext


class ExampleDeploymentExtractor:
    """Emit a stub DeploymentDiscovered event for each configured service.

    This is a documentation example, not a production extractor.
    Real implementations would read from a deployment API or log file.
    """

    name = "example-deployment"

    def __init__(self) -> None:
        self._warnings: list[str] = []

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(self._warnings)

    def extract(self, context: ExtractContext) -> list[CanonicalEvent]:
        self._warnings.clear()
        events: list[CanonicalEvent] = []

        for service in context.config.services:
            service_ref = service_id(service.service_id)

            # Emit a node-producing event for the service (already handled by
            # ConfigEventProjector, but shown here to illustrate the pattern).
            events.append(
                CanonicalEvent(
                    event_type="ServiceDiscovered",
                    source_name=self.name,
                    subject_id=service_ref,
                    observed_at=context.observed_at,
                    attributes={"name": service.name},
                )
            )

            # Emit a custom event type.  Add a projector case in
            # ConfigEventProjector._project_nodes to materialise a graph node.
            events.append(
                CanonicalEvent(
                    event_type="DeploymentDiscovered",
                    source_name=self.name,
                    subject_id=f"deployment:{service.service_id}:latest",
                    observed_at=context.observed_at,
                    attributes={
                        "service_id": service_ref,
                        "environment": "production",
                        "status": "healthy",
                    },
                )
            )

        if not context.config.services:
            self._warnings.append("No services found in config; no deployment events emitted.")

        return events
