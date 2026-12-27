"""PostgreSQL inventory repository.

Lock order is always stock row, then reservation rows. Outbox rows are written while the stock
row is locked, so their ids follow commit order for each product.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.base.sql import Database
from src.dals.inventory.interface import Freed, ReserveCommand, Settled
from src.models.events import EventType, StockSnapshot
from src.models.inventory import (
    ReservationNotFoundError,
    ReservationNotHeldError,
    ReservationStatus,
    SoldOutError,
    StockKey,
    StockNotFoundError,
    Transition,
    transition,
)

EXPIRY_BATCH_PRODUCTS = 500

_RESERVE = text(
    """
    WITH s AS (
        UPDATE inventory.stock
           SET held = held + :qty, version = version + 1
         WHERE store_id = :store_id AND product_id = :product_id
           AND held + sold + :qty <= total
        RETURNING *
    ), r AS (
        INSERT INTO inventory.reservation
               (id, store_id, product_id, user_id, qty, expires_at)
        SELECT :reservation_id, store_id, product_id, :user_id, :qty,
               now() + make_interval(secs => :ttl_seconds)
          FROM s
        RETURNING id
    ), o AS (
        INSERT INTO inventory.outbox (type, group_key, payload, correlation_id)
        SELECT :event_type, store_id || ':' || product_id,
               jsonb_build_object(
                   'store_id', store_id, 'product_id', product_id, 'name', name,
                   'is_flash', is_flash, 'total', total, 'held', held, 'sold', sold,
                   'available', total - held - sold, 'version', version,
                   'reservation_id', CAST(:reservation_id AS text)),
               :correlation_id
          FROM s
    )
    SELECT id FROM r
    """
)
_STOCK_EXISTS = text(
    "SELECT 1 FROM inventory.stock WHERE store_id = :store_id AND product_id = :product_id"
)
_LOCK_STOCK = text(
    "SELECT 1 FROM inventory.stock "
    "WHERE store_id = :store_id AND product_id = :product_id FOR UPDATE"
)
_OWNED_STOCK_KEY = text(
    "SELECT store_id, product_id FROM inventory.reservation WHERE id = :id AND user_id = :user_id"
)
_RESERVATION = text("SELECT status, qty FROM inventory.reservation WHERE id = :id")
_SET_STATUS = text("UPDATE inventory.reservation SET status = :status WHERE id = :id")
_EXTEND = text(
    """
    UPDATE inventory.reservation SET expires_at = GREATEST(expires_at, :until)
     WHERE id = :id AND status = 'HELD' AND expires_at > now()
    RETURNING qty
    """
)
_MOVE_UNITS = text(
    """
    UPDATE inventory.stock
       SET held = held - :from_held, sold = sold + :to_sold, version = version + 1
     WHERE store_id = :store_id AND product_id = :product_id
    RETURNING *
    """
)
_DUE_PRODUCTS = text(
    """
    SELECT DISTINCT store_id, product_id FROM inventory.reservation
     WHERE status = 'HELD' AND expires_at <= now()
     LIMIT :limit
    """
)
_EXPIRE = text(
    """
    UPDATE inventory.reservation SET status = 'EXPIRED'
     WHERE store_id = :store_id AND product_id = :product_id
       AND status = 'HELD' AND expires_at <= now()
    RETURNING qty
    """
)
_SEED = text(
    """
    INSERT INTO inventory.stock AS s (store_id, product_id, name, total)
    VALUES (:store_id, :product_id, :product_id, :total)
    ON CONFLICT (store_id, product_id)
    DO UPDATE SET total = :total, held = 0, sold = 0, version = s.version + 1
    RETURNING *
    """
)
_DELETE_RESERVATIONS = text(
    "DELETE FROM inventory.reservation WHERE store_id = :store_id AND product_id = :product_id"
)
_INSERT_EVENT = text(
    """
    INSERT INTO inventory.outbox (type, group_key, payload, correlation_id)
    VALUES (:type, :group_key, CAST(:payload AS jsonb), :correlation_id)
    """
)
_AVAILABILITY = text(
    "SELECT store_id, product_id, total - held - sold AS available FROM inventory.stock"
)
_SET_FLASH = text(
    """
    UPDATE inventory.stock SET is_flash = :is_flash, version = version + 1
     WHERE store_id = :store_id AND product_id = :product_id
    RETURNING *
    """
)
_FLASH = text("SELECT store_id, product_id FROM inventory.stock WHERE is_flash")


async def _emit(
    connection: AsyncConnection,
    event_type: EventType,
    stock: Any,
    correlation_id: str,
    reservation_id: str | None = None,
) -> None:
    snapshot = StockSnapshot(
        store_id=stock.store_id,
        product_id=stock.product_id,
        name=stock.name,
        is_flash=stock.is_flash,
        total=stock.total,
        held=stock.held,
        sold=stock.sold,
        available=stock.total - stock.held - stock.sold,
        version=stock.version,
        reservation_id=reservation_id,
    )
    await connection.execute(
        _INSERT_EVENT,
        {
            "type": event_type.value,
            "group_key": f"{stock.store_id}:{stock.product_id}",
            "payload": snapshot.model_dump_json(),
            "correlation_id": correlation_id,
        },
    )


class SqlInventoryRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def reserve(self, command: ReserveCommand) -> None:
        key = command.key._asdict()
        async with self._database.transaction() as connection:
            result = await connection.execute(
                _RESERVE,
                key
                | {
                    "reservation_id": command.reservation_id,
                    "user_id": command.user_id,
                    "qty": command.qty,
                    "ttl_seconds": command.ttl_seconds,
                    "correlation_id": command.correlation_id,
                    "event_type": EventType.STOCK_RESERVED.value,
                },
            )
            if result.one_or_none() is not None:
                return
            exists = (await connection.execute(_STOCK_EXISTS, key)).one_or_none()
        if exists is None:
            raise StockNotFoundError
        raise SoldOutError

    async def _lock_owned(
        self, connection: AsyncConnection, reservation_id: str, user_id: str
    ) -> StockKey:
        """Lock the stock row behind a reservation the user owns."""
        params = {"id": reservation_id, "user_id": user_id}
        row: Any = (await connection.execute(_OWNED_STOCK_KEY, params)).one_or_none()
        if row is None:
            raise ReservationNotFoundError
        key = StockKey(row.store_id, row.product_id)
        await connection.execute(_LOCK_STOCK, key._asdict())
        return key

    async def extend_hold(self, reservation_id: str, user_id: str, until: datetime) -> int:
        async with self._database.transaction() as connection:
            await self._lock_owned(connection, reservation_id, user_id)
            params = {"id": reservation_id, "until": until}
            row: Any = (await connection.execute(_EXTEND, params)).one_or_none()
            if row is None:
                raise ReservationNotHeldError
            return int(row.qty)

    async def confirm(self, reservation_id: str, user_id: str, correlation_id: str) -> Settled:
        return await self._settle(
            reservation_id, user_id, correlation_id, ReservationStatus.CONFIRMED
        )

    async def release(self, reservation_id: str, user_id: str, correlation_id: str) -> Settled:
        return await self._settle(
            reservation_id, user_id, correlation_id, ReservationStatus.RELEASED
        )

    async def _settle(
        self,
        reservation_id: str,
        user_id: str,
        correlation_id: str,
        target: ReservationStatus,
    ) -> Settled:
        sold = target is ReservationStatus.CONFIRMED
        async with self._database.transaction() as connection:
            key = await self._lock_owned(connection, reservation_id, user_id)
            params = {"id": reservation_id}
            row: Any = (await connection.execute(_RESERVATION, params)).one_or_none()
            if row is None:
                raise ReservationNotFoundError
            decision = transition(ReservationStatus(row.status), target)
            if decision is Transition.REFUSED:
                raise ReservationNotHeldError
            qty = int(row.qty)
            if decision is Transition.ALREADY_DONE:
                return Settled(qty=qty, freed=None)
            await connection.execute(_SET_STATUS, {"status": target.value, **params})
            move = key._asdict() | {"from_held": qty, "to_sold": qty if sold else 0}
            stock = (await connection.execute(_MOVE_UNITS, move)).one()
            event_type = EventType.STOCK_CONFIRMED if sold else EventType.STOCK_RELEASED
            await _emit(connection, event_type, stock, correlation_id, reservation_id)
        return Settled(qty=qty, freed=None if sold else Freed(key, qty))

    async def expire_due(self, correlation_id: str) -> list[Freed]:
        """One transaction per product, so a mass expiry stays quick."""
        async with self._database.transaction() as connection:
            due = (await connection.execute(_DUE_PRODUCTS, {"limit": EXPIRY_BATCH_PRODUCTS})).all()
        freed: list[Freed] = []
        for row in due:
            key = StockKey(row.store_id, row.product_id)
            async with self._database.transaction() as connection:
                await connection.execute(_LOCK_STOCK, key._asdict())
                expired = (await connection.execute(_EXPIRE, key._asdict())).all()
                qty = sum(item.qty for item in expired)
                if not qty:
                    continue
                move = key._asdict() | {"from_held": qty, "to_sold": 0}
                stock = (await connection.execute(_MOVE_UNITS, move)).one()
                await _emit(connection, EventType.STOCK_EXPIRED, stock, correlation_id)
            freed.append(Freed(key, qty))
        return freed

    async def seed(self, key: StockKey, total: int, correlation_id: str) -> bool:
        async with self._database.transaction() as connection:
            params = key._asdict()
            stock = (await connection.execute(_SEED, params | {"total": total})).one()
            await connection.execute(_DELETE_RESERVATIONS, params)
            await _emit(connection, EventType.STOCK_SEEDED, stock, correlation_id)
        return bool(stock.is_flash)

    async def availability(self) -> list[tuple[StockKey, int]]:
        async with self._database.transaction() as connection:
            rows = (await connection.execute(_AVAILABILITY)).all()
        return [(StockKey(row.store_id, row.product_id), row.available) for row in rows]

    async def set_flash(self, key: StockKey, is_flash: bool, correlation_id: str) -> None:
        async with self._database.transaction() as connection:
            params = key._asdict() | {"is_flash": is_flash}
            stock = (await connection.execute(_SET_FLASH, params)).one_or_none()
            if stock is None:
                raise StockNotFoundError
            await _emit(connection, EventType.STOCK_UPDATED, stock, correlation_id)

    async def flash_products(self) -> list[StockKey]:
        async with self._database.transaction() as connection:
            rows = (await connection.execute(_FLASH)).all()
        return [StockKey(row.store_id, row.product_id) for row in rows]
