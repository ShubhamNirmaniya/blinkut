"""Browsing keeps working when inventory or Redis is down."""

import httpx
import pytest
from redis.asyncio import Redis

from src.dals.catalog.redis import RedisCatalogView
from src.models.catalog import CatalogUnavailableError, Product
from src.service.catalog import CatalogService
from tests.catalog_data import snapshot
from tests.conftest import _client_for


class Flaky(RedisCatalogView):
    down = False

    async def products(self, store_id: str) -> list[Product]:
        if self.down:
            raise ConnectionError("redis down")
        return await super().products(store_id)


async def test_browsing_needs_no_inventory(catalog_api: httpx.AsyncClient, redis: Redis) -> None:
    await RedisCatalogView(redis).apply([snapshot()])

    response = await catalog_api.get("/api/stores/s1/products")

    assert response.status_code == 200
    assert len(response.json()["products"]) == 1


async def test_the_last_copy_is_served_while_redis_is_down(redis: Redis) -> None:
    view = Flaky(redis)
    await view.apply([snapshot(available=4)])
    now = [0.0]
    service = CatalogService(view, cache_seconds=1, clock=lambda: now[0])
    first = await service.products("s1")

    view.down, now[0] = True, 60.0

    assert await service.products("s1") == first
    with pytest.raises(CatalogUnavailableError):
        await service.products("never-seen")


async def test_the_list_is_cached_for_one_second(redis: Redis) -> None:
    view = RedisCatalogView(redis)
    now = [0.0]
    service = CatalogService(view, cache_seconds=1, clock=lambda: now[0])
    await view.apply([snapshot(available=4)])
    await service.products("s1")
    await view.apply([snapshot(available=3, version=2)])

    now[0] = 0.9
    assert (await service.products("s1")).products[0].available == 4
    now[0] = 1.1
    assert (await service.products("s1")).products[0].available == 3


async def test_nothing_cached_and_redis_down_is_busy_not_broken() -> None:
    from src.base.config import CatalogSettings
    from src.main import create_catalog_app

    settings = CatalogSettings(
        redis_url="redis://127.0.0.1:1/0", inventory_url="http://inventory", service_token="t"
    )
    async for client in _client_for(create_catalog_app(settings, "api")):
        response = await client.get("/api/stores/s1/products")

        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) >= 1
