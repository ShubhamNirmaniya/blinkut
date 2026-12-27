"""Redis sold-out filter. Errors are swallowed: the database still enforces the stock."""

import logging

from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.base.redis import load_script
from src.models.inventory import StockKey

logger = logging.getLogger(__name__)

# A missing counter admits the request and lets the database decide.
_ADMIT = """
local left = redis.call('GET', KEYS[1])
if not left then return 1 end
if tonumber(left) < tonumber(ARGV[1]) then return 0 end
redis.call('DECRBY', KEYS[1], ARGV[1])
return 1
"""
_GIVE_BACK = """
if redis.call('EXISTS', KEYS[1]) == 1 then redis.call('INCRBY', KEYS[1], ARGV[1]) end
return 1
"""


def _name(key: StockKey) -> str:
    return f"admit:{key.store_id}:{key.product_id}"


class RedisAdmissionCounter:
    def __init__(self, client: Redis) -> None:
        self._client = client
        self._admit = load_script(client, _ADMIT)
        self._give_back = load_script(client, _GIVE_BACK)

    async def try_admit(self, key: StockKey, qty: int) -> bool:
        try:
            return bool(await self._admit(keys=[_name(key)], args=[qty]))
        except RedisError:
            logger.warning("admission counter unavailable")
            return True

    async def give_back(self, key: StockKey, qty: int) -> None:
        try:
            await self._give_back(keys=[_name(key)], args=[qty])
        except RedisError:
            logger.warning("admission counter unavailable")

    async def set(self, key: StockKey, available: int) -> None:
        try:
            await self._client.set(_name(key), available)
        except RedisError:
            logger.warning("admission counter unavailable")
