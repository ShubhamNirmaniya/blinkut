"""What the inventory use cases need from storage."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from src.models.inventory import StockKey


@dataclass(frozen=True)
class ReserveCommand:
    reservation_id: str
    key: StockKey
    user_id: str
    qty: int
    ttl_seconds: int
    correlation_id: str


@dataclass(frozen=True)
class Freed:
    """Units that became available again."""

    key: StockKey
    qty: int


@dataclass(frozen=True)
class Settled:
    qty: int
    freed: Freed | None


class InventoryRepository(Protocol):
    async def reserve(self, command: ReserveCommand) -> None:
        """Hold units atomically, or raise StockNotFoundError or SoldOutError."""
        ...

    async def extend_hold(self, reservation_id: str, user_id: str, until: datetime) -> int:
        """Keep a live reservation at least until `until`; return its quantity."""
        ...

    async def confirm(self, reservation_id: str, user_id: str, correlation_id: str) -> Settled: ...

    async def release(self, reservation_id: str, user_id: str, correlation_id: str) -> Settled: ...

    async def expire_due(self, correlation_id: str) -> list[Freed]: ...

    async def seed(self, key: StockKey, total: int, correlation_id: str) -> bool:
        """Replace the stock and forget its reservations; return whether it is a flash product."""
        ...

    async def availability(self) -> list[tuple[StockKey, int]]: ...

    async def set_flash(self, key: StockKey, is_flash: bool, correlation_id: str) -> None:
        """Mark or unmark a flash product, or raise StockNotFoundError."""
        ...

    async def flash_products(self) -> list[StockKey]: ...


class AdmissionCounter(Protocol):
    """A fast, approximate sold-out filter. Never the source of truth."""

    async def try_admit(self, key: StockKey, qty: int) -> bool: ...

    async def give_back(self, key: StockKey, qty: int) -> None: ...

    async def set(self, key: StockKey, available: int) -> None: ...


class FlashRegistry(Protocol):
    """Where the waiting room looks up which products are flash products."""

    async def set_flash(self, room: str, is_flash: bool) -> None: ...

    async def replace_flash(self, rooms: list[str]) -> None: ...
