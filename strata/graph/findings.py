"""Compatibility import path for the local findings store."""

from strata.core.agents import AgentRunRecord
from strata.persistence.local_store import LocalFindingStore

__all__ = ["AgentRunRecord", "LocalFindingStore"]
