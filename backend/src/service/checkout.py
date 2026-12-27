"""Checkout saga: hold stock, charge, then confirm or release.

The order row records the next step, so a request, a webhook or the recovery loop can each carry
it on. Every outward call is idempotent and every step change is conditional.
"""

import asyncio
import logging
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

from src.base.clients import InventoryClient, PaymentClient
from src.base.logging import correlated, correlation_id
from src.dals.checkout.interface import NewOrder, OrderRepository
from src.models.order import (
    DependencyUnavailableError,
    FailureReason,
    Order,
    OrderNotFoundError,
    OrderStatus,
    OrderStep,
    ReservationUnavailableError,
    StepRefusedError,
)

logger = logging.getLogger(__name__)

RECOVERY_BATCH = 100
RECOVERY_CONCURRENCY = 10


class CheckoutService:
    def __init__(
        self,
        orders: OrderRepository,
        inventory: InventoryClient,
        payments: PaymentClient,
        unit_price_minor: int,
        deadline_seconds: int,
        grace_seconds: int,
    ) -> None:
        self._orders = orders
        self._inventory = inventory
        self._payments = payments
        self._unit_price_minor = unit_price_minor
        self._deadline_seconds = deadline_seconds
        self._grace = timedelta(seconds=grace_seconds)

    async def checkout(self, user_id: str, idempotency_key: str, reservation_id: str) -> Order:
        order = await self._orders.create_or_get(
            NewOrder(
                order_id=f"ord_{uuid4().hex}",
                user_id=user_id,
                reservation_id=reservation_id,
                idempotency_key=idempotency_key,
                request_hash=sha256(reservation_id.encode()).hexdigest(),
                correlation_id=correlation_id.get(),
                deadline_seconds=self._deadline_seconds,
            )
        )
        with correlated(order.correlation_id):
            fields = {
                "order_id": order.id,
                "reservation_id": reservation_id,
                "user_id": user_id,
                "step": order.step.value,
            }
            # A repeat of an earlier request finds the order already under way.
            logger.info("order created", extra={"fields": fields})
        if order.step in (OrderStep.HOLDING, OrderStep.CHARGING):
            order = await self.advance(order)
        if order.failure_reason is FailureReason.RESERVATION_UNAVAILABLE:
            raise ReservationUnavailableError
        return order

    async def get_order(self, user_id: str, order_id: str) -> Order:
        order = await self._orders.get(order_id)
        if order is None or order.user_id != user_id:
            raise OrderNotFoundError
        return order

    async def advance(self, order: Order) -> Order:
        """Run steps until the order is final, awaits payment or a dependency is down."""
        with correlated(order.correlation_id):
            try:
                while (moved := await self._step(order)) is not None:
                    order = moved
                    logger.info(
                        "order advanced",
                        extra={"fields": {"order_id": order.id, "step": order.step.value}},
                    )
                    if order.step is OrderStep.DONE:
                        self._log_finished(order)
            except DependencyUnavailableError:
                logger.warning(
                    "order waits for a dependency",
                    extra={"fields": {"order_id": order.id, "step": order.step.value}},
                )
            return order

    def _log_finished(self, order: Order) -> None:
        fields = {
            "order_id": order.id,
            "status": order.status.value,
            "failure_reason": order.failure_reason and order.failure_reason.value,
            "refund_due": order.refund_due,
        }
        level = logging.WARNING if order.status is OrderStatus.FAILED else logging.INFO
        logger.log(level, "order finished", extra={"fields": fields})

    async def recover(self) -> None:
        """Time out overdue orders and finish interrupted ones."""
        limit = asyncio.Semaphore(RECOVERY_CONCURRENCY)

        async def one(order: Order) -> None:
            async with limit:
                try:
                    await self._recover(order)
                except Exception:
                    logger.exception("recovery failed", extra={"fields": {"order_id": order.id}})

        await asyncio.gather(*map(one, await self._orders.claim_due(RECOVERY_BATCH)))

    async def _recover(self, order: Order) -> None:
        reason = {
            OrderStep.HOLDING: FailureReason.CHARGE_UNAVAILABLE,
            OrderStep.CHARGING: FailureReason.CHARGE_UNAVAILABLE,
            OrderStep.AWAITING_PAYMENT: FailureReason.PAYMENT_TIMEOUT,
        }.get(order.step)
        if order.overdue and reason:
            moved = await self._orders.start_release(order.id, order.step, reason)
            if moved is None:
                return  # A payment notification got there first.
            with correlated(order.correlation_id):
                fields = {"order_id": order.id, "reason": reason.value}
                logger.warning("order deadline passed", extra={"fields": fields})
            order = moved
        await self.advance(order)

    async def _step(self, order: Order) -> Order | None:
        """Do the current step. Return the order as it now is, or None if nothing to do."""
        match order.step:
            case OrderStep.HOLDING:
                moved = await self._hold(order)
            case OrderStep.CHARGING:
                moved = await self._charge(order)
            case OrderStep.CONFIRMING:
                moved = await self._confirm(order)
            case OrderStep.RELEASING:
                moved = await self._release(order)
            case _:
                return None
        # A failed conditional update means someone else moved the order: read where to.
        return moved or await self._orders.get(order.id)

    async def _hold(self, order: Order) -> Order | None:
        try:
            qty = await self._inventory.hold(
                order.reservation_id, order.user_id, order.payment_deadline + self._grace
            )
        except StepRefusedError:
            return await self._orders.reject(order.id)
        return await self._orders.start_charging(order.id, qty * self._unit_price_minor)

    async def _charge(self, order: Order) -> Order | None:
        assert order.amount_minor is not None
        try:
            await self._payments.create_charge(order.id, order.amount_minor)
        except StepRefusedError:
            return await self._orders.start_release(
                order.id, OrderStep.CHARGING, FailureReason.CHARGE_UNAVAILABLE
            )
        return await self._orders.await_payment(order.id)

    async def _confirm(self, order: Order) -> Order | None:
        try:
            await self._inventory.confirm(order.reservation_id, order.user_id)
        except StepRefusedError:
            # Paid, but the stock is gone.
            return await self._orders.complete(
                order.id,
                OrderStep.CONFIRMING,
                OrderStatus.FAILED,
                FailureReason.RESERVATION_LOST,
                refund_due=True,
            )
        return await self._orders.complete(order.id, OrderStep.CONFIRMING, OrderStatus.CONFIRMED)

    async def _release(self, order: Order) -> Order | None:
        try:
            await self._inventory.release(order.reservation_id, order.user_id)
        except StepRefusedError:
            logger.info("nothing to release", extra={"fields": {"order_id": order.id}})
        return await self._orders.complete(order.id, OrderStep.RELEASING, OrderStatus.FAILED)
