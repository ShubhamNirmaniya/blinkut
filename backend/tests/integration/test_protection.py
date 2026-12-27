"""Rate limits, the waiting room and shedding, against real Redis and PostgreSQL."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from redis.asyncio import Redis
from sqlalchemy import text

from src.base.config import ProtectionSettings
from src.base.sql import Database
from src.base.waiting_room import WaitingRoom
from src.dals.inventory.sql import SqlInventoryRepository
from src.models.inventory import StockKey
from src.service.flash import FlashSaleService
from tests.conftest import inventory_settings
from tests.helpers import bearer, reserve, seed, stock_row

KEY = StockKey("s1", "p1")
SLOW = 0.001  # tokens per second: nothing refills during a test


@asynccontextmanager
async def inventory_api(
    db: dict[str, object] | None = None, **protection: object
) -> AsyncIterator[httpx.AsyncClient]:
    from src.main import create_inventory_app

    app = create_inventory_app(
        inventory_settings(**(db or {})),
        "api",
        ProtectionSettings.model_validate(protection),
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", timeout=60
        ) as client:
            yield client


def assert_busy(response: httpx.Response) -> int:
    assert response.status_code == 429, response.text
    assert response.json()["error"] == "busy"
    retry_after = int(response.headers["Retry-After"])
    assert retry_after >= 1
    return retry_after


async def test_a_shopper_over_the_limit_is_told_when_to_retry(
    owner: Database, redis: Redis
) -> None:
    async with inventory_api(shopper_burst=2, shopper_rate=SLOW) as api:
        users = await seed(api, stock=10, users=2)

        assert (await reserve(api, users[0]["token"])).status_code == 200
        assert (await reserve(api, users[0]["token"])).status_code == 200
        assert_busy(await reserve(api, users[0]["token"]))
        assert (await reserve(api, users[1]["token"])).status_code == 200


async def test_an_address_over_the_limit_is_refused(owner: Database, redis: Redis) -> None:
    async with inventory_api(address_burst=1, address_rate=SLOW) as api:
        users = await seed(api, stock=10, users=2)

        async def from_address(token: str, address: str) -> httpx.Response:
            return await api.post(
                "/api/cart/reserve",
                json={"store_id": "s1", "product_id": "p1", "qty": 1},
                headers=bearer(token) | {"X-Forwarded-For": address},
            )

        assert (await from_address(users[0]["token"], "10.0.0.1")).status_code == 200
        assert_busy(await from_address(users[1]["token"], "10.0.0.1"))
        assert (await from_address(users[1]["token"], "10.0.0.2")).status_code == 200


async def test_the_overall_limit_applies_and_eval_setup_is_exempt(
    owner: Database, redis: Redis
) -> None:
    async with inventory_api(overall_burst=1, overall_rate=SLOW) as api:
        for _ in range(3):
            users = await seed(api, stock=10, users=2)

        assert (await reserve(api, users[0]["token"])).status_code == 200
        assert_busy(await reserve(api, users[1]["token"]))


async def test_flash_shoppers_are_admitted_in_arrival_order_and_keep_their_place(
    owner: Database, redis: Redis
) -> None:
    async with inventory_api(waiting_room_rate=2, waiting_room_burst=1) as api:
        users = await seed(api, stock=10, users=3)
        sales = FlashSaleService(SqlInventoryRepository(owner), WaitingRoom(redis, 2, 1))
        await sales.set_flash(KEY, True)
        first, second, third = (user["token"] for user in users)

        assert (await reserve(api, first)).status_code == 200
        assert assert_busy(await reserve(api, second)) <= assert_busy(await reserve(api, third))
        await asyncio.sleep(0.7)
        assert_busy(await reserve(api, third))
        assert (await reserve(api, second)).status_code == 200
        await asyncio.sleep(0.5)
        assert (await reserve(api, third)).status_code == 200


async def test_a_new_product_has_a_waiting_room_at_once(owner: Database, redis: Redis) -> None:
    async with inventory_api(waiting_room_rate=SLOW, waiting_room_burst=1) as api:
        users = await seed(api, stock=10, users=3)

        codes = [(await reserve(api, user["token"])).status_code for user in users]

    assert codes == [200, 429, 429]


async def test_reseeding_keeps_a_waiting_room_that_was_turned_off(
    owner: Database, redis: Redis
) -> None:
    async with inventory_api(waiting_room_rate=SLOW, waiting_room_burst=1) as api:
        await seed(api, stock=10)
        sales = FlashSaleService(SqlInventoryRepository(owner), WaitingRoom(redis, SLOW, 1))
        await sales.set_flash(KEY, False)
        users = await seed(api, stock=10, users=3)

        codes = [(await reserve(api, user["token"])).status_code for user in users]

    assert codes == [200, 200, 200]


async def test_marking_a_flash_product_tells_the_catalog(owner: Database, redis: Redis) -> None:
    async with inventory_api() as api:
        await seed(api, stock=1)
    sales = FlashSaleService(SqlInventoryRepository(owner), WaitingRoom(redis, 1, 1))

    await sales.set_flash(KEY, True)

    async with owner.transaction() as connection:
        row = (
            await connection.execute(
                text("SELECT type, payload FROM inventory.outbox ORDER BY id DESC LIMIT 1")
            )
        ).one()
    assert (row.type, row.payload["is_flash"]) == ("stock.updated", True)


async def test_excess_concurrent_requests_are_shed_not_failed(
    owner: Database, redis: Redis
) -> None:
    async with inventory_api(max_in_flight=5) as api:
        users = await seed(api, stock=100)

        responses = await asyncio.gather(*(reserve(api, users[0]["token"]) for _ in range(30)))

    codes = {response.status_code for response in responses}
    assert codes == {200, 429}
    assert_busy(next(r for r in responses if r.status_code == 429))


async def test_a_full_database_pool_sheds(owner: Database, redis: Redis) -> None:
    db: dict[str, object] = {"db_pool_size": 1}
    async with inventory_api(db, pool_timeout_seconds=0.001, shopper_burst=100) as api:
        users = await seed(api, stock=100)

        responses = await asyncio.gather(*(reserve(api, users[0]["token"]) for _ in range(30)))

    assert {response.status_code for response in responses} <= {200, 429}
    assert any(response.status_code == 429 for response in responses)


async def test_protection_stays_out_of_the_way_when_redis_is_down(owner: Database) -> None:
    async with inventory_api({"redis_url": "redis://127.0.0.1:1/0"}, shopper_burst=1) as api:
        users = await seed(api, stock=10)

        codes = [(await reserve(api, users[0]["token"])).status_code for _ in range(3)]

    assert codes == [200, 200, 200]


async def test_hammering_one_product_with_the_default_limits_never_oversells(
    owner: Database, redis: Redis
) -> None:
    async with inventory_api() as api:
        users = await seed(api, stock=20, users=200)

        responses = await asyncio.gather(
            *(reserve(api, users[n % 200]["token"]) for n in range(2_000))
        )

    codes = [response.status_code for response in responses]
    assert set(codes) <= {200, 409, 429}
    assert codes.count(200) <= 20
    assert (await stock_row(owner))[1] == codes.count(200)
