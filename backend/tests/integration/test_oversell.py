import asyncio

import httpx
import pytest
from redis.asyncio import Redis

from src.base.sql import Database
from tests.helpers import reserve, seed, stock_row

STOCK = 100
ATTEMPTS = 5_000


@pytest.mark.parametrize("counter", ["correct", "far too high", "missing"])
async def test_never_oversells(
    api: httpx.AsyncClient, owner: Database, redis: Redis, counter: str
) -> None:
    [user] = await seed(api, stock=STOCK)
    if counter == "far too high":
        await redis.set("admit:s1:p1", 10**9)
    if counter == "missing":
        await redis.flushdb()

    responses = await asyncio.gather(*(reserve(api, user["token"]) for _ in range(ATTEMPTS)))

    codes = [response.status_code for response in responses]
    assert codes.count(200) == STOCK
    assert codes.count(409) == ATTEMPTS - STOCK
    assert await stock_row(owner) == (STOCK, STOCK, 0)


async def test_mixed_quantities_never_exceed_stock(api: httpx.AsyncClient, owner: Database) -> None:
    [user] = await seed(api, stock=STOCK)
    quantities = [1 + index % 7 for index in range(600)]
    responses = await asyncio.gather(*(reserve(api, user["token"], q) for q in quantities))
    taken = sum(q for q, r in zip(quantities, responses, strict=True) if r.status_code == 200)
    _, held, _ = await stock_row(owner)
    assert taken == held <= STOCK


async def test_counter_too_low_only_refuses(
    api: httpx.AsyncClient, owner: Database, redis: Redis
) -> None:
    [user] = await seed(api, stock=STOCK)
    await redis.set("admit:s1:p1", 0)
    assert (await reserve(api, user["token"])).status_code == 409
    assert await stock_row(owner) == (STOCK, 0, 0)
