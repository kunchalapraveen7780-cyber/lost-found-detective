"""Run the submission workflow and record activity without storing evidence."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter
from uuid import UUID

from app.db import ItemRepository
from app.models import AgentRun

SUMMARIES = {
    "intake": ("Validated submission received.", "Item attributes extracted."),
    "privacy": ("Found image queued.", "Public image reviewed."),
    "matching": ("Stored item ready for matching.", "Candidate matching completed."),
    "verification": ("Ownership check requested.", "Ownership check processed."),
    "notification": ("Workflow event received.", "Notification recorded."),
    "handover": ("Handover workflow requested.", "Handover processed."),
}


DEGRADED = {
    "intake": "Intake degraded: photo analysis unavailable, description-only details used.",
}


@dataclass
class StepOutcome:
    """Let a step mark itself degraded with a fixed, evidence-free summary."""

    degraded: bool = False


class Orchestrator:
    """Coordinate intake and the background steps following persistence."""

    def __init__(
        self, repository: ItemRepository, match: Callable[[UUID], None] | None = None
    ) -> None:
        self.repository = repository
        self.match = match

    @contextmanager
    def step(self, agent: str, item_id: UUID) -> Iterator[StepOutcome]:
        """Record a step using fixed summaries regardless of the evidence."""
        started = perf_counter()
        input_summary, output_summary = SUMMARIES[agent]
        status = "failed"
        outcome = StepOutcome()
        try:
            yield outcome
            status = "completed"
            if outcome.degraded:
                output_summary = DEGRADED[agent]
        finally:
            self.repository.record_run(
                AgentRun(
                    agent=agent,
                    item_id=item_id,
                    status=status,
                    input_summary=input_summary,
                    output_summary=output_summary if status == "completed" else "Step could not finish.",
                    duration_ms=round((perf_counter() - started) * 1000),
                )
            )

    def process(self, item_id: UUID) -> None:
        """Run post-intake matching outside the request-response cycle."""
        if self.match is None:
            self.repository.record_run(
                AgentRun(
                    agent="matching",
                    item_id=item_id,
                    status="skipped",
                    input_summary=SUMMARIES["matching"][0],
                    output_summary="Matching agent is unavailable.",
                    duration_ms=0,
                )
            )
            return
        try:
            with self.step("matching", item_id):
                self.match(item_id)
        except Exception:  # noqa: BLE001 - record unexpected background failures without exposing evidence.
            # The failed activity entry is the public diagnostic for background jobs.
            return
