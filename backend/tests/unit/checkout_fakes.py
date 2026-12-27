"""In-memory stand-ins for the checkout interfaces."""

from datetime import UTC, datetime, timedelta

from src.dals.checkout.interface import NewOrder, PaymentRecord
from src.models.order import (
    UNDECIDED,
    DependencyUnavailableError,
    FailureReason,
    Order,
    OrderStatus,
    OrderStep,
    StepRefusedError,
)


def order(step: OrderStep = OrderStep.HOLDING, **changes: object) -> Order:
    base = Order(
        id="ord_1",
        user_id="u1",
        reservation_id="rsv_1",
        amount_minor=None if step is OrderStep.HOLDING else 1000,
        correlation_id="corr-1",
        status=OrderStatus.PENDING,
        step=step,
        payment_deadline=datetime.now(UTC) + timedelta(minutes=2),
        refund_due=False,
        failure_reason=None,
    )
    return base.model_copy(update=changes)


class FakeOrders:
    def __init__(self, *orders: Order) -> None:
        self.rows = {item.id: item for item in orders}
        self.events: list[Order] = []
        self.payments: set[str] = set()

    def _change(
        self, order_id: str, from_steps: tuple[OrderStep, ...], **changes: object
    ) -> Order | None:
        current = self.rows[order_id]
        if current.step not in from_steps:
            return None
        self.rows[order_id] = current.model_copy(update=changes)
        return self.rows[order_id]

    async def create_or_get(self, new: NewOrder) -> Order:
        return next(iter(self.rows.values()))

    async def get(self, order_id: str) -> Order | None:
        return self.rows.get(order_id)

    async def start_charging(self, order_id: str, amount_minor: int) -> Order | None:
        return self._change(
            order_id, (OrderStep.HOLDING,), step=OrderStep.CHARGING, amount_minor=amount_minor
        )

    async def await_payment(self, order_id: str) -> Order | None:
        return self._change(order_id, (OrderStep.CHARGING,), step=OrderStep.AWAITING_PAYMENT)

    async def start_release(
        self, order_id: str, from_step: OrderStep, reason: FailureReason
    ) -> Order | None:
        return self._change(order_id, (from_step,), step=OrderStep.RELEASING, failure_reason=reason)

    async def reject(self, order_id: str) -> Order | None:
        return self._change(
            order_id,
            (OrderStep.HOLDING,),
            step=OrderStep.DONE,
            status=OrderStatus.FAILED,
            failure_reason=FailureReason.RESERVATION_UNAVAILABLE,
        )

    async def complete(
        self,
        order_id: str,
        from_step: OrderStep,
        status: OrderStatus,
        reason: FailureReason | None = None,
        refund_due: bool = False,
    ) -> Order | None:
        changes: dict[str, object] = {"step": OrderStep.DONE, "status": status}
        if reason:
            changes["failure_reason"] = reason
        if refund_due:
            changes["refund_due"] = True
        done = self._change(order_id, (from_step,), **changes)
        if done:
            self.events.append(done)
        return done

    async def record_payment(self, event_id: str, order_id: str, succeeded: bool) -> PaymentRecord:
        current = self.rows[order_id]
        if event_id in self.payments:
            return PaymentRecord(current, moved=False)
        self.payments.add(event_id)
        target = OrderStep.CONFIRMING if succeeded else OrderStep.RELEASING
        moved = self._change(order_id, UNDECIDED, step=target)
        if moved:
            return PaymentRecord(moved, moved=True)
        closing = current.status is OrderStatus.FAILED or current.step is OrderStep.RELEASING
        if succeeded and closing:
            self.rows[order_id] = current.model_copy(update={"refund_due": True})
        return PaymentRecord(current, moved=False)

    async def claim_due(self, limit: int) -> list[Order]:
        return [item for item in self.rows.values() if item.step is not OrderStep.DONE][:limit]


class FakeInventory:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.hold_until: datetime | None = None
        self.refuse: set[str] = set()
        self.down: set[str] = set()

    def _call(self, action: str) -> None:
        self.calls.append(action)
        if action in self.down:
            raise DependencyUnavailableError(action)
        if action in self.refuse:
            raise StepRefusedError(action)

    async def hold(self, reservation_id: str, user_id: str, until: datetime) -> int:
        self._call("hold")
        self.hold_until = until
        return 2

    async def confirm(self, reservation_id: str, user_id: str) -> None:
        self._call("confirm")

    async def release(self, reservation_id: str, user_id: str) -> None:
        self._call("release")


class FakeCharges:
    def __init__(self) -> None:
        self.amounts: list[int] = []

    async def create_charge(self, order_id: str, amount_minor: int) -> None:
        self.amounts.append(amount_minor)
