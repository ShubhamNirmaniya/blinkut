"""Shared parsing for queue consumers."""

import logging
from dataclasses import dataclass

from pydantic import BaseModel, ValidationError

from src.base.sqs import IncomingMessage
from src.models.events import EventEnvelope

logger = logging.getLogger(__name__)

WAIT_SECONDS = 10
IDLE_SECONDS = 0.01
FAILURE_PAUSE_SECONDS = 1.0


@dataclass(frozen=True)
class Received[Data: BaseModel]:
    receipt_handle: str
    envelope: EventEnvelope
    data: Data


def parse[Data: BaseModel](message: IncomingMessage, model: type[Data]) -> Received[Data] | None:
    """An unreadable message is left on the queue, which moves it to the dead-letter queue."""
    try:
        envelope = EventEnvelope.model_validate_json(message.body)
        return Received(message.receipt_handle, envelope, model.model_validate(envelope.data))
    except ValidationError:
        logger.error("unreadable event left for the dead-letter queue")
        return None
