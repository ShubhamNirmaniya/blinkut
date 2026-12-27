"""The whole saga against real PostgreSQL and the real inventory service."""

import asyncio

import pytest

from tests.shop import WEBHOOK_URL, Shop


async def _pending(shop: Shop, qty: int = 1) -> str:
    return str((await shop.checkout(await shop.reservation(qty=qty))).json()["id"])


async def test_success_confirms_and_sells_the_units(shop: Shop) -> None:
    order = await _pending(shop, qty=2)
    assert (await shop.webhook(order)).status_code == 200
    assert await shop.status(order) == "CONFIRMED"
    assert await shop.stock() == (5, 0, 2)
    assert await shop.events() == ["order.confirmed"]


async def test_failure_releases_the_units_once(shop: Shop) -> None:
    order = await _pending(shop, qty=2)
    for _ in range(2):
        assert (await shop.webhook(order, "FAILED")).status_code == 200
    assert await shop.status(order) == "FAILED"
    assert await shop.stock() == (5, 0, 0)
    assert await shop.events() == ["order.failed"]


async def test_no_webhook_times_out(shop: Shop) -> None:
    order = await _pending(shop)
    await shop.pass_deadline()
    await shop.service.recover()
    assert await shop.status(order) == "FAILED"
    assert (await shop.row(order))["failure_reason"] == "payment_timeout"
    assert await shop.stock() == (5, 0, 0)


async def test_late_success_stays_failed_and_records_a_refund(shop: Shop) -> None:
    order = await _pending(shop)
    await shop.pass_deadline()
    await shop.service.recover()
    assert (await shop.webhook(order)).status_code == 200
    assert await shop.status(order) == "FAILED"
    assert (await shop.row(order))["refund_due"] is True
    assert await shop.stock() == (5, 0, 0)


async def test_success_just_after_the_deadline_is_honoured(shop: Shop) -> None:
    order = await _pending(shop)
    await shop.pass_deadline()
    await shop.webhook(order)
    await shop.service.recover()
    assert await shop.status(order) == "CONFIRMED"
    assert await shop.stock() == (5, 0, 1)


async def test_success_and_timeout_at_once_give_one_outcome(shop: Shop) -> None:
    order = await _pending(shop)
    await shop.pass_deadline()
    await asyncio.gather(shop.webhook(order), shop.service.recover())
    status = await shop.status(order)
    assert await shop.stock() == ((5, 0, 1) if status == "CONFIRMED" else (5, 0, 0))
    assert len(await shop.events()) == 1


async def test_duplicate_webhook_changes_nothing(shop: Shop) -> None:
    order = await _pending(shop)
    first = await shop.webhook(order, event_id="evt-1")
    again = await shop.webhook(order, event_id="evt-1")
    assert (first.status_code, again.status_code) == (200, 200)
    assert await shop.stock() == (5, 0, 1)
    assert await shop.events() == ["order.confirmed"]


@pytest.mark.parametrize("forged", [{"secret": "wrong"}, {"age_seconds": 600}])
async def test_bad_or_stale_signature_changes_nothing(
    shop: Shop, forged: dict[str, object]
) -> None:
    order = await _pending(shop)
    response = await shop.webhook(order, **forged)  # type: ignore[arg-type]
    assert response.status_code == 401
    assert await shop.status(order) == "PENDING"
    assert (await shop.api.post(WEBHOOK_URL, content=b"{}")).status_code == 401


async def test_repeat_with_same_key_returns_the_same_order(shop: Shop) -> None:
    reservation = await shop.reservation()
    first = (await shop.checkout(reservation)).json()
    await shop.webhook(first["id"])
    again = (await shop.checkout(reservation)).json()
    assert again == {"id": first["id"], "status": "CONFIRMED"}
    assert shop.payments.calls == 1


@pytest.mark.parametrize("keys", [["same"] * 8, [f"key-{n}" for n in range(8)]])
async def test_concurrent_checkouts_create_one_order(shop: Shop, keys: list[str]) -> None:
    reservation = await shop.reservation()
    responses = await asyncio.gather(*(shop.checkout(reservation, key) for key in keys))
    assert {response.status_code for response in responses} == {200}
    ids = {response.json()["id"] for response in responses}
    assert len(ids) == 1
    assert list(shop.payments.charges) == list(ids)


async def test_another_shopper_cannot_checkout_or_read(shop: Shop) -> None:
    reservation = await shop.reservation()
    assert (await shop.checkout(reservation, shopper=1)).status_code == 409
    own = await shop.checkout(reservation)
    assert own.status_code == 200
    assert (await shop.order(own.json()["id"], shopper=1)).status_code == 404


async def test_payment_outage_is_retried(shop: Shop) -> None:
    shop.payments.down = True
    order = await _pending(shop)
    assert (await shop.row(order))["step"] == "CHARGING"
    shop.payments.down = False
    await shop.make_due()
    await shop.service.recover()
    assert (await shop.row(order))["step"] == "AWAITING_PAYMENT"
    assert shop.payments.charges == {order: 500}


async def test_refused_charge_releases_the_units(shop: Shop) -> None:
    shop.payments.refuse = True
    order = await _pending(shop)
    assert await shop.status(order) == "FAILED"
    assert (await shop.row(order))["failure_reason"] == "charge_unavailable"
    assert await shop.stock() == (5, 0, 0)


async def test_unfinished_confirm_resumes_after_a_restart(shop: Shop) -> None:
    order = await _pending(shop)
    real = shop.inventory._client
    shop.inventory._client = type(real)(base_url="http://127.0.0.1:1")
    await shop.webhook(order)
    assert await shop.status(order) == "PENDING"
    assert (await shop.row(order))["step"] == "CONFIRMING"
    await shop.inventory._client.aclose()
    shop.inventory._client = real
    await shop.make_due()
    await shop.service.recover()
    assert await shop.status(order) == "CONFIRMED"
    assert await shop.stock() == (5, 0, 1)


async def test_lost_reservation_at_confirm_records_a_refund(shop: Shop) -> None:
    order = await _pending(shop)
    reservation = str((await shop.row(order))["reservation_id"])
    user = str((await shop.row(order))["user_id"])
    await shop.inventory.release(reservation, user)
    await shop.webhook(order)
    row = await shop.row(order)
    assert (row["status"], row["failure_reason"], row["refund_due"]) == (
        "FAILED",
        "reservation_lost",
        True,
    )


async def test_hold_outlives_the_payment_deadline(shop: Shop) -> None:
    order = await _pending(shop)
    row = await shop.row(order)
    async with shop.owner.transaction() as connection:
        from sqlalchemy import text

        expires = await connection.scalar(
            text("SELECT expires_at FROM inventory.reservation WHERE id = :id"),
            {"id": row["reservation_id"]},
        )
    assert expires >= row["payment_deadline"]  # type: ignore[operator]
