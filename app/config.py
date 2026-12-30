"""Settings, read once from environment variables and the optional .env file."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Database
    database_url: str = "postgresql://postgres:postgres@localhost:5432/solar_assistant"
    db_schema: str = "public"  # tests point this at a throwaway schema

    # Claude (chat and tool calling). Credentials: ANTHROPIC_API_KEY here or in the environment,
    # or an `ant auth login` profile, which the SDK finds by itself.
    anthropic_api_key: SecretStr | None = None
    chat_model: str = "claude-opus-5-5"
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"  # output_config.effort
    # On a safety decline, the API reruns the request on a fallback model it picks
    # (fallbacks="default"). Turn off for a chat_model without server-side fallbacks.
    refusal_fallbacks: bool = True
    max_tokens: int = 16000  # thinking plus the reply, per model call
    agent_max_rounds: int = 6

    # Local embeddings (fastembed, ONNX, no key). The vector size must match db/schema.sql.
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimensions: int = 384
    embedding_cache_dir: str = ".cache/fastembed"  # model files, about 70 MB, gitignored

    # The plant. Everything that names or describes it is here; the code stays generic.
    plant_name: str = "Desert Gardens"
    plant_location: str = "Yulara, Northern Territory, Australia"
    plant_short_location: str = "Yulara NT"
    plant_details: str = (
        "Site 1 of the DKASC Yulara Solar Centre, near Uluru (-25.24, 130.98). Polycrystalline "
        "silicon, fixed-tilt ground mount, commissioned 2016."
    )
    data_source_name: str = "DKA Solar Centre"
    data_source_url: str = "https://dkasolarcentre.com.au/"
    readings_csv: Path = Path("data/readings.csv")  # python -m app.load_data reads this

    # Plant constants
    dc_capacity_kwp: float = 1058.4  # P_STC, kWp
    temp_coeff: float = -0.004  # gamma, per degree C (poly-Si)
    reference_irradiance: float = 1000.0  # G_ref, W/m2
    interval_hours: float = 5 / 60  # one 5-minute sample, in hours
    meter_rollover_kwh: float = 10_000_000.0  # the cumulative meter wraps to 0 here

    # Question scope (inclusive dates)
    scope_start: date = date(2024, 1, 1)
    scope_end: date = date(2025, 8, 31)

    # Web demo (app/web.py). With a password set, every page and API call asks for it.
    demo_password: SecretStr | None = None
    demo_daily_question_limit: int = 200  # questions per day across all visitors
    demo_session_turn_limit: int = 20  # questions per chat before it must be restarted
    demo_max_question_chars: int = 1000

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
