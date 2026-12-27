"""Redis client and Lua scripts."""

import logging
import time
from collections.abc import Awaitable, Callable

from redis.asyncio import BlockingConnectionPool, Redis
from redis.commands.core import AsyncScript
from redis.exceptions import RedisError

SOCKET_TIMEOUT_SECONDS = 1.0
MAX_CONNECTIONS = 100
# Longer than the socket timeout: a busy process is slow to free a connection, Redis is not down.
POOL_WAIT_SECONDS = 5.0
SKIP_AFTER_FAILURE_SECONDS = 5.0

logger = logging.getLogger(__name__)


class OptionalRedis:
    """For work a request can do without: a failure is skipped, not waited for again."""

    def __init__(self) -> None:
        self._skip_until = 0.0

    async def attempt[Result](self, call: Callable[[], Awaitable[Result]]) -> Result | None:
        if time.monotonic() < self._skip_until:
            return None
        try:
            return await call()
        except RedisError as error:
            logger.warning(
                "redis unavailable; protection skipped",
                extra={
                    "fields": {"error": f"{type(error).__name__}: {error} <- {error.__cause__!r}"}
                },
            )
            self._skip_until = time.monotonic() + SKIP_AFTER_FAILURE_SECONDS
            return None


def create_redis(url: str) -> Redis:
    # A blocking pool: a burst waits for a connection rather than being told Redis is down.
    pool = BlockingConnectionPool.from_url(
        url,
        max_connections=MAX_CONNECTIONS,
        timeout=POOL_WAIT_SECONDS,
        decode_responses=True,
        socket_timeout=SOCKET_TIMEOUT_SECONDS,
        socket_connect_timeout=SOCKET_TIMEOUT_SECONDS,
    )
    return Redis.from_pool(pool)


def load_script(client: Redis, source: str) -> AsyncScript:
    return client.register_script(source)
