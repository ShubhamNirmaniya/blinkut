import json
import time

import pytest

from src.base import signing
from tests.helpers import bearer
from tests.shop import WEBHOOK_SECRET, WEBHOOK_URL, Shop


async def test_checkout_returns_a_pending_order_and_charges_once(shop: Shop) -> None:
    reservation = await shop.reservation(qty=2)
    response = await shop.checkout(reservation)
    assert response.status_code == 200
    order = response.json()
    assert order["status"] == "PENDING"
    assert shop.payments.charges == {order["id"]: 1000}
    assert (await shop.order(order["id"])).json() == order


async def test_checkout_needs_a_token(shop: Shop) -> None:
    response = await shop.api.post(
        "/api/checkout", json={"reservation_id": "r"}, headers={"Idempotency-Key": "k"}
    )
    assert response.status_code == 401
    assert (await shop.api.get("/api/orders/ord_x")).status_code == 401


async def test_checkout_needs_an_idempotency_key(shop: Shop) -> None:
    reservation = await shop.reservation()
    response = await shop.api.post(
        "/api/checkout", json={"reservation_id": reservation}, headers=bearer(shop.tokens[0])
    )
    assert response.status_code == 400
    assert response.json()["error"] == "missing_idempotency_key"


@pytest.mark.parametrize(
    "body",
    [{}, {"reservation_id": ""}, {"reservation_id": "../x"}, {"reservation_id": "a", "b": 1}],
)
async def test_checkout_rejects_invalid_bodies(shop: Shop, body: dict[str, object]) -> None:
    await shop.reservation()
    response = await shop.api.post(
        "/api/checkout",
        json=body,
        headers=bearer(shop.tokens[0]) | {"Idempotency-Key": "k"},
    )
    assert response.status_code == 422


async def test_unknown_reservation_is_refused_on_every_repeat(shop: Shop) -> None:
    await shop.reservation()
    for _ in range(2):
        response = await shop.checkout("rsv_unknown")
        assert response.status_code == 409
        assert response.json()["error"] == "reservation_unavailable"
    assert shop.payments.calls == 0
    assert await shop.events() == []


async def test_key_reused_for_another_reservation(shop: Shop) -> None:
    reservation = await shop.reservation()
    await shop.checkout(reservation)
    response = await shop.checkout("rsv_other")
    assert response.status_code == 422
    assert response.json()["error"] == "idempotency_key_reused"


async def test_unknown_order_is_not_found(shop: Shop) -> None:
    await shop.reservation()
    assert (await shop.order("ord_missing")).status_code == 404
    assert (await shop.webhook("ord_missing")).status_code == 404


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"order_id": "o"}', b"{}"])
async def test_signed_but_unreadable_webhook(shop: Shop, body: bytes) -> None:
    header = signing.sign(WEBHOOK_SECRET, int(time.time()), body)
    response = await shop.api.post(
        WEBHOOK_URL, content=body, headers={signing.SIGNATURE_HEADER: header}
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "variant",
    [
        {"eventId": "e1", "orderId": "ID", "status": "succeeded"},
        {"id": "e2", "order_id": "ID", "type": "payment.succeeded"},
        {"order_id": "ID", "status": "SUCCEEDED"},
    ],
)
async def test_webhook_body_variants(shop: Shop, variant: dict[str, str]) -> None:
    order = (await shop.checkout(await shop.reservation())).json()
    body = json.dumps(variant).replace("ID", order["id"]).encode()
    header = signing.sign(WEBHOOK_SECRET, int(time.time()), body)
    response = await shop.api.post(
        WEBHOOK_URL, content=body, headers={signing.SIGNATURE_HEADER: header}
    )
    assert response.status_code == 200
    assert await shop.status(order["id"]) == "CONFIRMED"
