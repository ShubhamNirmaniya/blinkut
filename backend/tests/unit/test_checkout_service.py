from datetime import timedelta

import pytest

from src.models.order import (
    FailureReason,
    Order,
    OrderNotFoundError,
    OrderStatus,
    OrderStep,
    ReservationUnavailableError,
)
from src.service.checkout import CheckoutService
from tests.unit.checkout_fakes import FakeCharges, FakeInventory, FakeOrders, order


def build(start: Order) -> tuple[CheckoutService, FakeOrders, FakeInventory, FakeCharges]:
    orders, inventory, charges = FakeOrders(start), FakeInventory(), FakeCharges()
    service = CheckoutService(orders, inventory, charges, 500, 120, 30)
    return service, orders, inventory, charges


async def test_holds_past_the_deadline_and_charges_price_times_quantity() -> None:
    start = order()
    service, _, inventory, charges = build(start)
    result = await service.checkout("u1", "k", "rsv_1")
    assert result.step is OrderStep.AWAITING_PAYMENT
    assert charges.amounts == [1000]
    assert inventory.hold_until == start.payment_deadline + timedelta(seconds=30)


async def test_refused_hold_is_an_error_every_time() -> None:
    service, orders, inventory, charges = build(order())
    inventory.refuse = {"hold"}
    for _ in range(2):
        with pytest.raises(ReservationUnavailableError):
            await service.checkout("u1", "k", "rsv_1")
    assert charges.amounts == []
    assert orders.events == []


async def test_inventory_down_leaves_the_order_pending() -> None:
    service, _, inventory, _ = build(order())
    inventory.down = {"hold"}
    result = await service.checkout("u1", "k", "rsv_1")
    assert (result.status, result.step) == (OrderStatus.PENDING, OrderStep.HOLDING)


@pytest.mark.parametrize(
    ("step", "reason"),
    [
        (OrderStep.HOLDING, FailureReason.CHARGE_UNAVAILABLE),
        (OrderStep.CHARGING, FailureReason.CHARGE_UNAVAILABLE),
        (OrderStep.AWAITING_PAYMENT, FailureReason.PAYMENT_TIMEOUT),
    ],
)
async def test_recovery_releases_overdue_orders(step: OrderStep, reason: FailureReason) -> None:
    service, orders, inventory, _ = build(order(step, overdue=True))
    await service.recover()
    done = orders.rows["ord_1"]
    assert (done.status, done.failure_reason) == (OrderStatus.FAILED, reason)
    assert inventory.calls == ["release"]


async def test_an_order_waiting_in_time_is_left_alone() -> None:
    service, orders, inventory, _ = build(order(OrderStep.AWAITING_PAYMENT))
    await service.recover()
    assert orders.rows["ord_1"].step is OrderStep.AWAITING_PAYMENT
    assert inventory.calls == []


async def test_nothing_to_release_still_fails_the_order() -> None:
    service, orders, inventory, _ = build(order(OrderStep.RELEASING))
    inventory.refuse = {"release"}
    await service.recover()
    assert orders.rows["ord_1"].status is OrderStatus.FAILED


async def test_only_the_owner_can_read() -> None:
    service, _, _, _ = build(order())
    assert (await service.get_order("u1", "ord_1")).id == "ord_1"
    for user, order_id in (("u2", "ord_1"), ("u1", "ord_2")):
        with pytest.raises(OrderNotFoundError):
            await service.get_order(user, order_id)
