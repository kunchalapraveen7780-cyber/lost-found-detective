"""Repository contract and local SQLite implementation."""

import json
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import UTC
from pathlib import Path
from typing import Protocol
from uuid import UUID

from pydantic import TypeAdapter

from app.models import AgentRun, IntakeResult, Submission
from app.shared_db import SharedConnection

SUBMISSION_ADAPTER = TypeAdapter(Submission)


class ItemRepository(Protocol):
    """Storage contract for submissions and their images."""

    def save(self, record: Submission, image: bytes, public_image: bytes | None = None) -> None:
        """Store the record and image atomically."""
        ...

    def get(self, item_id: UUID) -> tuple[Submission, bytes] | None:
        """Return a record and its image by ID."""
        ...

    def metadata(self, item_id: UUID) -> Submission | None:
        """Read item metadata without selecting its original image."""
        ...

    def metadata_many(self, ids: list[UUID]) -> dict[UUID, Submission]:
        """Load report metadata by ID."""
        ...

    def public_image(self, item_id: UUID) -> bytes | None:
        """Read a redacted copy."""
        ...

    def save_identity(self, user_id: UUID, token_digest: str) -> None:
        """Store a bearer credential digest."""
        ...

    def identity(self, token_digest: str) -> UUID | None:
        """Look up the account for a bearer credential digest."""
        ...

    def intake_cache(self, key: str) -> IntakeResult | None:
        """Read an immutable intake result by its evidence digest."""
        ...

    def save_intake_cache(self, key: str, result: IntakeResult) -> None:
        """Cache a validated intake response."""
        ...

    def record_run(self, run: AgentRun) -> None:
        """Append a workflow activity entry."""
        ...

    def activity(self, limit: int, item_id: UUID | None = None) -> list[AgentRun]:
        """Read the latest workflow activity."""
        ...


