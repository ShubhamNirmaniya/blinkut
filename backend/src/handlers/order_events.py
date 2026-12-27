"""Notification consumer of order.* events."""

import logging

from src.base.logging import correlated
from src.base.sqs import MessageQueue
from src.handlers.consumer import (
    FAILURE_PAUSE_SECONDS,
    IDLE_SECONDS,
    WAIT_SECONDS,
    parse,
)
from src.jobs.runner import Job
from src.models.events import OrderEventData
from src.service.notification import NotificationService

logger = logging.getLogger(__name__)


async def consume_order_events(
    queue: MessageQueue, service: NotificationService, wait_seconds: int = WAIT_SECONDS
) -> None:
    handled: list[str] = []
    for message in await queue.receive(wait_seconds):
        item = parse(message, OrderEventData)
        if item is None:
            continue
        with correlated(item.envelope.correlation_id):
            try:
                await service.notify(item.envelope.event_id, item.data)
            except Exception:
                logger.exception("notification failed; the message will be redelivered")
                continue
        handled.append(item.receipt_handle)
    if handled:
        await queue.delete_batch(handled)


def order_events_job(queue: MessageQueue, service: NotificationService) -> Job:
    async def run_once() -> None:
        await consume_order_events(queue, service)

    return Job("order-events", IDLE_SECONDS, run_once, FAILURE_PAUSE_SECONDS)
