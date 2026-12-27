"""What the checkout use cases need from storage.

Every step change is conditional on the current step and returns None when someone else moved
the order first.
"""

from dataclasses import dataclass
from typing import Protocol

from src.models.order import FailureReason, Order, OrderStatus, OrderStep


@dataclass(frozen=True)
class NewOrder:
    order_id: str
    user_id: str
    reservation_id: str
    idempotency_key: str
    request_hash: str
    correlation_id: str
    deadline_seconds: int


@dataclass(frozen=True)
class PaymentRecord:
    order: Order
    moved: bool
    """True when this notification decided the order."""


class OrderRepository(Protocol):
    async def create_or_get(self, new: NewOrder) -> Order:
        """One order per key and per reservation; raise IdempotencyKeyReusedError."""
        ...

    async def get(self, order_id: str) -> Order | None: ...

    async def start_charging(self, order_id: str, amount_minor: int) -> Order | None: ...

    async def await_payment(self, order_id: str) -> Order | None: ...

    async def start_release(
        self, order_id: str, from_step: OrderStep, reason: FailureReason
    ) -> Order | None: ...

    async def reject(self, order_id: str) -> Order | None:
        """Fail an order whose stock was never held. Publishes nothing."""
        ...

    async def complete(
        self,
        order_id: str,
        from_step: OrderStep,
        status: OrderStatus,
        reason: FailureReason | None = None,
        refund_due: bool = False,
    ) -> Order | None:
        """Make the status final and record its event, together."""
        ...

    async def record_payment(self, event_id: str, order_id: str, succeeded: bool) -> PaymentRecord:
        """Apply a notification at most once; raise OrderNotFoundError."""
        ...

    async def claim_due(self, limit: int) -> list[Order]:
        """Take unfinished orders that are due, pushing their next attempt back."""
        ...