class SQLiteItemRepository:
    """Store submissions and images in a local SQLite database."""

    def __init__(self, path: Path, shared: Callable[[], SharedConnection] | None = None) -> None:
        self._shared = shared
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS submissions (
                    id TEXT PRIMARY KEY NOT NULL,
                    record_json TEXT NOT NULL,
                    image BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_runs (
                    id INTEGER PRIMARY KEY,
                    agent TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    input_summary TEXT NOT NULL,
                    output_summary TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    timestamp TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS agent_runs_item ON agent_runs(item_id, id DESC);
                CREATE TABLE IF NOT EXISTS public_images (
                    item_id TEXT PRIMARY KEY REFERENCES submissions(id),
                    image BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS identities (
                    user_id TEXT PRIMARY KEY,
                    token_digest TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS matching_index (
                    id TEXT PRIMARY KEY REFERENCES submissions(id),
                    category TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    event_time TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS candidate_filter
                    ON matching_index(kind, category, active, event_time);
                CREATE TABLE IF NOT EXISTS intake_cache (
                    key TEXT PRIMARY KEY,
                    result TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS submissions_owner
                    ON submissions(json_extract(record_json, '$.owner_id'));
                """
            )

    def connect(self) -> sqlite3.Connection | SharedConnection:
        """Open a connection for one repository operation."""
        if self._shared:
            connection = self._shared()
        else:
            connection = sqlite3.connect(self._path)
            connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def save(self, record: Submission, image: bytes, public_image: bytes | None = None) -> None:
        """Commit one submission and its image in a single transaction."""
        with closing(self.connect()) as connection, connection:
            self._write_submission(connection, record, image, public_image)
            if record.position is not None:
                connection.execute(
                    "INSERT INTO matching_index (id, category, kind, event_time) VALUES (?, ?, ?, ?)",
                    (
                        str(record.id),
                        record.details.category.casefold(),
                        record.kind,
                        record.occurred_at.astimezone(UTC).isoformat(timespec="microseconds"),
                    ),
                )

    def seed_samples(
        self, marker: UUID, samples: Iterable[tuple[Submission, bytes, bytes | None]],
    ) -> None:
        """Install the demo set in one transaction, outside the live matching index."""
        with closing(self.connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM submissions WHERE id = ?", (str(marker),)).fetchone():
                return
            for record, image, preview in samples:
                self._write_submission(connection, record, image, preview)

    @staticmethod
    def _write_submission(
        connection: sqlite3.Connection | SharedConnection, record: Submission, image: bytes, public_image: bytes | None,
    ) -> None:
        """Write a record and its optional public derivative."""
        connection.execute(
            "INSERT INTO submissions (id, record_json, image) VALUES (?, ?, ?)",
            (str(record.id), record.model_dump_json(), image),
        )
        if public_image is not None:
            connection.execute(
                "INSERT INTO public_images (item_id, image) VALUES (?, ?)",
                (str(record.id), public_image),
            )

    def get(self, item_id: UUID) -> tuple[Submission, bytes] | None:
        """Read a submission and rehydrate its Pydantic record."""
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT record_json, image FROM submissions WHERE id = ?", (str(item_id),)
            ).fetchone()
        if row is None:
            return None
        return SUBMISSION_ADAPTER.validate_json(row["record_json"]), row["image"]

    def metadata(self, item_id: UUID) -> Submission | None:
        """Retrieve report metadata without loading its original image."""
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT record_json FROM submissions WHERE id = ?", (str(item_id),)
            ).fetchone()
        return SUBMISSION_ADAPTER.validate_json(row["record_json"]) if row else None

    def metadata_many(self, ids: list[UUID]) -> dict[UUID, Submission]:
        """Load related report metadata in one parameterized query."""
        with closing(self.connect()) as connection:
            rows = connection.execute(
                "SELECT record_json FROM submissions WHERE id IN (SELECT value FROM json_each(?))",
                (json.dumps([str(item_id) for item_id in ids]),),
            )
            records = (SUBMISSION_ADAPTER.validate_json(row["record_json"]) for row in rows)
            return {record.id: record for record in records}

    def owned_reports(self, owner: UUID, limit: int) -> list[Submission]:
        """List a user's reports without selecting their original images."""
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """SELECT record_json FROM submissions WHERE json_extract(record_json, '$.owner_id') = ?
                ORDER BY rowid DESC LIMIT ?""",
                (str(owner), limit),
            )
            return [SUBMISSION_ADAPTER.validate_json(row["record_json"]) for row in rows]

    def public_image(self, item_id: UUID) -> bytes | None:
        """Read only the stored redacted copy."""
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT image FROM public_images WHERE item_id = ?", (str(item_id),)
            ).fetchone()
        return row["image"] if row else None

    def save_identity(self, user_id: UUID, token_digest: str) -> None:
        """Keep only a digest of the randomly generated bearer credential."""
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "INSERT INTO identities (user_id, token_digest) VALUES (?, ?)",
                (str(user_id), token_digest),
            )

    def identity(self, token_digest: str) -> UUID | None:
        """Resolve a bearer credential digest to a user."""
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT user_id FROM identities WHERE token_digest = ?", (token_digest,)
            ).fetchone()
        return UUID(row["user_id"]) if row else None

    def intake_cache(self, key: str) -> IntakeResult | None:
        """Read a previously validated intake response."""
        with closing(self.connect()) as connection:
            row = connection.execute("SELECT result FROM intake_cache WHERE key = ?", (key,)).fetchone()
        return IntakeResult.model_validate_json(row["result"]) if row else None

    def save_intake_cache(self, key: str, result: IntakeResult) -> None:
        """Persist an intake response and avoid overwriting concurrent inserts."""
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "INSERT INTO intake_cache (key, result) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (key, result.model_dump_json()),
            )

    def record_run(self, run: AgentRun) -> None:
        """Append a workflow activity entry."""
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """INSERT INTO agent_runs
                (agent, item_id, status, input_summary, output_summary, duration_ms, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                tuple(run.model_dump(mode="json").values()),
            )

    def activity(self, limit: int, item_id: UUID | None = None) -> list[AgentRun]:
        """Return the most recent entries overall or for an item."""
        with closing(self.connect()) as connection:
            if item_id is None:
                rows = connection.execute("SELECT * FROM agent_runs ORDER BY id DESC LIMIT ?", (limit,))
            else:
                rows = connection.execute(
                    "SELECT * FROM agent_runs WHERE item_id = ? ORDER BY id DESC LIMIT ?",
                    (str(item_id), limit),
                )
            return [AgentRun.model_validate(dict(row)) for row in rows]
