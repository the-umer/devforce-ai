"""Chooses the provider and model for each kind of work."""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from agents.llm.base import LLMProvider, ProviderError
from backend.config import get_settings


class ModelKind(StrEnum):
    PLANNING = "planning"
    CODING = "coding"
    REVIEW = "review"
    DEBUGGING = "debugging"
    SUMMARY = "summary"


def model_ref(kind: ModelKind) -> str:
    settings = get_settings()
    return "scripted:scripted" if settings.scripted_scenario else getattr(settings, f"model_{kind.value}")


@lru_cache
def get_provider(name: str) -> LLMProvider:
    settings = get_settings()
    if name == "scripted" and settings.scripted_scenario:
        from agents.llm.scripted import ScriptedProvider

        return ScriptedProvider(settings.scripted_scenario)
    if name == "anthropic":
        if not settings.anthropic_api_key or not settings.anthropic_api_key.get_secret_value():
            raise ProviderError("ANTHROPIC_API_KEY is not set", retryable=False)
        from agents.llm.anthropic_provider import AnthropicProvider

        return AnthropicProvider(settings.anthropic_api_key.get_secret_value())
    if name == "openai":
        if not settings.openai_api_key or not settings.openai_api_key.get_secret_value():
            raise ProviderError("OPENAI_API_KEY is not set", retryable=False)
        from agents.llm.openai_provider import OpenAIProvider

        return OpenAIProvider(settings.openai_api_key.get_secret_value())
    if name == "google":
        if not settings.google_api_key or not settings.google_api_key.get_secret_value():
            raise ProviderError("GEMINI_API_KEY is not set", retryable=False)
        from agents.llm.google_provider import GoogleProvider

        return GoogleProvider(settings.google_api_key.get_secret_value())
    if name == "openrouter":
        if not settings.openrouter_api_key or not settings.openrouter_api_key.get_secret_value():
            raise ProviderError("OPENROUTER_API_KEY is not set", retryable=False)
        from agents.llm.openrouter_provider import OpenRouterProvider

        return OpenRouterProvider(settings.openrouter_api_key.get_secret_value())
    if name == "nvidia":
        if not settings.nvidia_api_key or not settings.nvidia_api_key.get_secret_value():
            raise ProviderError("NVIDIA_API_KEY is not set", retryable=False)
        from agents.llm.nvidia_provider import NvidiaProvider

        return NvidiaProvider(settings.nvidia_api_key.get_secret_value())
    raise ProviderError(f"unknown model provider '{name}'", retryable=False)


def resolve(kind: ModelKind) -> tuple[LLMProvider, str, str]:
    ref = model_ref(kind)
    provider, _, model = ref.partition(":")
    return get_provider(provider), model, ref
