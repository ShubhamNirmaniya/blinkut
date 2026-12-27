from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from src.dals.inventory.admission import RedisAdmissionCounter
from src.dals.inventory.interface import ReserveCommand
from src.dals.inventory.sql import SqlInventoryRepository
from src.models.inventory import (
    ReservationNotFoundError,
    SoldOutError,
    StockKey,
    StockNotFoundError,
)

KEY = StockKey("s1", "p1")
COMMAND = ReserveCommand("rsv_1", KEY, "u1", 1, 300, "cid")


class StubResult:
    def __init__(self, row: object) -> None:
        self._row = row

    def one_or_none(self) -> object:
        return self._row


class StubDatabase:
    """Returns the queued rows, one per executed statement."""

    def __init__(self, *rows: object) -> None:
        self._rows = list(rows)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[Any]:
        rows = self._rows

        class Connection:
            async def execute(self, *_: object) -> StubResult:
                return StubResult(rows.pop(0))

        yield Connection()


@pytest.mark.parametrize(
    ("stock_exists", "error"), [(SimpleNamespace(), SoldOutError), (None, StockNotFoundError)]
)
async def test_reserve_tells_sold_out_from_unknown(
    stock_exists: object, error: type[Exception]
) -> None:
    repository = SqlInventoryRepository(StubDatabase(None, stock_exists))  # type: ignore[arg-type]
    with pytest.raises(error):
        await repository.reserve(COMMAND)


async def test_settling_an_unknown_reservation() -> None:
    repository = SqlInventoryRepository(StubDatabase(None))  # type: ignore[arg-type]
    with pytest.raises(ReservationNotFoundError):
        await repository.confirm("rsv_x", "u1", "cid")


class BrokenRedis:
    def register_script(self, _: str) -> Any:
        async def run(**__: object) -> int:
            raise RedisConnectionError("down")

        return run

    async def set(self, *_: object) -> None:
        raise RedisConnectionError("down")


async def test_admission_fails_open_when_redis_is_down() -> None:
    counter = RedisAdmissionCounter(BrokenRedis())  # type: ignore[arg-type]
    assert await counter.try_admit(KEY, 1)
    await counter.give_back(KEY, 1)
    await counter.set(KEY, 1)
