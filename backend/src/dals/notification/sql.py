"""PostgreSQL notification repository."""

from uuid import UUID

from sqlalchemy import text

from src.base.sql import Database

_RECORD = text(
    """
    INSERT INTO notification.sent (event_id, order_id, user_id, channel)
    VALUES (:event_id, :order_id, :user_id, :channel)
    ON CONFLICT (event_id) DO NOTHING
    RETURNING event_id
    """
)


class SqlNotificationRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def record(self, event_id: UUID, order_id: str, user_id: str, channel: str) -> bool:
        params = {
            "event_id": event_id,
            "order_id": order_id,
            "user_id": user_id,
            "channel": channel,
        }
        async with self._database.transaction() as connection:
            return (await connection.execute(_RECORD, params)).one_or_none() is not None
