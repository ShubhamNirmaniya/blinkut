"""Notification use case, consumer and repository with fakes."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

from src.dals.notification.sql import SqlNotificationRepository
from src.handlers.order_events import consume_order_events
from src.models.events import EventEnvelope, EventType, OrderEventData
from src.service.notification import NotificationService
from tests.unit.test_catalog import FakeQueue


class FakeSent:
    def __init__(self, fail: bool = False) -> None:
        self.seen: set[UUID] = set()
        self.fail = fail

    async def record(self, event_id: UUID, order_id: str, user_id: str, channel: str) -> bool:
        if self.fail:
            raise ConnectionError
        new = event_id not in self.seen
        self.seen.add(event_id)
        return new


def body() -> str:
    data = OrderEventData(
        order_id="o1", user_id="u1", reservation_id="r1", status="FAILED", refund_due=True
    )
    return EventEnvelope(
        type=EventType.ORDER_FAILED, correlation_id="c", data=data.model_dump()
    ).model_dump_json()


async def test_an_event_notifies_once() -> None:
    service = NotificationService(FakeSent())
    envelope = EventEnvelope.model_validate_json(body())
    data = OrderEventData.model_validate(envelope.data)

    assert await service.notify(envelope.event_id, data) is True
    assert await service.notify(envelope.event_id, data) is False


async def test_handled_messages_are_deleted_and_unreadable_ones_kept() -> None:
    queue = FakeQueue([body(), "{}"])

    await consume_order_events(queue, NotificationService(FakeSent()))

    assert queue.deleted == ["0"]


async def test_a_storage_failure_keeps_the_message() -> None:
    queue = FakeQueue([body()])

    await consume_order_events(queue, NotificationService(FakeSent(fail=True)))

    assert queue.deleted == []


async def test_repository_reports_whether_the_row_is_new() -> None:
    class Result:
        def one_or_none(self) -> None:
            return None

    class Connection:
        async def execute(self, *args: Any) -> Result:
            return Result()

    class Database:
        @asynccontextmanager
        async def transaction(self) -> AsyncIterator[Connection]:
            yield Connection()

    repository = SqlNotificationRepository(Database())  # type: ignore[arg-type]

    assert await repository.record(uuid4(), "o", "u", "log") is False
