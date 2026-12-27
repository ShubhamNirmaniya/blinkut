"""Stored events waiting to be published, and retained for replay."""

from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Protocol

from src.models.events import EventEnvelope


@dataclass(frozen=True)
class OutboxEvent:
    id: int
    group_key: str
    envelope: EventEnvelope


class OutboxBatch(Protocol):
    @property
    def events(self) -> list[OutboxEvent]: ...

    async def mark_published(self, ids: Sequence[int]) -> None: ...


class Outbox(Protocol):
    def batch(self, limit: int) -> AbstractAsyncContextManager[OutboxBatch]:
        """Unpublished events, oldest first, held exclusively until the block ends.

        The batch is empty if another relay holds it.
        """
        ...


class EventLog(Protocol):
    async def after(self, after_id: int, limit: int) -> list[OutboxEvent]: ...
