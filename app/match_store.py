"""SQLite queries for matching, with the scoring agent kept storage-agnostic."""

from contextlib import closing
from datetime import UTC, timedelta
from uuid import UUID

from app.db import SUBMISSION_ADAPTER, SQLiteItemRepository
from app.models import Match, Submission


class MatchStore:
    """Select indexed candidates and persist pair results."""

    def __init__(self, repository: SQLiteItemRepository) -> None:
        self.repository = repository
        with closing(repository.connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS pair_rankings (
                    lost_id TEXT NOT NULL REFERENCES submissions(id),
                    found_id TEXT NOT NULL REFERENCES submissions(id),
                    model TEXT NOT NULL,
                    ranking TEXT NOT NULL,
                    PRIMARY KEY (lost_id, found_id, model)
                );
                CREATE TABLE IF NOT EXISTS matches (
                    id TEXT PRIMARY KEY,
                    lost_id TEXT NOT NULL REFERENCES submissions(id),
                    found_id TEXT NOT NULL REFERENCES submissions(id),
                    score REAL NOT NULL,
                    record_json TEXT NOT NULL,
                    UNIQUE (lost_id, found_id)
                );
                CREATE INDEX IF NOT EXISTS matches_lost_score ON matches(lost_id, score DESC);
                """
            )

    def candidates(self, item: Submission, max_hours: float) -> list[Submission]:
        """Filter by time and category using metadata only."""
        at = item.occurred_at.astimezone(UTC)
        window = timedelta(hours=max_hours)
        first, last = (at, at + window) if item.kind == "lost" else (at - window, at)
        other_kind = "found" if item.kind == "lost" else "lost"
        with closing(self.repository.connect()) as connection:
            rows = connection.execute(
                """SELECT submissions.record_json FROM matching_index AS candidate
                JOIN submissions ON submissions.id = candidate.id
                WHERE candidate.kind = ? AND candidate.category = ?
                    AND candidate.active = 1 AND candidate.event_time BETWEEN ? AND ?""",
                (
                    other_kind, item.details.category.casefold(),
                    first.isoformat(timespec="microseconds"), last.isoformat(timespec="microseconds"),
                ),
            )
            return [SUBMISSION_ADAPTER.validate_json(row["record_json"]) for row in rows]

    def ranking(self, lost_id: UUID, found_id: UUID, model: str) -> str | None:
        """Read a ranking already computed for a report pair."""
        with closing(self.repository.connect()) as connection:
            row = connection.execute(
                "SELECT ranking FROM pair_rankings WHERE lost_id = ? AND found_id = ? AND model = ?",
                (str(lost_id), str(found_id), model),
            ).fetchone()
        return row["ranking"] if row else None

    def save_rankings(self, rankings: list[tuple[str, str, str, str]]) -> None:
        """Store a validated model batch atomically, including low scores."""
        with closing(self.repository.connect()) as connection, connection:
            connection.executemany(
                """INSERT INTO pair_rankings (lost_id, found_id, model, ranking)
                VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING""",
                rankings,
            )

    def save(self, match: Match) -> bool:
        """Insert a match once while both items are still active."""
        with closing(self.repository.connect()) as connection, connection:
            cursor = connection.execute(
                """INSERT INTO matches (id, lost_id, found_id, score, record_json)
                SELECT ?, ?, ?, ?, ?
                WHERE (SELECT COUNT(*) FROM matching_index WHERE id IN (?, ?) AND active = 1) = 2
                ON CONFLICT DO NOTHING""",
                (
                    str(match.id), str(match.lost_report_id), str(match.found_item_id),
                    match.score, match.model_dump_json(),
                    str(match.lost_report_id), str(match.found_item_id),
                ),
            )
            return cursor.rowcount == 1

    def get(self, match_id: UUID) -> Match | None:
        """Look up one persisted match."""
        with closing(self.repository.connect()) as connection:
            row = connection.execute(
                "SELECT record_json FROM matches WHERE id = ?", (str(match_id),)
            ).fetchone()
        return Match.model_validate_json(row["record_json"]) if row else None

    def for_lost(self, lost_id: UUID) -> list[Match]:
        """List a report's candidates in score order."""
        with closing(self.repository.connect()) as connection:
            rows = connection.execute(
                "SELECT record_json FROM matches WHERE lost_id = ? ORDER BY score DESC, id",
                (str(lost_id),),
            )
            return [Match.model_validate_json(row["record_json"]) for row in rows]
