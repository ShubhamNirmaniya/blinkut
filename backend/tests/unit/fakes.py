"""In-memory stand-ins for the inventory interfaces."""

from datetime import datetime

from src.dals.inventory.interface import Freed, ReserveCommand, Settled
from src.models.inventory import StockKey


class FakeRepository:
    def __init__(self) -> None:
        self.reserved: list[ReserveCommand] = []
        self.seeded: list[tuple[StockKey, int]] = []
        self.fail_with: Exception | None = None
        self.settled = Settled(qty=2, freed=Freed(StockKey("s1", "p1"), 2))
        self.expired: list[Freed] = []
        self.stock: list[tuple[StockKey, int]] = []

    async def reserve(self, command: ReserveCommand) -> None:
        if self.fail_with:
            raise self.fail_with
        self.reserved.append(command)

    async def extend_hold(self, reservation_id: str, user_id: str, until: datetime) -> int:
        return self.settled.qty

    async def confirm(self, reservation_id: str, user_id: str, correlation_id: str) -> Settled:
        return Settled(qty=self.settled.qty, freed=None)

    async def release(self, reservation_id: str, user_id: str, correlation_id: str) -> Settled:
        return self.settled

    async def expire_due(self, correlation_id: str) -> list[Freed]:
        return self.expired

    async def seed(self, key: StockKey, total: int, correlation_id: str) -> bool:
        self.seeded.append((key, total))
        return True

    async def availability(self) -> list[tuple[StockKey, int]]:
        return self.stock


class FakeCounter:
    def __init__(self, admit: bool = True) -> None:
        self.admit = admit
        self.values: dict[StockKey, int] = {}
        self.returned: list[tuple[StockKey, int]] = []

    async def try_admit(self, key: StockKey, qty: int) -> bool:
        return self.admit

    async def give_back(self, key: StockKey, qty: int) -> None:
        self.returned.append((key, qty))

    async def set(self, key: StockKey, available: int) -> None:
        self.values[key] = available


class FakeRegistry:
    def __init__(self) -> None:
        self.flash: dict[str, bool] = {}

    async def set_flash(self, room: str, is_flash: bool) -> None:
        self.flash[room] = is_flash

    async def replace_flash(self, rooms: list[str]) -> None:
        self.flash = dict.fromkeys(rooms, True)
