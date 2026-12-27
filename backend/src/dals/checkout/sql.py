"""PostgreSQL order repository."""

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from src.base.sql import Database
from src.dals.checkout.interface import NewOrder, PaymentRecord
from src.models.events import EventType, OrderEventData
from src.models.order import (
    UNDECIDED,
    FailureReason,
    IdempotencyKeyReusedError,
    Order,
    OrderNotFoundError,
    OrderStatus,
    OrderStep,
)

# How long a step belongs to whoever just started it, and the longest wait between retries.
STEP_LEASE_SECONDS = 5.0
MAX_RETRY_SECONDS = 30.0

_COLUMNS = (
    "id, user_id, reservation_id, amount_minor, correlation_id, status, step, "
    "payment_deadline, refund_due, failure_reason, payment_deadline <= now() AS overdue"
)
_CLAIM_KEY = text(
    """
    INSERT INTO checkout.idempotency_record (user_id, key, request_hash, order_id)
    VALUES (:user_id, :key, :request_hash, :order_id)
    ON CONFLICT (user_id, key) DO NOTHING
    RETURNING order_id
    """
)
_KEY = text(
    "SELECT request_hash, order_id FROM checkout.idempotency_record "
    "WHERE user_id = :user_id AND key = :key"
)
_POINT_KEY = text(
    "UPDATE checkout.idempotency_record SET order_id = :order_id "
    "WHERE user_id = :user_id AND key = :key"
)
_INSERT_ORDER = text(
    f"""
    INSERT INTO checkout.orders
           (id, user_id, reservation_id, correlation_id, payment_deadline, next_action_at)
    VALUES (:order_id, :user_id, :reservation_id, :correlation_id,
            now() + make_interval(secs => :deadline_seconds),
            now() + make_interval(secs => :lease))
    ON CONFLICT (user_id, reservation_id) DO NOTHING
    RETURNING {_COLUMNS}
    """
)
_BY_RESERVATION = text(
    f"SELECT {_COLUMNS} FROM checkout.orders "
    "WHERE user_id = :user_id AND reservation_id = :reservation_id"
)
_BY_ID = text(f"SELECT {_COLUMNS} FROM checkout.orders WHERE id = :id")
_MOVE = text(
    f"""
    UPDATE checkout.orders
       SET step = CAST(:to_step AS text),
           amount_minor = COALESCE(CAST(:amount AS bigint), amount_minor),
           failure_reason = COALESCE(CAST(:reason AS text), failure_reason),
           attempts = 0,
           next_action_at = CASE WHEN CAST(:to_step AS text) = 'AWAITING_PAYMENT'
                                 THEN payment_deadline
                                 ELSE now() + make_interval(secs => :lease) END,
           updated_at = now()
     WHERE id = :id AND step = ANY(CAST(:from_steps AS text[]))
    RETURNING {_COLUMNS}
    """
)
_FINISH = text(
    f"""
    UPDATE checkout.orders
       SET status = :status, step = 'DONE',
           failure_reason = COALESCE(CAST(:reason AS text), failure_reason),
           refund_due = refund_due OR :refund_due,
           updated_at = now()
     WHERE id = :id AND step = :from_step
    RETURNING {_COLUMNS}
    """
)
_FLAG_REFUND = text(
    "UPDATE checkout.orders SET refund_due = true, updated_at = now() "
    "WHERE id = :id AND (status = 'FAILED' OR step = 'RELEASING')"
)
_INBOX = text(
    "INSERT INTO checkout.webhook_inbox (event_id) VALUES (:event_id) "
    "ON CONFLICT (event_id) DO NOTHING RETURNING event_id"
)
_INSERT_EVENT = text(
    """
    INSERT INTO checkout.outbox (type, group_key, payload, correlation_id)
    VALUES (:type, :group_key, CAST(:payload AS jsonb), :correlation_id)
    """
)
_CLAIM_DUE = text(
    f"""
    UPDATE checkout.orders
       SET attempts = attempts + 1,
           next_action_at = now() + make_interval(secs => LEAST(
               CAST(:max_wait AS double precision), power(2, LEAST(attempts, 10))))
     WHERE id IN (
            SELECT id FROM checkout.orders
             WHERE step <> 'DONE' AND next_action_at <= now()
             ORDER BY next_action_at
             LIMIT :limit
               FOR UPDATE SKIP LOCKED)
    RETURNING {_COLUMNS}
    """
)


def _order(row: Any) -> Order:
    return Order.model_validate(dict(row._mapping))


async def _one(connection: AsyncConnection, statement: Any, params: dict[str, Any]) -> Order | None:
    row = (await connection.execute(statement, params)).one_or_none()
    return None if row is None else _order(row)


async def _move(
    connection: AsyncConnection,
    order_id: str,
    from_steps: tuple[OrderStep, ...],
    to_step: OrderStep,
    amount_minor: int | None = None,
    reason: FailureReason | None = None,
) -> Order | None:
    params = {
        "id": order_id,
        "from_steps": [step.value for step in from_steps],
        "to_step": to_step.value,
        "amount": amount_minor,
        "reason": reason.value if reason else None,
        "lease": STEP_LEASE_SECONDS,
    }
    return await _one(connection, _MOVE, params)


