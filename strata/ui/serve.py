"""Helper CLI for starting the Strata UI against a chosen config and findings store."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from strata.api.app import create_app
from strata.api.services import ApiService, build_api_service
from strata.persistence.local_store import LocalFindingStore

DEFAULT_FINDINGS_STORE_PATH = Path(".strata") / "findings.json"


def build_preloaded_service(
    *,
    config_path: Path,
    findings_store_path: Path = DEFAULT_FINDINGS_STORE_PATH,
) -> ApiService:
    """Build an API service preloaded with graph data and an existing findings store."""

    service = build_api_service()
    service.ingest(config_path)
    service.findings_store = LocalFindingStore(findings_store_path)
    return service


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="strata-ui",
        description=(
            "Start the Strata API/UI with graph data preloaded from a config file "
            "and findings loaded from a JSON store."
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the Strata configuration file to ingest before serving.",
    )
    parser.add_argument(
        "--findings-store-path",
        type=Path,
        default=DEFAULT_FINDINGS_STORE_PATH,
        help=(
            "Path to an existing findings JSON file to show in the UI. "
            "Defaults to .strata/findings.json."
        ),
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host interface to bind. Defaults to 127.0.0.1.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Port to bind. Defaults to 8765.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Run the preloaded Strata API/UI server."""

    parser = _build_parser()
    args = parser.parse_args(argv)

    service = build_preloaded_service(
        config_path=args.config,
        findings_store_path=args.findings_store_path,
    )
    app = create_app(service=service)
    uvicorn.run(app, host=args.host, port=args.port)
