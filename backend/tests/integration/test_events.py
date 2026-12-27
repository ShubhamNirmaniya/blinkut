"""Outbox to queue to consumers, against PostgreSQL, Redis and ElasticMQ."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Sequence
from uuid import uuid4

import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy import text

from src.base.clients import HttpEventFeed
from src.base.sql import Database
from src.base.sqs import OutgoingMessage, SqsQueue, open_queue
from src.dals.catalog.redis import RedisCatalogView
from src.dals.notification.sql import SqlNotificationRepository
from src.dals.outbox.sql import SqlOutbox
from src.handlers.order_events import consume_order_events
from src.handlers.stock_events import consume_stock_events
from src.jobs.outbox_relay import OutboxRelay
from src.models.events import EventEnvelope, EventType, OrderEventData
from src.service.catalog import CatalogService
from src.service.notification import NotificationService
from tests.catalog_data import snapshot
from tests.conftest import NOTIFICATION_URL, SERVICE_TOKEN
from tests.helpers import bearer, reserve, seed
from tests.queues import ENDPOINT, REGION, temporary_queue


@pytest.fixture
async def queue() -> AsyncIterator[SqsQueue]:
    async with temporary_queue() as names, open_queue(names.main, REGION, ENDPOINT) as opened:
        yield opened


@pytest.fixture
def catalog(redis: Redis) -> CatalogService:
    return CatalogService(RedisCatalogView(redis))


async def available(catalog: CatalogService) -> dict[str, int]:
    listing = await catalog.products("s1")
    return {product.product_id: product.available for product in listing.products}


async def unpublished(owner: Database) -> int:
    async with owner.transaction() as connection:
        return int(
            await connection.scalar(
                text("SELECT count(*) FROM inventory.outbox WHERE published_at IS NULL")
            )
        )


class BrokenQueue:
    async def send_batch(self, messages: Sequence[OutgoingMessage]) -> list[int]:
        raise ConnectionError("broker down")


async def test_stock_changes_reach_the_product_list_within_five_seconds(
    api: httpx.AsyncClient, owner: Database, queue: SqsQueue, catalog: CatalogService
) -> None:
    users = await seed(api, stock=5)
    relay = OutboxRelay(SqlOutbox(owner, "inventory"), queue)
    started = time.monotonic()
    await reserve(api, users[0]["token"], 2)

    await relay.run_once()
    await consume_stock_events(queue, catalog, wait_seconds=2)

    assert await available(catalog) == {"p1": 3}
    assert time.monotonic() - started < 5
    assert await unpublished(owner) == 0


async def test_a_broker_outage_loses_nothing(
    api: httpx.AsyncClient, owner: Database, queue: SqsQueue, catalog: CatalogService
) -> None:
    await seed(api, stock=5)
    outbox = SqlOutbox(owner, "inventory")

    with pytest.raises(ConnectionError):
        await OutboxRelay(outbox, BrokenQueue()).run_once()
    assert await unpublished(owner) == 1

    await OutboxRelay(outbox, queue).run_once()
    await consume_stock_events(queue, catalog, wait_seconds=2)

    assert await available(catalog) == {"p1": 5}


async def test_a_row_that_commits_late_is_still_published(
    api: httpx.AsyncClient, owner: Database, queue: SqsQueue
) -> None:
    relay = OutboxRelay(SqlOutbox(owner, "inventory"), queue)
    insert = text(
        "INSERT INTO inventory.outbox (type, group_key, payload, correlation_id) "
        "VALUES ('stock.seeded', 'g', CAST(:payload AS jsonb), 'c')"
    )
    async with owner.transaction() as slow:
        await slow.execute(insert, {"payload": snapshot("slow").model_dump_json()})
        async with owner.transaction() as fast:
            await fast.execute(insert, {"payload": snapshot("fast").model_dump_json()})
        await relay.run_once()

    await relay.run_once()

    bodies = [message.body for message in await queue.receive(wait_seconds=2)]
    assert [json.loads(body)["data"]["product_id"] for body in bodies] == ["fast", "slow"]


async def test_duplicates_and_reordering_keep_the_newest_stock(
    queue: SqsQueue, catalog: CatalogService
) -> None:
    newest, older = snapshot(available=1, version=3), snapshot(available=9, version=2)
    for data in (newest, older, newest):
        envelope = EventEnvelope(
            type=EventType.STOCK_RESERVED, correlation_id="c", data=data.model_dump()
        )
        await queue.send_batch(
            [
                OutgoingMessage(
                    body=envelope.model_dump_json(), group_id="g", deduplication_id=uuid4().hex
                )
            ]
        )
        await consume_stock_events(queue, catalog, wait_seconds=2)

    assert await available(catalog) == {"p1": 1}


async def test_an_unreadable_message_ends_in_the_dead_letter_queue(
    catalog: CatalogService,
) -> None:
    async with (
        temporary_queue(visibility_seconds=1, max_receives=2) as names,
        open_queue(names.main, REGION, ENDPOINT) as queue,
        open_queue(names.dead, REGION, ENDPOINT) as dead,
    ):
        await queue.send_batch(
            [OutgoingMessage(body="not json", group_id="g", deduplication_id="d")]
        )
        for _ in range(3):
            await consume_stock_events(queue, catalog, wait_seconds=1)
            await asyncio.sleep(1.1)

        assert [message.body for message in await dead.receive(wait_seconds=2)] == ["not json"]


async def test_a_redelivered_order_event_notifies_once(queue: SqsQueue, owner: Database) -> None:
    database = Database(NOTIFICATION_URL, pool_size=2)
    service = NotificationService(SqlNotificationRepository(database))
    data = OrderEventData(
        order_id="o1", user_id="u1", reservation_id="r1", status="CONFIRMED", refund_due=False
    )
    envelope = EventEnvelope(
        type=EventType.ORDER_CONFIRMED, correlation_id="c", data=data.model_dump()
    )
    for attempt in range(2):
        message = OutgoingMessage(
            body=envelope.model_dump_json(), group_id="o1", deduplication_id=str(attempt)
        )
        await queue.send_batch([message])
        await consume_order_events(queue, service, wait_seconds=2)
    await database.close()

    async with owner.transaction() as connection:
        sent = (await connection.execute(text("SELECT order_id FROM notification.sent"))).all()
    assert [row.order_id for row in sent] == ["o1"]


async def test_replay_rebuilds_the_view_without_ever_emptying_it(
    api: httpx.AsyncClient, owner: Database, redis: Redis
) -> None:
    users = await seed(api, stock=5)
    await reserve(api, users[0]["token"], 2)
    view = RedisCatalogView(redis)
    await view.apply([snapshot(available=99, version=1), snapshot("ghost")])
    service = CatalogService(view, page_size=1)
    seen: list[int] = []

    class WatchingFeed(HttpEventFeed):
        async def page(self, after_id: int, limit: int):  # type: ignore[no-untyped-def]
            seen.append(len((await service.products("s1")).products))
            return await super().page(after_id, limit)

    transport = httpx.ASGITransport(app=api._transport.app)  # type: ignore[attr-defined]
    async with httpx.AsyncClient(transport=transport, base_url="http://inventory") as client:
        applied = await service.rebuild(WatchingFeed(client, SERVICE_TOKEN))

    assert applied == 2
    assert await available(service) == {"p1": 3}
    assert seen and min(seen) == 2


async def test_the_event_feed_needs_the_service_token(
    api: httpx.AsyncClient, owner: Database
) -> None:
    users = await seed(api, stock=1)

    response = await api.get("/internal/events", headers=bearer(users[0]["token"]))

    assert response.status_code == 401
