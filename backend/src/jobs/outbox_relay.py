"""Publishes outbox rows to the queue. At least once, in outbox order."""

import logging

from src.base.sqs import MAX_BATCH, MessageQueue, OutgoingMessage
from src.dals.outbox.interface import Outbox, OutboxEvent
from src.jobs.runner import Job

logger = logging.getLogger(__name__)

BATCH_SIZE = 100
MAX_BATCHES_PER_RUN = 50
FAILURE_PAUSE_SECONDS = 1.0


def _message(event: OutboxEvent) -> OutgoingMessage:
    return OutgoingMessage(
        body=event.envelope.model_dump_json(),
        group_id=event.group_key,
        deduplication_id=str(event.envelope.event_id),
    )


class OutboxRelay:
    def __init__(self, outbox: Outbox, queue: MessageQueue) -> None:
        self._outbox = outbox
        self._queue = queue

    async def run_once(self) -> None:
        for _ in range(MAX_BATCHES_PER_RUN):
            async with self._outbox.batch(BATCH_SIZE) as batch:
                published = await self._send(batch.events)
                if published:
                    await batch.mark_published(published)
                drained = len(published) < BATCH_SIZE
            if drained:
                return

    async def _send(self, events: list[OutboxEvent]) -> list[int]:
        """Send in order; stop at the first refusal so it is retried before later events."""
        published: list[int] = []
        for start in range(0, len(events), MAX_BATCH):
            chunk = events[start : start + MAX_BATCH]
            accepted = await self._queue.send_batch([_message(event) for event in chunk])
            published.extend(chunk[index].id for index in accepted)
            for index in accepted:
                envelope = chunk[index].envelope
                fields = {"type": envelope.type.value, "event_id": str(envelope.event_id)}
                fields["for_correlation_id"] = envelope.correlation_id
                logger.debug("event published", extra={"fields": fields})
            if len(accepted) < len(chunk):
                refused = len(chunk) - len(accepted)
                logger.warning("queue refused events", extra={"fields": {"count": refused}})
                break
        return published


def outbox_relay_job(outbox: Outbox, queue: MessageQueue, interval_seconds: float) -> Job:
    relay = OutboxRelay(outbox, queue)
    return Job("outbox-relay", interval_seconds, relay.run_once, FAILURE_PAUSE_SECONDS)
