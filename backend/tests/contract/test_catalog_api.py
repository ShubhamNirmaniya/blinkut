"""GET /api/stores/{storeId}/products."""

import httpx
from redis.asyncio import Redis

from src.dals.catalog.redis import RedisCatalogView
from tests.catalog_data import snapshot


async def test_lists_products_without_authentication(
    catalog_api: httpx.AsyncClient, redis: Redis
) -> None:
    await RedisCatalogView(redis).apply([snapshot("p2", available=0), snapshot("p1", available=7)])

    response = await catalog_api.get("/api/stores/s1/products")

    assert response.status_code == 200
    assert response.json() == {
        "store_id": "s1",
        "products": [
            {"product_id": "p1", "name": "p1", "available": 7, "is_flash": False},
            {"product_id": "p2", "name": "p2", "available": 0, "is_flash": False},
        ],
    }


async def test_unknown_store_is_an_empty_list(catalog_api: httpx.AsyncClient) -> None:
    response = await catalog_api.get("/api/stores/nowhere/products")

    assert response.status_code == 200
    assert response.json() == {"store_id": "nowhere", "products": []}


async def test_malformed_store_id_is_rejected(catalog_api: httpx.AsyncClient) -> None:
    response = await catalog_api.get("/api/stores/a:b/products")

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_request"
