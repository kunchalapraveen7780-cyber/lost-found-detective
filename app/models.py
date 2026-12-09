"""Validated records, Gemini output, and public API responses."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Location = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
ItemDetail = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ImageType = Literal["image/jpeg", "image/png"]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Longitude = Annotated[float, Field(ge=-180, le=180)]
UnitScore = Annotated[float, Field(ge=0, le=1)]


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class PublicItemDetails(BaseModel):
    """Item attributes that can be included in an intake receipt."""

    model_config = ConfigDict(extra="forbid")

    category: ItemDetail
    color: ItemDetail | None
    brand: ItemDetail | None
    unique_marks: list[ItemDetail] = Field(max_length=10)


class IntakeResult(PublicItemDetails):
    """Structured Gemini output with private ownership clues."""

    hidden_details: list[ItemDetail] = Field(max_length=10)
    sensitive_regions: list[SensitiveRegion] | None = Field(default=None, max_length=50)

    def public_details(self) -> PublicItemDetails:
        """Suppress public fields that duplicate known private clues."""
        private = {_normalize_clue(detail) for detail in self.hidden_details} - {""}

        def safe(value: str | None) -> str | None:
            if value is None or any(clue in _normalize_clue(value) for clue in private):
                return None
            return value

        return PublicItemDetails(
            category=safe(self.category) or "unknown",
            color=safe(self.color),
            brand=safe(self.brand),
            unique_marks=[mark for mark in self.unique_marks if safe(mark) is not None],
        )


def _normalize_clue(value: str) -> str:
    """Compare clue text regardless of punctuation and case."""
    return "".join(character for character in value.casefold() if character.isalnum())


class SensitiveRegion(BaseModel):
    """A normalized rectangle in the image's displayed orientation."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["face", "id_number", "name", "card_number", "phone_number", "ownership_clue"]
    left: float = Field(ge=0, le=1)
    top: float = Field(ge=0, le=1)
    right: float = Field(ge=0, le=1)
    bottom: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def ordered_edges(self) -> SensitiveRegion:
        """Reject empty or inverted regions."""
        if self.left >= self.right or self.top >= self.bottom:
            raise ValueError("Region edges must enclose an area.")
        return self


class ItemRecord(BaseModel):
    """Record shared by a lost report and a found submission."""

    id: UUID = Field(default_factory=uuid4)
    description: Description
    location: Location
    occurred_at: AwareDatetime
    received_at: AwareDatetime = Field(default_factory=utc_now)
    image_type: ImageType
    details: IntakeResult
    owner_id: UUID | None = None
    position: Position | None = None


class Position(BaseModel):
    """Geographic coordinates used for distance filtering."""

    latitude: Latitude
    longitude: Longitude


class LostReport(ItemRecord):
    """An owner's upload about a lost item."""

    kind: Literal["lost"] = "lost"


class FoundItem(ItemRecord):
    """A finder's upload about a recovered item."""

    kind: Literal["found"] = "found"


Submission = Annotated[LostReport | FoundItem, Field(discriminator="kind")]


class IntakeReceipt(BaseModel):
    """Confirmation sent after saving the intake record."""

    id: UUID
    kind: Literal["lost", "found"]
    received_at: AwareDatetime
    details: PublicItemDetails
    identity: Identity | None = None
    analysis: Literal["full", "description-only"] = "full"


class Identity(BaseModel):
    """A newly issued bearer credential, returned only once."""

    user_id: UUID
    token: str


class Match(BaseModel):
    """A saved candidate pairing with an explainable score."""

    id: UUID = Field(default_factory=uuid4)
    lost_report_id: UUID
    found_item_id: UUID
    score: UnitScore
    breakdown: MatchBreakdown | None = None
    explanation: str = ""


class MatchBreakdown(BaseModel):
    """Public inputs used to compute the final score."""

    similarity: UnitScore
    time: UnitScore
    distance: UnitScore
    hours_apart: float = Field(ge=0)
    distance_km: float = Field(ge=0)


class MatchView(Match):
    """Match details restricted to the lost report's owner."""

    lost_position: Position
    found_position: Position


class VerificationSession(BaseModel):
    """Ownership verification state for a candidate match."""

    id: UUID = Field(default_factory=uuid4)
    match_id: UUID
    claimant_id: UUID | None = None
    status: Literal["pending", "verified", "rejected", "locked"] = "pending"
    created_at: AwareDatetime = Field(default_factory=utc_now)


class AgentRun(BaseModel):
    """Public activity metadata for a workflow step."""

    agent: str
    item_id: UUID
    status: Literal["completed", "failed", "skipped"]
    input_summary: str
    output_summary: str
    duration_ms: int = Field(ge=0)
    timestamp: AwareDatetime = Field(default_factory=utc_now)
