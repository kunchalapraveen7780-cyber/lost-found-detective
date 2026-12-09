"""Repository contract and local SQLite implementation."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Protocol
from uuid import UUID

from pydantic import TypeAdapter

from app.models import AgentRun, Submission

SUBMISSION_ADAPTER = TypeAdapter(Submission)


class ItemRepository(Protocol):
    """Storage contract for submissions and their images."""

    def save(self, record: Submission, image: bytes) -> None:
        """Store the record and image atomically."""
        ...

    def get(self, item_id: UUID) -> tuple[Submission, bytes] | None:
        """Return a record and its image by ID."""
        ...

    def record_run(self, run: AgentRun) -> None:
        """Append a workflow activity entry."""
        ...

    def activity(self, limit: int, item_id: UUID | None = None) -> list[AgentRun]:
        """Read the latest workflow activity."""
        ...


class SQLiteItemRepository:
    """Store submissions and images in a local SQLite database."""

    def __init__(self, path: Path) -> None:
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
                """
            )

    def connect(self) -> sqlite3.Connection:
        """Open a connection for one repository operation."""
        connection = sqlite3.connect(self._path)
        connection.row_factory = sqlite3.Row
        return connection

    def save(self, record: Submission, image: bytes) -> None:
        """Commit one submission and its image in a single transaction."""
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "INSERT INTO submissions (id, record_json, image) VALUES (?, ?, ?)",
                (str(record.id), record.model_dump_json(), image),
            )

    def get(self, item_id: UUID) -> tuple[Submission, bytes] | None:
        """Read a submission and rehydrate its Pydantic record."""
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT record_json, image FROM submissions WHERE id = ?", (str(item_id),)
            ).fetchone()
        if row is None:
            return None
        record_json, image = row
        return SUBMISSION_ADAPTER.validate_json(record_json), image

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
