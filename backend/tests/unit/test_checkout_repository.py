"""The SQL repository against a stubbed connection: which statements run, and when."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from src.dals.checkout.sql import SqlOrderRepository
from src.models.order import OrderNotFoundError, OrderStatus, OrderStep


def row(**changes: object) -> SimpleNamespace:
    mapping = {
        "id": "ord_1",
        "user_id": "u1",
        "reservation_id": "rsv_1",
        "amount_minor": 100,
        "correlation_id": "c",
        "status": "PENDING",
        "step": "AWAITING_PAYMENT",
        "payment_deadline": datetime.now(UTC),
        "refund_due": False,
        "failure_reason": None,
        "overdue": False,
    } | changes
    return SimpleNamespace(_mapping=mapping)


class StubDatabase:
    """Answers each statement with the next prepared row."""

    def __init__(self, *rows: object) -> None:
        self.rows = list(rows)
        self.statements: list[str] = []

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator["StubDatabase"]:
        yield self

    async def execute(self, statement: Any, params: dict[str, Any]) -> SimpleNamespace:
        self.statements.append(str(statement))
        answer = self.rows.pop(0) if self.rows else None
        return SimpleNamespace(one_or_none=lambda: answer, one=lambda: answer)

    def ran(self, fragment: str) -> bool:
        return any(fragment in statement for statement in self.statements)


def repository(database: StubDatabase) -> SqlOrderRepository:
    return SqlOrderRepository(database)  # type: ignore[arg-type]


async def test_unknown_order_leaves_no_inbox_entry() -> None:
    database = StubDatabase(None)
    with pytest.raises(OrderNotFoundError):
        await repository(database).record_payment("e1", "ord_x", True)
    assert not database.ran("webhook_inbox")


async def test_a_seen_event_changes_nothing() -> None:
    database = StubDatabase(row(), None)
    record = await repository(database).record_payment("e1", "ord_1", True)
    assert not record.moved
    assert not database.ran("UPDATE checkout.orders")


async def test_late_success_flags_a_refund() -> None:
    database = StubDatabase(row(status="FAILED", step="DONE"), SimpleNamespace(), None)
    await repository(database).record_payment("e1", "ord_1", True)
    assert database.ran("SET refund_due = true")


async def test_completion_records_the_event_with_it() -> None:
    database = StubDatabase(row(status="CONFIRMED", step="DONE"))
    await repository(database).complete("ord_1", OrderStep.CONFIRMING, OrderStatus.CONFIRMED)
    assert database.ran("INSERT INTO checkout.outbox")


async def test_a_lost_race_records_no_event() -> None:
    database = StubDatabase(None)
    result = await repository(database).complete(
        "ord_1", OrderStep.CONFIRMING, OrderStatus.CONFIRMED
    )
    assert result is None
    assert not database.ran("outbox")
