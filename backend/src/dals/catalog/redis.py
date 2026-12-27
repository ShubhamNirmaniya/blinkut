"""Redis catalog view: one hash per generation and store, product id to JSON."""

from collections.abc import Sequence

from redis.asyncio import Redis

from src.base.redis import load_script
from src.models.catalog import Product, RebuildInProgressError
from src.models.events import StockSnapshot

CURRENT = "catalog:current"
BUILDING = "catalog:building"
SEQUENCE = "catalog:generation_seq"
# A rebuild that dies without cleaning up stops blocking the next one after this long.
REBUILD_TTL_SECONDS = 3600

# ARGV[1] names one generation, or is empty for the live view and any being rebuilt.
_APPLY = """
local targets = {}
if ARGV[1] == '' then
  targets[1] = redis.call('GET', KEYS[1]) or '0'
  local building = redis.call('GET', KEYS[2])
  if building then targets[2] = building end
else
  targets[1] = ARGV[1]
end
for i = 2, #ARGV, 4 do
  for _, generation in ipairs(targets) do
    local key = 'catalog:' .. generation .. ':' .. ARGV[i]
    local old = redis.call('HGET', key, ARGV[i + 1])
    if not old or cjson.decode(old).version < tonumber(ARGV[i + 3]) then
      redis.call('HSET', key, ARGV[i + 1], ARGV[i + 2])
    end
  end
end
"""
# One script, so a switch between the two reads cannot produce an empty list.
_READ = """
local generation = redis.call('GET', KEYS[1]) or '0'
return redis.call('HVALS', 'catalog:' .. generation .. ':' .. ARGV[1])
"""
_SWITCH = """
if redis.call('GET', KEYS[2]) ~= ARGV[1] then return false end
local previous = redis.call('GET', KEYS[1]) or '0'
redis.call('SET', KEYS[1], ARGV[1])
redis.call('DEL', KEYS[2])
return previous
"""


class _Entry(Product):
    version: int


class RedisCatalogView:
    def __init__(self, client: Redis) -> None:
        self._client = client
        self._apply = load_script(client, _APPLY)
        self._read = load_script(client, _READ)
        self._switch = load_script(client, _SWITCH)

    async def products(self, store_id: str) -> list[Product]:
        rows = await self._read(keys=[CURRENT], args=[store_id])
        entries = (_Entry.model_validate_json(row) for row in rows)
        return [Product.model_validate(entry.model_dump(exclude={"version"})) for entry in entries]

    async def apply(self, snapshots: Sequence[StockSnapshot]) -> None:
        await self._write("", snapshots)

    async def apply_to(self, generation: str, snapshots: Sequence[StockSnapshot]) -> None:
        await self._write(generation, snapshots)

    async def _write(self, generation: str, snapshots: Sequence[StockSnapshot]) -> None:
        if not snapshots:
            return
        args: list[str | int] = [generation]
        for item in snapshots:
            entry = _Entry.model_validate(item.model_dump())
            args += [item.store_id, item.product_id, entry.model_dump_json(), item.version]
        await self._apply(keys=[CURRENT, BUILDING], args=args)

    async def start_rebuild(self) -> str:
        generation = str(await self._client.incr(SEQUENCE))
        if not await self._client.set(BUILDING, generation, nx=True, ex=REBUILD_TTL_SECONDS):
            raise RebuildInProgressError
        return generation

    async def switch(self, generation: str) -> None:
        previous = await self._switch(keys=[CURRENT, BUILDING], args=[generation])
        if previous is None:
            raise RebuildInProgressError
        await self._drop(str(previous))

    async def abandon(self, generation: str) -> None:
        if await self._client.get(BUILDING) == generation:
            await self._client.delete(BUILDING)
        await self._drop(generation)

    async def _drop(self, generation: str) -> None:
        async for key in self._client.scan_iter(match=f"catalog:{generation}:*"):
            await self._client.unlink(key)
