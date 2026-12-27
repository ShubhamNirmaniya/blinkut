"""Reservation use cases."""

from datetime import datetime
from uuid import uuid4

from src.base.logging import correlation_id
from src.dals.inventory.interface import (
    AdmissionCounter,
    InventoryRepository,
    ReserveCommand,
    Settled,
)
from src.models.inventory import SoldOutError, StockKey, check_quantity


class InventoryService:
    def __init__(
        self,
        repository: InventoryRepository,
        counter: AdmissionCounter,
        ttl_seconds: int,
        max_qty: int,
    ) -> None:
        self._repository = repository
        self._counter = counter
        self._ttl_seconds = ttl_seconds
        self._max_qty = max_qty

    async def reserve(self, user_id: str, key: StockKey, qty: int) -> str:
        check_quantity(qty, self._max_qty)
        if not await self._counter.try_admit(key, qty):
            raise SoldOutError
        command = ReserveCommand(
            reservation_id=f"rsv_{uuid4().hex}",
            key=key,
            user_id=user_id,
            qty=qty,
            ttl_seconds=self._ttl_seconds,
            correlation_id=correlation_id.get(),
        )
        try:
            await self._repository.reserve(command)
        except SoldOutError:
            raise  # The counter was too high; keeping the decrement corrects it.
        except Exception:
            await self._counter.give_back(key, qty)
            raise
        return command.reservation_id

    async def hold(self, reservation_id: str, user_id: str, until: datetime) -> int:
        return await self._repository.extend_hold(reservation_id, user_id, until)

    async def confirm(self, reservation_id: str, user_id: str) -> int:
        settled = await self._repository.confirm(reservation_id, user_id, correlation_id.get())
        return settled.qty

    async def release(self, reservation_id: str, user_id: str) -> int:
        settled = await self._repository.release(reservation_id, user_id, correlation_id.get())
        await self._return_units(settled)
        return settled.qty

    async def expire_due(self) -> None:
        for freed in await self._repository.expire_due(correlation_id.get()):
            await self._counter.give_back(freed.key, freed.qty)

    async def reconcile(self) -> None:
        for key, available in await self._repository.availability():
            await self._counter.set(key, available)

    async def _return_units(self, settled: Settled) -> None:
        if settled.freed:
            await self._counter.give_back(settled.freed.key, settled.freed.qty)
