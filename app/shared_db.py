"""Use a direct libSQL connection to the shared primary for each transaction."""

from collections.abc import Iterator, Sequence
from types import TracebackType
from typing import Any, Self

import libsql


class NamedCursor:
    """Expose libSQL result columns by name like sqlite3.Row."""

    def __init__(self, cursor: libsql.Cursor) -> None:
        self.cursor = cursor

    @property
    def rowcount(self) -> int:
        return self.cursor.rowcount

    def fetchone(self) -> dict[str, Any] | None:
        values = self.cursor.fetchone()
        if values is None:
            return None
        return dict(zip((column[0] for column in self.cursor.description), values, strict=True))

    def __iter__(self) -> Iterator[dict[str, Any]]:
        while (row := self.fetchone()) is not None:
            yield row


class SharedConnection:
    """Preserve repository commit and rollback semantics on the remote primary."""

    def __init__(self, connection: libsql.Connection) -> None:
        self.connection = connection

    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> NamedCursor:
        return NamedCursor(self.connection.execute(sql, parameters))

    def executemany(self, sql: str, parameters: Sequence[Sequence[Any]]) -> None:
        self.connection.executemany(sql, parameters)

    def executescript(self, sql: str) -> None:
        self.connection.executescript(sql)

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None,
    ) -> None:
        if exc_type is None:
            self.connection.commit()
        else:
            self.connection.rollback()
