"""Factory helpers for constructing validated LLM clients."""

from __future__ import annotations

from strata.config.models import LLMConfig
from strata.llm.client import LLMClient
from strata.llm.providers import get_provider_class
from strata.llm.providers.anthropic import AnthropicClient
from strata.llm.providers.local import LocalOpenAIClient
from strata.llm.providers.openai import OpenAIClient

_DEFAULT_API_KEY_ENVS: dict[str, str] = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "local": "LOCAL_OPENAI_API_KEY",
}


def build_llm_client(
    config: LLMConfig,
    *,
    injected_client: LLMClient | None = None,
) -> LLMClient | None:
    """Build an LLM client from validated configuration."""

    if injected_client is not None:
        return injected_client
    if not config.enabled:
        return None

    provider_class = get_provider_class(config.provider)
    api_key_env = config.api_key_env or _DEFAULT_API_KEY_ENVS[config.provider]

    if config.provider == "local":
        if provider_class is not LocalOpenAIClient:
            raise RuntimeError("Registered local provider is not LocalOpenAIClient.")
        return provider_class(
            base_url=config.base_url or "",
            api_key_env=api_key_env,
            default_model=config.model,
        )
    if provider_class not in {AnthropicClient, OpenAIClient}:
        raise RuntimeError(f"Unsupported LLM provider class: {provider_class!r}")
    return provider_class(api_key_env=api_key_env, default_model=config.model)
