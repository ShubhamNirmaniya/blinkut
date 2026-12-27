"""PostgreSQL outbox. Every producing service has the same table in its own schema."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.base.sql import Database
from src.dals.outbox.interface import OutboxEvent
from src.models.events import EventEnvelope

Schema = Literal["inventory", "checkout"]

_LOCK = text("SELECT pg_try_advisory_xact_lock(hashtext(:name))")
_COLUMNS = "id, event_id, type, group_key, payload, correlation_id, created_at"


def _event(row: Any) -> OutboxEvent:
    envelope = EventEnvelope(
        event_id=row.event_id,
        type=row.type,
        occurred_at=row.created_at,
        correlation_id=row.correlation_id,
        data=row.payload,
    )
    return OutboxEvent(id=row.id, group_key=row.group_key, envelope=envelope)


class _Batch:
    def __init__(self, connection: AsyncConnection, table: str, events: list[OutboxEvent]) -> None:
        self.events = events
        self._connection = connection
        self._table = table

    async def mark_published(self, ids: Sequence[int]) -> None:
        statement = text(
            f"UPDATE {self._table} SET published_at = now() WHERE id = ANY(CAST(:ids AS bigint[]))"
        )
        await self._connection.execute(statement, {"ids": list(ids)})


class SqlOutbox:
    def __init__(self, database: Database, schema: Schema) -> None:
        self._database = database
        self._table = f"{schema}.outbox"

    @asynccontextmanager
    async def batch(self, limit: int) -> AsyncIterator[_Batch]:
        # All unpublished rows, never "after the last id": a row can commit after a later one.
        unpublished = text(
            f"SELECT {_COLUMNS} FROM {self._table} "
            "WHERE published_at IS NULL ORDER BY id LIMIT :limit"
        )
        async with self._database.transaction() as connection:
            events: list[OutboxEvent] = []
            if await connection.scalar(_LOCK, {"name": self._table}):
                rows = await connection.execute(unpublished, {"limit": limit})
                events = [_event(row) for row in rows]
            yield _Batch(connection, self._table, events)

    async def after(self, after_id: int, limit: int) -> list[OutboxEvent]:
        statement = text(
            f"SELECT {_COLUMNS} FROM {self._table} WHERE id > :after_id ORDER BY id LIMIT :limit"
        )
        async with self._database.transaction() as connection:
            rows = await connection.execute(statement, {"after_id": after_id, "limit": limit})
            return [_event(row) for row in rows]
