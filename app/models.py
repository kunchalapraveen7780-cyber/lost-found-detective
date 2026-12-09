"""Validated records, Gemini output, and public API responses."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Location = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
ItemDetail = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ImageType = Literal["image/jpeg", "image/png"]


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


class ItemRecord(BaseModel):
    """Record shared by a lost report and a found submission."""

    id: UUID = Field(default_factory=uuid4)
    description: Description
    location: Location
    occurred_at: AwareDatetime
    received_at: AwareDatetime = Field(default_factory=utc_now)
    image_type: ImageType
    details: IntakeResult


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


class Match(BaseModel):
    """A candidate pairing for a future matching agent."""

    id: UUID = Field(default_factory=uuid4)
    lost_report_id: UUID
    found_item_id: UUID
    score: float = Field(ge=0, le=1)


class VerificationSession(BaseModel):
    """Ownership verification state for a candidate match."""

    id: UUID = Field(default_factory=uuid4)
    match_id: UUID
    status: Literal["pending", "verified", "rejected"] = "pending"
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
