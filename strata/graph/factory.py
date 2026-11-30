"""Factory for building graph store instances from configuration."""

from __future__ import annotations

import os
from pathlib import Path

from strata.config.models import GraphStoreConfig
from strata.graph.memory import InMemoryGraphStore
from strata.graph.sqlite import SQLiteGraphStore
from strata.graph.store import GraphStore

_DEFAULT_SQLITE_FILENAME = "strata.db"


def build_graph_store(
    config: GraphStoreConfig,
    *,
    config_dir: Path | None = None,
) -> GraphStore:
    """Return a graph store for the given adapter config.

    Environment variables override config file values:
      STRATA_GRAPH_ADAPTER — adapter name (memory|sqlite)
      STRATA_GRAPH_PATH    — path for the sqlite adapter
    """
    adapter = os.environ.get("STRATA_GRAPH_ADAPTER", config.adapter)

    if adapter == "memory":
        return InMemoryGraphStore()

    if adapter == "sqlite":
        env_path = os.environ.get("STRATA_GRAPH_PATH")
        if env_path:
            db_path = Path(env_path)
        elif config.path is not None:
            db_path = config.path
        else:
            db_path = Path(_DEFAULT_SQLITE_FILENAME)

        if config_dir is not None and not db_path.is_absolute():
            db_path = config_dir / db_path

        db_path.parent.mkdir(parents=True, exist_ok=True)
        return SQLiteGraphStore(db_path)

    raise ValueError(f"Unknown graph_store.adapter: '{adapter}'. Must be memory or sqlite.")
