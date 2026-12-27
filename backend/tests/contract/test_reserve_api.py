import httpx

from tests.conftest import SERVICE_TOKEN
from tests.helpers import bearer, reserve, seed

BODY = {"store_id": "s1", "product_id": "p1", "qty": 1}


async def test_setup_returns_users_with_tokens(api: httpx.AsyncClient) -> None:
    users = await seed(api, stock=5, users=3)
    assert len({user["id"] for user in users}) == 3
    assert all(user["token"] for user in users)


async def test_reserve_then_sold_out(api: httpx.AsyncClient) -> None:
    [user] = await seed(api, stock=1)
    first = await reserve(api, user["token"])
    assert first.status_code == 200
    assert first.json()["reservation_id"]
    second = await reserve(api, user["token"])
    assert (second.status_code, second.json()["error"]) == (409, "sold_out")


async def test_reserve_requires_a_valid_token(api: httpx.AsyncClient) -> None:
    await seed(api, stock=1)
    assert (await api.post("/api/cart/reserve", json=BODY)).status_code == 401
    assert (await reserve(api, "not-a-token")).status_code == 401


async def test_unknown_stock_and_bad_quantity(api: httpx.AsyncClient) -> None:
    [user] = await seed(api, stock=50)
    unknown = await api.post(
        "/api/cart/reserve", json={**BODY, "store_id": "nope"}, headers=bearer(user["token"])
    )
    assert unknown.status_code == 404
    for qty in (0, -1, 11, 10**12):
        assert (await reserve(api, user["token"], qty)).status_code == 422, qty


async def test_setup_again_replaces_stock_and_counter(api: httpx.AsyncClient) -> None:
    [user] = await seed(api, stock=1)
    await reserve(api, user["token"])
    assert (await reserve(api, user["token"])).status_code == 409
    [user] = await seed(api, stock=1)
    assert (await reserve(api, user["token"])).status_code == 200


async def test_setup_is_refused_when_disabled(api_without_eval: httpx.AsyncClient) -> None:
    response = await api_without_eval.post(
        "/api/eval/setup",
        json={"store_id": "s1", "product_id": "p1", "stock": 1, "users": 1},
    )
    assert response.status_code == 404


async def test_saga_steps_need_the_service_token(api: httpx.AsyncClient) -> None:
    [user] = await seed(api, stock=2)
    rid = (await reserve(api, user["token"])).json()["reservation_id"]
    url = f"/internal/reservations/{rid}/confirm"
    body = {"user_id": user["id"]}
    assert (await api.post(url, json=body, headers=bearer(user["token"]))).status_code == 401
    ok = await api.post(url, json=body, headers=bearer(SERVICE_TOKEN))
    assert (ok.status_code, ok.json()) == (200, {"qty": 1})
    other = await api.post(url, json={"user_id": "x"}, headers=bearer(SERVICE_TOKEN))
    assert other.status_code == 404
    hold = await api.post(
        f"/internal/reservations/{rid}/hold", json=body, headers=bearer(SERVICE_TOKEN)
    )
    assert hold.status_code == 422
