"""Event contracts. Mirrors specs/001-flash-sale-core/contracts/events.md."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class EventType(StrEnum):
    STOCK_SEEDED = "stock.seeded"
    STOCK_RESERVED = "stock.reserved"
    STOCK_CONFIRMED = "stock.confirmed"
    STOCK_RELEASED = "stock.released"
    STOCK_EXPIRED = "stock.expired"
    STOCK_UPDATED = "stock.updated"
    ORDER_CONFIRMED = "order.confirmed"
    ORDER_FAILED = "order.failed"


class StockSnapshot(BaseModel):
    """Data of every stock.* event: a full snapshot, so only the newest version matters."""

    model_config = ConfigDict(frozen=True)

    store_id: str
    product_id: str
    name: str
    is_flash: bool
    total: int = Field(ge=0)
    held: int = Field(ge=0)
    sold: int = Field(ge=0)
    available: int = Field(ge=0)
    version: int = Field(ge=1)
    reservation_id: str | None = None


class OrderEventData(BaseModel):
    model_config = ConfigDict(frozen=True)

    order_id: str
    user_id: str
    reservation_id: str
    status: Literal["CONFIRMED", "FAILED"]
    refund_due: bool
    failure_reason: (
        Literal["payment_failed", "payment_timeout", "reservation_lost", "charge_unavailable"]
        | None
    ) = None


class EventEnvelope(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: UUID = Field(default_factory=uuid4)
    type: EventType
    schema_version: Literal[1] = 1
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    correlation_id: str
    data: dict[str, Any]
