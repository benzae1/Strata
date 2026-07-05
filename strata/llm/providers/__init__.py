"""Provider adapter registry for Strata LLM clients."""

from __future__ import annotations

from strata.llm.providers.anthropic import AnthropicClient
from strata.llm.providers.local import LocalOpenAIClient
from strata.llm.providers.openai import OpenAIClient

ProviderAdapterClass = type[AnthropicClient] | type[OpenAIClient] | type[LocalOpenAIClient]

PROVIDER_REGISTRY: dict[str, ProviderAdapterClass] = {
    "anthropic": AnthropicClient,
    "openai": OpenAIClient,
    "local": LocalOpenAIClient,
}


def get_provider_class(provider_key: str) -> ProviderAdapterClass:
    """Resolve a registered provider adapter class."""

    try:
        return PROVIDER_REGISTRY[provider_key]
    except KeyError as exc:
        supported = ", ".join(sorted(PROVIDER_REGISTRY))
        raise ValueError(
            f"Unknown LLM provider '{provider_key}'. Supported providers: {supported}."
        ) from exc


__all__ = [
    "AnthropicClient",
    "LocalOpenAIClient",
    "OpenAIClient",
    "PROVIDER_REGISTRY",
    "ProviderAdapterClass",
    "get_provider_class",
]
