import pytest

from src.base import signing
from src.models.order import (
    InvalidSignatureError,
    OrderStatus,
    OrderStep,
    UnreadableNotificationError,
)
from src.models.payment_notification import parse_notification
from src.service.checkout import CheckoutService
from src.service.payment_webhook import PaymentWebhookService
from tests.unit.checkout_fakes import FakeCharges, FakeInventory, FakeOrders, order

NOW = 1_000_000


def build(step: OrderStep, **changes: object) -> tuple[PaymentWebhookService, FakeOrders]:
    orders, inventory = FakeOrders(order(step, **changes)), FakeInventory()
    checkout = CheckoutService(orders, inventory, FakeCharges(), 500, 120, 30)
    return PaymentWebhookService(orders, checkout, "secret", 300, clock=lambda: NOW), orders


async def deliver(service: PaymentWebhookService, status: str, event_id: str = "e1") -> None:
    body = f'{{"event_id":"{event_id}","order_id":"ord_1","status":"{status}"}}'.encode()
    await service.handle(body, signing.sign("secret", NOW, body))


async def test_success_confirms_once() -> None:
    service, orders = build(OrderStep.AWAITING_PAYMENT)
    await deliver(service, "SUCCEEDED")
    await deliver(service, "SUCCEEDED")
    assert orders.rows["ord_1"].status is OrderStatus.CONFIRMED
    assert len(orders.events) == 1


async def test_bad_signature_touches_nothing() -> None:
    service, orders = build(OrderStep.AWAITING_PAYMENT)
    with pytest.raises(InvalidSignatureError):
        await service.handle(b"{}", signing.sign("other", NOW, b"{}"))
    assert orders.payments == set()


@pytest.mark.parametrize(
    "changes",
    [
        {"step": OrderStep.RELEASING},  # before the stock is released
        {"step": OrderStep.DONE, "status": OrderStatus.FAILED},  # and after
    ],
)
async def test_late_success_only_records_a_refund(changes: dict[str, object]) -> None:
    step = changes.pop("step")
    service, orders = build(step, **changes)  # type: ignore[arg-type]
    await deliver(service, "SUCCEEDED")
    after = orders.rows["ord_1"]
    assert (after.step, after.refund_due) == (step, True)


@pytest.mark.parametrize(
    "body",
    [
        b'{"order_id":"o","status":"MAYBE"}',
        b'{"order_id":"o","status":"SUCCEEDED","type":"payment.failed"}',
        b'{"status":"SUCCEEDED"}',
    ],
)
def test_ambiguous_bodies_are_unreadable(body: bytes) -> None:
    with pytest.raises(UnreadableNotificationError):
        parse_notification(body)


def test_a_body_without_an_event_id_is_identified_by_its_content() -> None:
    body = b'{"orderId":"o","type":"payment.failed"}'
    first, second = parse_notification(body), parse_notification(body)
    assert first == second
    assert first.event_id and not first.succeeded
