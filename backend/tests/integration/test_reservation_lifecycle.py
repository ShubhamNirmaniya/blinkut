import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from redis.asyncio import Redis
from sqlalchemy import text

from src.base.sql import Database
from src.dals.inventory.admission import RedisAdmissionCounter
from src.dals.inventory.sql import SqlInventoryRepository
from src.models.events import StockSnapshot
from src.models.inventory import ReservationNotHeldError, SoldOutError, StockKey
from src.service.inventory import InventoryService
from tests.conftest import inventory_settings
from tests.helpers import stock_row

KEY = StockKey("s1", "p1")


@pytest.fixture
async def service(owner: Database, redis: Redis) -> AsyncIterator[InventoryService]:
    database = Database(inventory_settings().database_url.get_secret_value())
    repository = SqlInventoryRepository(database)
    counter = RedisAdmissionCounter(redis)
    await repository.seed(KEY, 5, "test")
    await counter.set(KEY, 5)
    yield InventoryService(repository, counter, ttl_seconds=300, max_qty=10)
    await database.close()


async def expire_now(owner: Database) -> None:
    async with owner.transaction() as connection:
        await connection.execute(
            text("UPDATE inventory.reservation SET expires_at = now() - interval '1 second'")
        )


async def test_expiry_frees_stock_once(service: InventoryService, owner: Database) -> None:
    await service.reserve("u1", KEY, 5)
    with pytest.raises(SoldOutError):
        await service.reserve("u2", KEY, 1)
    await expire_now(owner)
    await asyncio.gather(service.expire_due(), service.expire_due())
    assert await stock_row(owner) == (5, 0, 0)
    await service.reserve("u2", KEY, 5)


async def test_live_reservations_do_not_expire(service: InventoryService, owner: Database) -> None:
    await service.reserve("u1", KEY, 2)
    await service.expire_due()
    assert await stock_row(owner) == (5, 2, 0)


async def test_confirm_and_release_are_repeatable(
    service: InventoryService, owner: Database
) -> None:
    sold = await service.reserve("u1", KEY, 2)
    returned = await service.reserve("u1", KEY, 1)
    assert [await service.confirm(sold, "u1") for _ in range(3)] == [2, 2, 2]
    assert [await service.release(returned, "u1") for _ in range(3)] == [1, 1, 1]
    assert await stock_row(owner) == (5, 0, 2)
    with pytest.raises(ReservationNotHeldError):
        await service.release(sold, "u1")
    with pytest.raises(ReservationNotHeldError):
        await service.confirm(returned, "u1")


@pytest.mark.parametrize("attempt", range(10))
async def test_only_one_of_confirm_release_expiry_wins(
    service: InventoryService, owner: Database, attempt: int
) -> None:
    rid = await service.reserve("u1", KEY, 2)
    await expire_now(owner)
    await asyncio.gather(
        service.confirm(rid, "u1"),
        service.release(rid, "u1"),
        service.expire_due(),
        return_exceptions=True,
    )
    total, held, sold = await stock_row(owner)
    assert (total, held) == (5, 0)
    assert sold in (0, 2)


async def test_hold_extends_and_protects_from_expiry(
    service: InventoryService, owner: Database
) -> None:
    rid = await service.reserve("u1", KEY, 1)
    until = datetime.now(UTC) + timedelta(hours=1)
    assert await service.hold(rid, "u1", until) == 1
    assert await service.hold(rid, "u1", until) == 1
    async with owner.transaction() as connection:
        stored = await connection.scalar(text("SELECT expires_at FROM inventory.reservation"))
    assert stored == until
    await expire_now(owner)
    with pytest.raises(ReservationNotHeldError):
        await service.hold(rid, "u1", until)


async def test_every_change_writes_a_valid_versioned_event(
    service: InventoryService, owner: Database
) -> None:
    rid = await service.reserve("u1", KEY, 2)
    await service.release(rid, "u1")
    async with owner.transaction() as connection:
        rows = (
            await connection.execute(
                text("SELECT type, group_key, payload FROM inventory.outbox ORDER BY id")
            )
        ).all()
    assert [row.type for row in rows] == ["stock.seeded", "stock.reserved", "stock.released"]
    snapshots = [StockSnapshot.model_validate(row.payload) for row in rows]
    assert [s.version for s in snapshots] == [1, 2, 3]
    assert [s.available for s in snapshots] == [5, 3, 5]
    assert {row.group_key for row in rows} == {"s1:p1"}
