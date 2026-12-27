"""Signed payment notifications."""

import logging
import time
from collections.abc import Callable

from src.base import signing
from src.base.logging import correlated
from src.dals.checkout.interface import OrderRepository
from src.models.order import InvalidSignatureError
from src.models.payment_notification import parse_notification
from src.service.checkout import CheckoutService

logger = logging.getLogger(__name__)


class PaymentWebhookService:
    def __init__(
        self,
        orders: OrderRepository,
        checkout: CheckoutService,
        secret: str,
        tolerance_seconds: int,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._orders = orders
        self._checkout = checkout
        self._secret = secret
        self._tolerance_seconds = tolerance_seconds
        self._clock = clock

    async def handle(self, body: bytes, signature: str) -> None:
        if not signing.verify(
            self._secret, signature, body, self._clock(), self._tolerance_seconds
        ):
            logger.warning(
                "payment notification rejected", extra={"fields": {"reason": "bad_or_stale"}}
            )
            raise InvalidSignatureError
        event = parse_notification(body)
        record = await self._orders.record_payment(event.event_id, event.order_id, event.succeeded)
        with correlated(record.order.correlation_id):
            logger.info(
                "payment notification",
                extra={
                    "fields": {
                        "order_id": event.order_id,
                        "succeeded": event.succeeded,
                        "decided_order": record.moved,
                    }
                },
            )
        if record.moved:
            await self._checkout.advance(record.order)
