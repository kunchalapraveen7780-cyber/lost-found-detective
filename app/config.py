"""Settings passed through the environment or a local .env file."""

from os import getenv
from pathlib import Path
from typing import Annotated
from uuid import UUID

from pydantic import Field, SecretStr, StringConstraints, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Mailbox = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")]
PickupPoint = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
DEFAULT_MAX_IMAGE_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_IMAGE_PIXELS = 20_000_000


def default_database_path() -> Path:
    """Keep Vercel's SQLite database in the function's writable directory."""
    if getenv("VERCEL") == "1":
        return Path("/tmp/lost-found-detective/detective.sqlite3")
    return Path("data/detective.sqlite3")


class Settings(BaseSettings):
    """Configure Gemini and the local SQLite file."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True,
        hide_input_in_errors=True,
    )

    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_timeout_ms: int = Field(default=30_000, ge=1_000, le=90_000)
    database_path: Path = Field(default_factory=default_database_path)
    turso_database_url: str | None = Field(default=None, pattern=r"^libsql://[A-Za-z0-9.-]+/?$")
    turso_auth_token: SecretStr | None = None
    uploads_path: Path | None = None
    seed_on_start: bool = True
    activity_limit: int = Field(default=50, ge=1, le=200)
    max_image_bytes: int = Field(default=DEFAULT_MAX_IMAGE_BYTES, ge=1024, le=DEFAULT_MAX_IMAGE_BYTES)
    max_image_pixels: int = Field(default=DEFAULT_MAX_IMAGE_PIXELS, ge=1, le=DEFAULT_MAX_IMAGE_PIXELS)
    multipart_overhead_bytes: int = Field(default=64 * 1024, ge=16 * 1024, le=256 * 1024)
    submission_rate_limit: int = Field(default=30, ge=1, le=200)
    identity_rate_limit: int = Field(default=30, ge=1, le=200)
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
    pickup_points: list[PickupPoint] = Field(
        default_factory=lambda: ["Campus security desk", "Central library help desk"], min_length=1, max_length=20
    )
    pickup_lead_minutes: int = Field(default=30, ge=1, le=1440)
    pickup_slot_minutes: int = Field(default=15, ge=5, le=120)
    pickup_search_slots: int = Field(default=96, ge=1, le=500)
    handover_otp_secret: SecretStr | None = Field(default=None, min_length=32)
    handover_otp_minutes: int = Field(default=30, ge=1, le=1440)
    handover_otp_attempts: int = Field(default=5, ge=1, le=10)
    handover_rate_limit: int = Field(default=10, ge=1, le=100)
    notification_limit: int = Field(default=50, ge=1, le=200)
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: Mailbox | None = None
    smtp_password: SecretStr | None = None
    smtp_recipients: dict[UUID, Mailbox] = Field(default_factory=dict)
    maps_browser_key: SecretStr | None = None
    maps_map_id: str = "DEMO_MAP_ID"
    maps_center_latitude: float = Field(default=13.0827, ge=-90, le=90)
    maps_center_longitude: float = Field(default=80.2707, ge=-180, le=180)
    report_list_limit: int = Field(default=100, ge=1, le=500)

    @model_validator(mode="after")
    def nonzero_matching_weights(self) -> "Settings":
        """Require at least one score component to have weight."""
        if bool(self.turso_database_url) != bool(self.turso_auth_token):
            raise ValueError("Configure both Turso settings together.")
        if self.turso_database_url and not self.handover_otp_secret:
            raise ValueError("Shared storage requires a stable HANDOVER_OTP_SECRET.")
        if not (self.match_similarity_weight + self.match_time_weight + self.match_distance_weight):
            raise ValueError("Matching weights must sum to more than zero.")
        if self.verification_review_seconds * 1000 <= self.gemini_timeout_ms:
            raise ValueError("Review lease must exceed the Gemini timeout.")
        return self
