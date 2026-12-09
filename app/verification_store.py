"""Store ownership sessions and enforce durable limits across concurrent requests."""

import json
from contextlib import closing
from dataclasses import dataclass
from time import time
from uuid import UUID

from app.db import SQLiteItemRepository


@dataclass(frozen=True)
class Attempt:
    """The reserved attempt number and its expiring lease."""

    number: int
    deadline: float


class VerificationStore:
    """Cache question sets and atomically reserve verification attempts."""

    def __init__(self, repository: SQLiteItemRepository) -> None:
        self.repository = repository
        with closing(repository.connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS verification_sessions (
                    match_id TEXT NOT NULL REFERENCES matches(id),
                    claimant_id TEXT NOT NULL REFERENCES identities(user_id),
                    questions_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    reviewing_until REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (match_id, claimant_id)
                );
                CREATE TABLE IF NOT EXISTS rate_limits (
                    user_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    window_started REAL NOT NULL,
                    count INTEGER NOT NULL,
                    PRIMARY KEY (user_id, action)
                );
                """
            )

    def consume_rate(self, user: UUID | str, action: str, limit: int, window: int) -> bool:
        """Increment a fixed-window counter if space remains."""
        now = time()
        with closing(self.repository.connect()) as connection, connection:
            cursor = connection.execute(
                """INSERT INTO rate_limits (user_id, action, window_started, count) VALUES (?, ?, ?, 1)
                ON CONFLICT(user_id, action) DO UPDATE SET
                    count = CASE WHEN window_started <= ? THEN 1 ELSE count + 1 END,
                    window_started = CASE WHEN window_started <= ? THEN excluded.window_started ELSE window_started END
                WHERE window_started <= ? OR count < ?""",
                (str(user), action, now, now - window, now - window, now - window, limit),
            )
            return cursor.rowcount == 1

    def questions(self, match: UUID, claimant: UUID) -> list[str] | None:
        """Retrieve cached questions without any claimant answers."""
        with closing(self.repository.connect()) as connection:
            row = connection.execute(
                "SELECT questions_json FROM verification_sessions WHERE match_id = ? AND claimant_id = ?",
                (str(match), str(claimant)),
            ).fetchone()
        return json.loads(row["questions_json"]) if row else None

    def save_questions(self, match: UUID, claimant: UUID, questions: list[str]) -> list[str]:
        """Keep the first cached set, even if another request generated concurrently."""
        with closing(self.repository.connect()) as connection, connection:
            connection.execute(
                """INSERT INTO verification_sessions (match_id, claimant_id, questions_json)
                VALUES (?, ?, ?) ON CONFLICT DO NOTHING""",
                (str(match), str(claimant), json.dumps(questions)),
            )
        return self.questions(match, claimant) or questions

    def status(self, match: UUID, claimant: UUID) -> str | None:
        """Read a session's durable state."""
        with closing(self.repository.connect()) as connection:
            row = connection.execute(
                "SELECT status FROM verification_sessions WHERE match_id = ? AND claimant_id = ?",
                (str(match), str(claimant)),
            ).fetchone()
        return row["status"] if row else None

    def reserve(self, match: UUID, claimant: UUID, maximum: int, lease: int) -> Attempt | None:
        """Reserve one attempt and reject concurrent or exhausted reviews."""
        now = time()
        deadline = now + lease
        with closing(self.repository.connect()) as connection, connection:
            row = connection.execute(
                """UPDATE verification_sessions SET attempts = attempts + 1, reviewing_until = ?
                WHERE match_id = ? AND claimant_id = ? AND status = 'pending'
                    AND attempts < ? AND reviewing_until <= ?
                RETURNING attempts""",
                (deadline, str(match), str(claimant), maximum, now),
            ).fetchone()
        return Attempt(row["attempts"], deadline) if row else None

    def finish(
        self, match: UUID, claimant: UUID, attempt: Attempt, maximum: int, passed: bool | None,
    ) -> bool:
        """Finish only the reserved review, restoring an attempt on provider errors."""
        status = "verified" if passed else "pending"
        if passed is False and attempt.number >= maximum:
            status = "locked"
        attempts = attempt.number if passed is not None else attempt.number - 1
        with closing(self.repository.connect()) as connection, connection:
            cursor = connection.execute(
                """UPDATE verification_sessions SET status = ?, attempts = ?, reviewing_until = 0
                WHERE match_id = ? AND claimant_id = ? AND reviewing_until = ?""",
                (status, attempts, str(match), str(claimant), attempt.deadline),
            )
            return cursor.rowcount == 1
