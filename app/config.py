"""Settings passed through the environment or a local .env file."""

from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configure Gemini and the local SQLite file."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    database_path: Path = Path("data/detective.sqlite3")
    activity_limit: int = Field(default=50, ge=1, le=200)
