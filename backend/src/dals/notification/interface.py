"""Which events have already been notified."""

from typing import Protocol
from uuid import UUID


class NotificationRepository(Protocol):
    async def record(self, event_id: UUID, order_id: str, user_id: str, channel: str) -> bool:
        """Remember a notification; False if this event was already recorded."""
        ...
