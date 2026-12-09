"""Repository contract and local SQLite implementation."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Protocol
from uuid import UUID

from pydantic import TypeAdapter

from app.models import Submission

SUBMISSION_ADAPTER = TypeAdapter(Submission)


class ItemRepository(Protocol):
    """Storage contract for submissions and their images."""

    def save(self, record: Submission, image: bytes) -> None:
        """Store the record and image atomically."""
        ...

    def get(self, item_id: UUID) -> tuple[Submission, bytes] | None:
        """Return a record and its image by ID."""
        ...


class SQLiteItemRepository:
    """Store submissions and images in a local SQLite database."""

    def __init__(self, path: Path) -> None:
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS submissions (
                    id TEXT PRIMARY KEY NOT NULL,
                    record_json TEXT NOT NULL,
                    image BLOB NOT NULL
                )
                """
            )

    def save(self, record: Submission, image: bytes) -> None:
        """Commit one submission and its image in a single transaction."""
        with closing(sqlite3.connect(self._path)) as connection, connection:
            connection.execute(
                "INSERT INTO submissions (id, record_json, image) VALUES (?, ?, ?)",
                (str(record.id), record.model_dump_json(), image),
            )

    def get(self, item_id: UUID) -> tuple[Submission, bytes] | None:
        """Read a submission and rehydrate its Pydantic record."""
        with closing(sqlite3.connect(self._path)) as connection:
            row = connection.execute(
                "SELECT record_json, image FROM submissions WHERE id = ?", (str(item_id),)
            ).fetchone()
        if row is None:
            return None
        record_json, image = row
        return SUBMISSION_ADAPTER.validate_json(record_json), image
