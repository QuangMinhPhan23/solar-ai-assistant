"""Settings, read once from environment variables and the optional .env file."""

from __future__ import annotations

from datetime import date
from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Database
    database_url: str = "postgresql://postgres:postgres@localhost:5432/solar_assistant"
    db_schema: str = "public"  # tests point this at a throwaway schema

    # OpenAI
    openai_api_key: SecretStr | None = None
    chat_model: str = "gpt-5-mini"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536
    max_completion_tokens: int = 8000  # reasoning model: covers reasoning plus the answer
    agent_max_rounds: int = 6

    # System constants (from the assignment spec)
    dc_capacity_kwp: float = 1058.4  # P_STC, kWp
    temp_coeff: float = -0.004  # gamma, per degree C (poly-Si)
    reference_irradiance: float = 1000.0  # G_ref, W/m2
    interval_hours: float = 5 / 60  # one 5-minute sample, in hours
    meter_rollover_kwh: float = 10_000_000.0  # the cumulative meter wraps to 0 here

    # Question scope (inclusive dates)
    scope_start: date = date(2024, 1, 1)
    scope_end: date = date(2025, 8, 31)

    # Langfuse tracing: off unless both keys are set
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "http://localhost:3000"

    @property
    def tracing_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
