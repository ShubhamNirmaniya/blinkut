"""Token-bucket limits per shopper, per address and overall, shared through Redis."""

import logging

from fastapi import Request
from redis.asyncio import Redis

from src.base.auth import CurrentUser
from src.base.config import ProtectionSettings
from src.base.errors import busy
from src.base.redis import OptionalRedis, load_script

logger = logging.getLogger(__name__)

# Takes one token from every bucket, or from none; returns the seconds to wait (0 if taken).
_TAKE = """
local time = redis.call('TIME')
local now = time[1] + time[2] / 1000000
local wait = 0
local tokens = {}
for i, key in ipairs(KEYS) do
  local rate, burst = tonumber(ARGV[2 * i - 1]), tonumber(ARGV[2 * i])
  local state = redis.call('HMGET', key, 'tokens', 'at')
  local elapsed = math.max(0, now - (tonumber(state[2]) or now))
  tokens[i] = math.min(burst, (tonumber(state[1]) or burst) + elapsed * rate)
  if tokens[i] < 1 then wait = math.max(wait, (1 - tokens[i]) / rate) end
end
for i, key in ipairs(KEYS) do
  local rate, burst = tonumber(ARGV[2 * i - 1]), tonumber(ARGV[2 * i])
  if wait == 0 then tokens[i] = tokens[i] - 1 end
  redis.call('HSET', key, 'tokens', tokens[i], 'at', now)
  redis.call('PEXPIRE', key, math.ceil(burst / rate * 1000) + 1000)
end
return tostring(wait)
"""


class RateLimiter:
    """Fails open: if Redis is down, requests pass."""

    def __init__(self, client: Redis, scope: str, settings: ProtectionSettings) -> None:
        self._take = load_script(client, _TAKE)
        self._redis = OptionalRedis()
        self._scope = scope
        self._settings = settings

    async def wait_seconds(self, address: str, shopper: str | None = None) -> float:
        limits = self._settings
        if not limits.rate_limit_enabled:
            return 0.0
        buckets = [
            ("all", limits.overall_rate, limits.overall_burst),
            (f"address:{address}", limits.address_rate, limits.address_burst),
        ]
        if shopper is not None:
            buckets.append((f"shopper:{shopper}", limits.shopper_rate, limits.shopper_burst))
        keys = [f"limit:{self._scope}:{name}" for name, _, _ in buckets]
        args = [value for _, rate, burst in buckets for value in (rate, burst)]
        wait = await self._redis.attempt(lambda: self._take(keys=keys, args=args))
        return float(wait or 0)


def client_address(request: Request) -> str:
    """The address the gateway saw. It replaces any X-Forwarded-For the client sent."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.rsplit(",", 1)[-1].strip()
    return request.client.host if request.client else "unknown"


async def _limit(request: Request, shopper: str | None) -> None:
    limiter: RateLimiter | None = getattr(request.app.state, "limiter", None)
    if limiter is None:
        return
    wait = await limiter.wait_seconds(client_address(request), shopper)
    if wait > 0:
        logger.info(
            "rate limited",
            extra={"fields": {"user_id": shopper, "wait_seconds": round(wait, 2)}},
        )
        raise busy(wait)


async def limit_shopper(request: Request, user_id: CurrentUser) -> None:
    """Dependency for authenticated routes."""
    await _limit(request, user_id)


async def limit_address(request: Request) -> None:
    """Dependency for public routes."""
    await _limit(request, None)
