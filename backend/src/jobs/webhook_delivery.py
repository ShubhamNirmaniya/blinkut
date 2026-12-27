"""Background delivery of signed payment webhooks."""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from src.base import signing
from src.base.http import WebhookSender
from src.base.logging import CORRELATION_HEADER, correlation_id
from src.dals.payment.interface import ChargeRepository
from src.models.payment import Charge, ChargeStatus, Outcome, PaymentEvent

logger = logging.getLogger(__name__)

_STATUS_BY_OUTCOME: dict[Outcome, ChargeStatus] = {
    Outcome.SUCCESS: ChargeStatus.SUCCEEDED,
    Outcome.FAILURE: ChargeStatus.FAILED,
}


@dataclass(frozen=True)
class DeliveryOptions:
    url: str
    secret: str
    max_attempts: int
    retry_backoff_seconds: float
    duplicate_rate: float


class WebhookDeliveryJob:
    def __init__(
        self,
        charges: ChargeRepository,
        sender: WebhookSender,
        options: DeliveryOptions,
        rng: random.Random,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._charges = charges
        self._sender = sender
        self._options = options
        self._rng = rng
        self._clock = clock
        self._sleep = sleep
        self._tasks: set[asyncio.Task[None]] = set()

    def schedule(self, charge: Charge, outcome: Outcome, delay_seconds: float) -> None:
        task = asyncio.create_task(self.deliver(charge, outcome, delay_seconds))
        self._tasks.add(task)
        task.add_done_callback(self._finished)

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def deliver(self, charge: Charge, outcome: Outcome, delay_seconds: float) -> None:
        await self._sleep(delay_seconds)
        fields = {"charge_id": charge.id, "order_id": charge.order_id}
        if outcome is Outcome.TIMEOUT:
            logger.info("webhook withheld", extra={"fields": fields})
            return

        charge.status = _STATUS_BY_OUTCOME[outcome]
        await self._charges.save(charge)
        event = PaymentEvent(order_id=charge.order_id, status=charge.status)
        body = event.model_dump_json().encode()

        for attempt in range(1, self._options.max_attempts + 1):
            charge.delivery_attempts = attempt
            charge.delivered = await self._send(body)
            await self._charges.save(charge)
            logger.info(
                "webhook attempt",
                extra={"fields": {**fields, "attempt": attempt, "delivered": charge.delivered}},
            )
            if charge.delivered:
                break
            if attempt < self._options.max_attempts:
                await self._sleep(self._options.retry_backoff_seconds * 2 ** (attempt - 1))

        if charge.delivered and self._rng.random() < self._options.duplicate_rate:
            await self._send(body)
            logger.info("webhook duplicated", extra={"fields": fields})

    async def _send(self, body: bytes) -> bool:
        # Signed per attempt so a late retry is not rejected as stale.
        headers = {
            "Content-Type": "application/json",
            signing.SIGNATURE_HEADER: signing.sign(self._options.secret, int(self._clock()), body),
            CORRELATION_HEADER: correlation_id.get(),
        }
        return await self._sender.send(self._options.url, body, headers)

    def _finished(self, task: "asyncio.Task[None]") -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("webhook delivery crashed", exc_info=task.exception())
