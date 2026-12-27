"""A virtual queue in front of flash products: admission in arrival order at a fixed rate.

A shopper gets a ticket on first arrival and keeps it, so retrying never loses their place.
The queue lives in Redis and is skipped if Redis is down.
"""

import logging

from fastapi import Request
from redis.asyncio import Redis

from src.base.errors import busy
from src.base.redis import OptionalRedis, load_script

logger = logging.getLogger(__name__)

FLASH_SET = "waiting:flash"
IDLE_TTL_SECONDS = 3600
MAX_RETRY_AFTER_SECONDS = 30.0

# Returns the seconds until this shopper's ticket is admitted (0 if it is).
_ENTER = """
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 0 then return '0' end
local rate, burst, ttl = tonumber(ARGV[3]), tonumber(ARGV[4]), tonumber(ARGV[5])
local time = redis.call('TIME')
local now = time[1] + time[2] / 1000000
local ticket = tonumber(redis.call('HGET', KEYS[3], ARGV[2]))
if not ticket then
  ticket = redis.call('INCR', KEYS[2])
  redis.call('HSET', KEYS[3], ARGV[2], ticket)
end
local issued = tonumber(redis.call('GET', KEYS[2]) or ticket)
local state = redis.call('HMGET', KEYS[4], 'admitted', 'at')
local elapsed = math.max(0, now - (tonumber(state[2]) or now))
-- The cap stops a quiet spell from saving up more than one burst.
local admitted = math.min((tonumber(state[1]) or burst) + elapsed * rate, issued + burst)
redis.call('HSET', KEYS[4], 'admitted', admitted, 'at', now)
for i = 2, 4 do redis.call('EXPIRE', KEYS[i], ttl) end
if ticket <= admitted then return '0' end
return tostring((ticket - admitted) / rate)
"""


class WaitingRoom:
    def __init__(self, client: Redis, rate: float, burst: int) -> None:
        self._client = client
        self._enter = load_script(client, _ENTER)
        self._redis = OptionalRedis()
        self._rate = rate
        self._burst = burst

    async def wait_seconds(self, room: str, shopper: str) -> float:
        keys = [FLASH_SET, *(f"waiting:{room}:{name}" for name in ("seq", "tickets", "gate"))]
        args: list[str | int | float] = [room, shopper, self._rate, self._burst, IDLE_TTL_SECONDS]
        wait = await self._redis.attempt(lambda: self._enter(keys=keys, args=args))
        return float(wait or 0)

    async def set_flash(self, room: str, is_flash: bool) -> None:
        """Skipped if Redis is down; the flash sync job restores the list from the database."""
        change = self._client.sadd if is_flash else self._client.srem
        await self._redis.attempt(lambda: change(FLASH_SET, room))

    async def replace_flash(self, rooms: list[str]) -> None:
        async with self._client.pipeline(transaction=True) as pipeline:
            pipeline.delete(FLASH_SET)
            if rooms:
                pipeline.sadd(FLASH_SET, *rooms)
            await pipeline.execute()


async def enter_waiting_room(request: Request, room: str, shopper: str) -> None:
    """Raise 429 until it is this shopper's turn. Products that are not flash pass."""
    waiting_room: WaitingRoom | None = getattr(request.app.state, "waiting_room", None)
    if waiting_room is None:
        return
    wait = await waiting_room.wait_seconds(room, shopper)
    if wait > 0:
        fields = {"room": room, "user_id": shopper, "wait_seconds": round(wait, 2)}
        logger.info("queued in waiting room", extra={"fields": fields})
        raise busy(min(wait, MAX_RETRY_AFTER_SECONDS))
