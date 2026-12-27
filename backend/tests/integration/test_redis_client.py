"""The shared Redis client under more concurrency than it has connections."""

import asyncio

from redis.asyncio import Redis

from src.base.redis import create_redis
from tests.conftest import REDIS_URL


async def test_callers_wait_for_a_connection_instead_of_failing(redis: Redis) -> None:
    client = create_redis(REDIS_URL)

    results = await asyncio.gather(*(client.incr("busy") for _ in range(1_000)))

    await client.aclose()
    assert sorted(results) == list(range(1, 1_001))
