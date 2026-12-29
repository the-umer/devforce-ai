"""Settings, read from environment variables (and a local .env in development)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE = "change-me"

# (main model, small model) for MODEL_ settings that are not given.
_DEFAULT_MODELS = {
    "anthropic": ("claude-opus-5-6", "claude-haiku-5-5"),
    "google": ("gemini-helium", "gemini-3.5-flash-lite"),
    "openrouter": ("anthropic/claude-opus-5.6", "anthropic/claude-haiku-5.5"),
    "nvidia": ("nvidia/nemotron-3-ultra-550b-a55b", "nvidia/nemotron-3.5-lightning-30b-a3b"),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    environment: Literal["development", "test", "production"] = "development"

    database_url: str = "postgresql+psycopg://devforce:devforce@localhost:5432/devforce"
    redis_url: str = ""
    qdrant_url: str = ""
    workspace_root: Path = Path("./data/workspaces")
    import_root: Path = Path("./data/imports")

    # Sign-in
    jwt_secret: SecretStr = SecretStr(_INSECURE)
    session_hours: int = 12
    allow_registration: bool = False
    cookie_secure: bool = False
    login_attempts_per_minute: int = 10

    # Sandbox runner
    runner_url: str = "http://localhost:8090"
    runner_token: SecretStr = SecretStr(_INSECURE)

    # Models. Each kind of work has its own setting: "<provider>:<model id>".
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("gemini_api_key", "google_api_key")
    )
    openrouter_api_key: SecretStr | None = None
    nvidia_api_key: SecretStr | None = None
    # Whose default models are used. Left out, it is the first of these that has a key.
    model_provider: Literal["anthropic", "google", "openrouter", "nvidia"] | None = None
    model_planning: str = ""
    model_coding: str = ""
    model_review: str = ""
    model_debugging: str = ""
    model_summary: str = ""
    model_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    model_max_output_tokens: int = 32000
    scripted_scenario: Path | None = None

    # Limits
    project_budget_usd: float = 10.0
    task_max_attempts: int = 3
    project_max_parallel_tasks: int = 3
    agent_max_steps: int = 60
    worker_threads: int = 4
    task_lease_seconds: int = 90

    # GitHub
    github_token: SecretStr | None = None
    github_api_url: str = "https://api.github.com"

    # Monitoring
    log_level: str = "INFO"
    log_json: bool = True
    otel_exporter_otlp_endpoint: str = ""
    langsmith_tracing: bool = Field(default=False)

    @model_validator(mode="after")
    def _choose_models(self) -> Settings:
        with_key = [p for p in _DEFAULT_MODELS if getattr(self, f"{p}_api_key")]
        provider = self.model_provider or (with_key or ["anthropic"])[0]
        main, small = _DEFAULT_MODELS[provider]
        for kind in ("planning", "coding", "review", "debugging", "summary"):
            if not getattr(self, f"model_{kind}"):
                setattr(self, f"model_{kind}", f"{provider}:{small if kind == 'summary' else main}")
        return self

    @model_validator(mode="after")
    def _no_default_secrets_in_production(self) -> Settings:
        if self.environment == "production":
            for name in ("jwt_secret", "runner_token"):
                value = getattr(self, name).get_secret_value()
                if value == _INSECURE or len(value) < 32:
                    raise ValueError(f"{name.upper()} must be a random value of 32+ characters in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
