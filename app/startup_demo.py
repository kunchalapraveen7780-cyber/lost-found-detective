"""Install and read synthetic demo cases without external credentials."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from uuid import NAMESPACE_URL, UUID, uuid5

from app.agents.matching import haversine
from app.agents.privacy import public_copy
from app.db import ItemRepository, SQLiteItemRepository
from app.demo_cases import BASE_TIME, SEEDS, TRUTH
from app.models import FoundItem, IntakeResult, LostReport, Position, Submission


@dataclass(frozen=True)
class SampleMatch:
    """A public projection of a curated synthetic pair."""

    found_id: UUID
    category: str
    description: str
    lost_location: str
    found_location: str
    hours_apart: float
    distance_km: float


def sample_id(key: str) -> UUID:
    """Give a synthetic case the same ID across fresh databases."""
    return uuid5(NAMESPACE_URL, f"lost-found-detective:demo:v1:{key}")


def _samples() -> Iterator[tuple[Submission, bytes, bytes | None]]:
    """Render seed records and tiny photos only when the set needs installation."""
    for spec in SEEDS:
        model = LostReport if spec.kind == "lost" else FoundItem
        timestamp = BASE_TIME + timedelta(hours=spec.hours)
        record = model(
            id=sample_id(spec.key),
            description=spec.description,
            location=spec.location,
            occurred_at=timestamp,
            received_at=timestamp,
            position=Position(latitude=spec.latitude, longitude=spec.longitude),
            image_type="image/png",
            details=IntakeResult(
                category=spec.category, color=None, brand=None, unique_marks=[],
                hidden_details=list(spec.clues), sensitive_regions=[],
            ),
        )
        photo = spec.photo()
        yield record, photo, public_copy(photo, []) if record.kind == "found" else None


def seed_demo(repository: SQLiteItemRepository) -> None:
    """Idempotently populate the database with the synthetic demo collection."""
    repository.seed_samples(sample_id(SEEDS[0].key), _samples())


def sample_matches(repository: ItemRepository) -> list[SampleMatch]:
    """Show only the curated demo pairs, never user-submitted records."""
    matches = []
    records = repository.metadata_many([sample_id(key) for pair in TRUTH.items() for key in pair])
    for lost_key, found_key in TRUTH.items():
        lost = records.get(sample_id(lost_key))
        found = records.get(sample_id(found_key))
        if lost is not None and found is not None and lost.position and found.position:
            matches.append(SampleMatch(
                found_id=found.id,
                category=found.details.category,
                description=found.description,
                lost_location=lost.location,
                found_location=found.location,
                hours_apart=(found.occurred_at - lost.occurred_at) / timedelta(hours=1),
                distance_km=haversine(lost.position, found.position),
            ))
    return matches
