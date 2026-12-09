"""Reserve pickup slots and atomically resolve a handover and both reports."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from hmac import compare_digest
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel

from app.config import Settings
from app.db import SQLiteItemRepository
from app.models import Match


class Handover(BaseModel):
    """Pickup details shared with the two parties."""

    id: UUID
    match_id: UUID
    lost_id: UUID
    found_id: UUID
    owner_id: UUID
    finder_id: UUID
    pickup_point: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    resolved_at: AwareDatetime | None


class HandoverStore:
    """Perform handover state changes in SQLite transactions."""

    _SELECT = """SELECT id, match_id, lost_id, found_id, owner_id, finder_id,
        pickup_point, starts_at, ends_at, resolved_at FROM handovers"""

    def __init__(self, repository: SQLiteItemRepository) -> None:
        self.repository = repository
        with closing(repository.connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS handovers (
                    id TEXT PRIMARY KEY,
                    match_id TEXT NOT NULL UNIQUE REFERENCES matches(id),
                    lost_id TEXT NOT NULL UNIQUE REFERENCES submissions(id),
                    found_id TEXT NOT NULL UNIQUE REFERENCES submissions(id),
                    owner_id TEXT NOT NULL REFERENCES identities(user_id),
                    finder_id TEXT NOT NULL REFERENCES identities(user_id),
                    pickup_point TEXT NOT NULL,
                    starts_at TEXT NOT NULL,
                    ends_at TEXT NOT NULL,
                    resolved_at TEXT,
                    otp_hash TEXT,
                    otp_expires_at TEXT,
                    otp_attempts INTEGER NOT NULL DEFAULT 0,
                    UNIQUE (pickup_point, starts_at)
                );
                """
            )

    def get(self, handover_id: UUID) -> Handover | None:
        """Retrieve pickup details without selecting any credential digest."""
        with closing(self.repository.connect()) as connection:
            row = connection.execute(self._SELECT + " WHERE id = ?", (str(handover_id),)).fetchone()
        return Handover.model_validate(dict(row)) if row else None

    def for_match(self, match_id: UUID) -> Handover | None:
        """Find an existing pickup for a match."""
        with closing(self.repository.connect()) as connection:
            row = connection.execute(self._SELECT + " WHERE match_id = ?", (str(match_id),)).fetchone()
        return Handover.model_validate(dict(row)) if row else None

    def schedule(self, match: Match, owner: UUID, finder: UUID, first: datetime, settings: Settings) -> Handover | None:
        """Assign the first available venue and slot for the winning claim."""
        with closing(self.repository.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                self._SELECT + " WHERE lost_id = ? OR found_id = ?",
                (str(match.lost_report_id), str(match.found_item_id)),
            ).fetchone()
            if existing is not None:
                handover = Handover.model_validate(dict(existing))
                return handover if handover.match_id == match.id else None
            duration = timedelta(minutes=settings.pickup_slot_minutes)
            for offset in range(settings.pickup_search_slots):
                starts_at = first + offset * duration
                ends_at = starts_at + duration
                for point in settings.pickup_points:
                    handover_id = uuid4()
                    cursor = connection.execute(
                        """INSERT INTO handovers (id, match_id, lost_id, found_id, owner_id, finder_id,
                            pickup_point, starts_at, ends_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(pickup_point, starts_at) DO NOTHING""",
                        (
                            str(handover_id), str(match.id), str(match.lost_report_id),
                            str(match.found_item_id), str(owner), str(finder), point,
                            starts_at.isoformat(), ends_at.isoformat(),
                        ),
                    )
                    if cursor.rowcount == 1:
                        return Handover(
                            id=handover_id, match_id=match.id, lost_id=match.lost_report_id,
                            found_id=match.found_item_id, owner_id=owner, finder_id=finder,
                            pickup_point=point, starts_at=starts_at, ends_at=ends_at, resolved_at=None,
                        )
        return None

    def issue(self, handover_id: UUID, digest: str, expiry: datetime) -> bool:
        """Replace an unredeemed code with a new expiring digest."""
        with closing(self.repository.connect()) as connection, connection:
            cursor = connection.execute(
                """UPDATE handovers SET otp_hash = ?, otp_expires_at = ?, otp_attempts = 0
                WHERE id = ? AND resolved_at IS NULL""",
                (digest, expiry.isoformat(), str(handover_id)),
            )
            return cursor.rowcount == 1

    def confirm(self, handover_id: UUID, digest: str, now: datetime, max_attempts: int) -> bool:
        """Consume a valid code once and resolve both submissions."""
        with closing(self.repository.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT lost_id, found_id, otp_hash, otp_expires_at, otp_attempts, resolved_at
                FROM handovers WHERE id = ?""",
                (str(handover_id),),
            ).fetchone()
            if (
                row is None or row["resolved_at"] or not row["otp_hash"]
                or row["otp_attempts"] >= max_attempts
                or datetime.fromisoformat(row["otp_expires_at"]) <= now
            ):
                return False
            if not compare_digest(row["otp_hash"], digest):
                connection.execute(
                    "UPDATE handovers SET otp_attempts = otp_attempts + 1 WHERE id = ?", (str(handover_id),)
                )
                return False
            connection.execute(
                """UPDATE handovers SET resolved_at = ?, otp_hash = NULL, otp_expires_at = NULL WHERE id = ?""",
                (now.astimezone(UTC).isoformat(), str(handover_id)),
            )
            connection.execute(
                "UPDATE matching_index SET active = 0 WHERE id IN (?, ?)", (row["lost_id"], row["found_id"])
            )
            return True
