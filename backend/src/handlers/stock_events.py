"""Catalog consumer of stock.* events."""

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
from src.models.events import StockSnapshot
from src.service.catalog import CatalogService

logger = logging.getLogger(__name__)


async def consume_stock_events(
    queue: MessageQueue, service: CatalogService, wait_seconds: int = WAIT_SECONDS
) -> None:
    parsed = (parse(message, StockSnapshot) for message in await queue.receive(wait_seconds))
    received = [item for item in parsed if item is not None]
    if not received:
        return
    await service.stock_changed([item.data for item in received])
    for item in received:
        with correlated(item.envelope.correlation_id):
            fields = {
                "type": item.envelope.type.value,
                "store_id": item.data.store_id,
                "product_id": item.data.product_id,
                "available": item.data.available,
                "version": item.data.version,
            }
            logger.info("stock event applied", extra={"fields": fields})
    await queue.delete_batch([item.receipt_handle for item in received])


def stock_events_job(queue: MessageQueue, service: CatalogService) -> Job:
    async def run_once() -> None:
        await consume_stock_events(queue, service)

    return Job("stock-events", IDLE_SECONDS, run_once, FAILURE_PAUSE_SECONDS)
