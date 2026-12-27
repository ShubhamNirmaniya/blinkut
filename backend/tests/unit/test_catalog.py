"""Catalog use cases, stock consumer and outbox relay with fakes."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

import pytest

from src.base.sqs import IncomingMessage, OutgoingMessage
from src.dals.outbox.interface import OutboxEvent
from src.handlers.stock_events import consume_stock_events
from src.jobs.outbox_relay import OutboxRelay
from src.models.catalog import Product, RebuildInProgressError
from src.models.events import EventEnvelope, EventType, StockSnapshot
from src.service.catalog import CatalogService, EventPage
from tests.catalog_data import snapshot


class FakeView:
    def __init__(self) -> None:
        self.applied: list[StockSnapshot] = []
        self.rebuilt: list[StockSnapshot] = []
        self.switched: list[str] = []
        self.abandoned: list[str] = []
        self.busy = False

    async def products(self, store_id: str) -> list[Product]:
        return [
            Product(product_id="b", name="b", available=1, is_flash=False),
            Product(product_id="a", name="a", available=2, is_flash=True),
        ]

    async def apply(self, snapshots: Sequence[StockSnapshot]) -> None:
        self.applied.extend(snapshots)

    async def start_rebuild(self) -> str:
        if self.busy:
            raise RebuildInProgressError
        return "7"

    async def apply_to(self, generation: str, snapshots: Sequence[StockSnapshot]) -> None:
        self.rebuilt.extend(snapshots)

    async def switch(self, generation: str) -> None:
        self.switched.append(generation)

    async def abandon(self, generation: str) -> None:
        self.abandoned.append(generation)


class FakeQueue:
    def __init__(self, bodies: Sequence[str] = (), accept: int = 10) -> None:
        self.bodies = list(bodies)
        self.accept = accept
        self.sent: list[OutgoingMessage] = []
        self.deleted: list[str] = []

    async def send_batch(self, messages: Sequence[OutgoingMessage]) -> list[int]:
        accepted = list(range(min(self.accept, len(messages))))
        self.sent.extend(messages[: self.accept])
        return accepted

    async def receive(self, wait_seconds: int) -> list[IncomingMessage]:
        return [IncomingMessage(body=b, receipt_handle=str(n)) for n, b in enumerate(self.bodies)]

    async def delete_batch(self, receipt_handles: Sequence[str]) -> None:
        self.deleted.extend(receipt_handles)


def envelope(data: StockSnapshot) -> EventEnvelope:
    return EventEnvelope(type=EventType.STOCK_RESERVED, correlation_id="c", data=data.model_dump())


class FakeOutbox:
    def __init__(self, count: int) -> None:
        self.pending = [
            OutboxEvent(id=n, group_key="g", envelope=envelope(snapshot(version=n)))
            for n in range(1, count + 1)
        ]

    @asynccontextmanager
    async def batch(self, limit: int) -> AsyncIterator["FakeOutbox._Batch"]:
        yield FakeOutbox._Batch(self, self.pending[:limit])

    class _Batch:
        def __init__(self, outbox: "FakeOutbox", events: list[OutboxEvent]) -> None:
            self.events = events
            self._outbox = outbox

        async def mark_published(self, ids: Sequence[int]) -> None:
            self._outbox.pending = [e for e in self._outbox.pending if e.id not in ids]


class Feed:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    async def page(self, after_id: int, limit: int) -> EventPage:
        if self.fail:
            raise ConnectionError
        if after_id:
            return EventPage(events=[], next_after_id=after_id)
        return EventPage(events=[envelope(snapshot())], next_after_id=1)


async def test_products_are_listed_in_a_stable_order() -> None:
    listing = await CatalogService(FakeView()).products("s1")

    assert [product.product_id for product in listing.products] == ["a", "b"]


async def test_rebuild_switches_only_after_reading_the_whole_feed() -> None:
    view = FakeView()

    assert await CatalogService(view).rebuild(Feed()) == 1
    assert view.switched == ["7"]


async def test_a_failed_rebuild_keeps_the_live_view() -> None:
    view = FakeView()

    with pytest.raises(ConnectionError):
        await CatalogService(view).rebuild(Feed(fail=True))

    assert view.switched == []
    assert view.abandoned == ["7"]


async def test_consumer_applies_the_newest_version_and_leaves_unreadable_messages() -> None:
    view = FakeView()
    queue = FakeQueue(
        [
            envelope(snapshot(version=2)).model_dump_json(),
            "garbage",
            envelope(snapshot(version=1)).model_dump_json(),
        ]
    )

    await consume_stock_events(queue, CatalogService(view))

    assert [item.version for item in view.applied] == [2]
    assert queue.deleted == ["0", "2"]


async def test_relay_publishes_everything_in_order() -> None:
    outbox, queue = FakeOutbox(25), FakeQueue()

    await OutboxRelay(outbox, queue).run_once()

    assert outbox.pending == []
    assert len(queue.sent) == 25
    assert queue.sent[0].deduplication_id != queue.sent[1].deduplication_id


async def test_relay_stops_at_a_refused_message() -> None:
    outbox, queue = FakeOutbox(25), FakeQueue(accept=3)

    await OutboxRelay(outbox, queue).run_once()

    assert [event.id for event in outbox.pending] == list(range(4, 26))
