"""Tell the shopper how their order ended, once. The channel is a log entry."""

import logging
from uuid import UUID

from src.dals.notification.interface import NotificationRepository
from src.models.events import OrderEventData

logger = logging.getLogger(__name__)

CHANNEL = "log"


class NotificationService:
    def __init__(self, sent: NotificationRepository) -> None:
        self._sent = sent

    async def notify(self, event_id: UUID, order: OrderEventData) -> bool:
        """Return False if this event was already notified."""
        if not await self._sent.record(event_id, order.order_id, order.user_id, CHANNEL):
            return False
        logger.info(
            "shopper notified",
            extra={"fields": {"order_id": order.order_id, "status": order.status}},
        )
        return True
