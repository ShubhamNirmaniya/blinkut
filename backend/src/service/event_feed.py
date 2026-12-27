"""The retained events a catalog replay reads."""

from src.dals.outbox.interface import EventLog
from src.models.catalog import EventPage


class EventFeedService:
    def __init__(self, log: EventLog) -> None:
        self._log = log

    async def page(self, after_id: int, limit: int) -> EventPage:
        events = await self._log.after(after_id, limit)
        return EventPage(
            events=[event.envelope for event in events],
            next_after_id=events[-1].id if events else after_id,
        )