async def _emit(connection: AsyncConnection, order: Order) -> None:
    confirmed = order.status is OrderStatus.CONFIRMED
    data = OrderEventData.model_validate(
        {
            "order_id": order.id,
            "user_id": order.user_id,
            "reservation_id": order.reservation_id,
            "status": order.status.value,
            "refund_due": order.refund_due,
            "failure_reason": order.failure_reason and order.failure_reason.value,
        }
    )
    event_type = EventType.ORDER_CONFIRMED if confirmed else EventType.ORDER_FAILED
    await connection.execute(
        _INSERT_EVENT,
        {
            "type": event_type.value,
            "group_key": order.id,
            "payload": data.model_dump_json(exclude_none=True),
            "correlation_id": order.correlation_id,
        },
    )


class SqlOrderRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def create_or_get(self, new: NewOrder) -> Order:
        key = {"user_id": new.user_id, "key": new.idempotency_key}
        async with self._database.transaction() as connection:
            # The key is claimed first, so concurrent repeats queue up behind one another.
            claim = key | {"request_hash": new.request_hash, "order_id": new.order_id}
            if (await connection.execute(_CLAIM_KEY, claim)).one_or_none() is None:
                record: Any = (await connection.execute(_KEY, key)).one()
                if record.request_hash != new.request_hash:
                    raise IdempotencyKeyReusedError
                existing = await _one(connection, _BY_ID, {"id": record.order_id})
                assert existing is not None
                return existing
            params = {
                "order_id": new.order_id,
                "user_id": new.user_id,
                "reservation_id": new.reservation_id,
                "correlation_id": new.correlation_id,
                "deadline_seconds": new.deadline_seconds,
                "lease": STEP_LEASE_SECONDS,
            }
            created = await _one(connection, _INSERT_ORDER, params)
            if created is not None:
                return created
            # A different key for a reservation that already has an order.
            existing = await _one(connection, _BY_RESERVATION, params)
            assert existing is not None
            await connection.execute(_POINT_KEY, key | {"order_id": existing.id})
            return existing

    async def get(self, order_id: str) -> Order | None:
        async with self._database.transaction() as connection:
            return await _one(connection, _BY_ID, {"id": order_id})

    async def start_charging(self, order_id: str, amount_minor: int) -> Order | None:
        async with self._database.transaction() as connection:
            return await _move(
                connection,
                order_id,
                (OrderStep.HOLDING,),
                OrderStep.CHARGING,
                amount_minor=amount_minor,
            )

    async def await_payment(self, order_id: str) -> Order | None:
        async with self._database.transaction() as connection:
            return await _move(
                connection, order_id, (OrderStep.CHARGING,), OrderStep.AWAITING_PAYMENT
            )

    async def start_release(
        self, order_id: str, from_step: OrderStep, reason: FailureReason
    ) -> Order | None:
        async with self._database.transaction() as connection:
            return await _move(
                connection, order_id, (from_step,), OrderStep.RELEASING, reason=reason
            )

    async def reject(self, order_id: str) -> Order | None:
        async with self._database.transaction() as connection:
            params = {
                "id": order_id,
                "from_step": OrderStep.HOLDING.value,
                "status": OrderStatus.FAILED.value,
                "reason": FailureReason.RESERVATION_UNAVAILABLE.value,
                "refund_due": False,
            }
            return await _one(connection, _FINISH, params)

    async def complete(
        self,
        order_id: str,
        from_step: OrderStep,
        status: OrderStatus,
        reason: FailureReason | None = None,
        refund_due: bool = False,
    ) -> Order | None:
        params = {
            "id": order_id,
            "from_step": from_step.value,
            "status": status.value,
            "reason": reason.value if reason else None,
            "refund_due": refund_due,
        }
        async with self._database.transaction() as connection:
            order = await _one(connection, _FINISH, params)
            if order is not None:
                await _emit(connection, order)
            return order

    async def record_payment(self, event_id: str, order_id: str, succeeded: bool) -> PaymentRecord:
        async with self._database.transaction() as connection:
            order = await _one(connection, _BY_ID, {"id": order_id})
            if order is None:
                raise OrderNotFoundError
            if (await connection.execute(_INBOX, {"event_id": event_id})).one_or_none() is None:
                return PaymentRecord(order, moved=False)
            moved = await _move(
                connection,
                order_id,
                UNDECIDED,
                OrderStep.CONFIRMING if succeeded else OrderStep.RELEASING,
                reason=None if succeeded else FailureReason.PAYMENT_FAILED,
            )
            if moved is not None:
                return PaymentRecord(moved, moved=True)
            if succeeded:
                await connection.execute(_FLAG_REFUND, {"id": order_id})
            return PaymentRecord(order, moved=False)

    async def claim_due(self, limit: int) -> list[Order]:
        params = {"limit": limit, "max_wait": MAX_RETRY_SECONDS}
        async with self._database.transaction() as connection:
            rows = (await connection.execute(_CLAIM_DUE, params)).all()
        return [_order(row) for row in rows]
