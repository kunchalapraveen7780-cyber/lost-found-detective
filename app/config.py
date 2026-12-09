"""Settings passed through the environment or a local .env file."""

from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configure Gemini and the local SQLite file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    database_path: Path = Path("data/detective.sqlite3")
    activity_limit: int = Field(default=50, ge=1, le=200)
    match_window_hours: float = Field(default=168, gt=0, le=8760)
    match_distance_km: float = Field(default=5, gt=0, le=500)
    match_top_k: int = Field(default=5, ge=1, le=10)
    match_threshold: float = Field(default=0.7, ge=0, le=1)
    match_similarity_weight: float = Field(default=0.7, ge=0, le=1)
    match_time_weight: float = Field(default=0.15, ge=0, le=1)
    match_distance_weight: float = Field(default=0.15, ge=0, le=1)
    verification_max_attempts: int = Field(default=3, ge=1, le=3)
    verification_rate_limit: int = Field(default=6, ge=1, le=100)
    rate_window_seconds: int = Field(default=60, ge=1, le=3600)
    verification_review_seconds: int = Field(default=90, ge=35, le=600)

    @model_validator(mode="after")
    def nonzero_matching_weights(self) -> "Settings":
        """Require at least one score component to have weight."""
        if not (self.match_similarity_weight + self.match_time_weight + self.match_distance_weight):
            raise ValueError("Matching weights must sum to more than zero.")
        return self
