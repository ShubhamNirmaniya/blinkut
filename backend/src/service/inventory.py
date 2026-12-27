"""Reservation use cases."""

import logging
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

logger = logging.getLogger(__name__)


def _log(message: str, **fields: object) -> None:
    logger.info(message, extra={"fields": fields})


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
        wanted = {**key._asdict(), "user_id": user_id, "qty": qty}
        if not await self._counter.try_admit(key, qty):
            _log("sold out", refused_by="counter", **wanted)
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
            _log("sold out", refused_by="database", **wanted)
            raise  # The counter was too high; keeping the decrement corrects it.
        except Exception:
            await self._counter.give_back(key, qty)
            raise
        _log("stock reserved", reservation_id=command.reservation_id, **wanted)
        return command.reservation_id

    async def hold(self, reservation_id: str, user_id: str, until: datetime) -> int:
        qty = await self._repository.extend_hold(reservation_id, user_id, until)
        _log("hold extended", reservation_id=reservation_id, until=until.isoformat())
        return qty

    async def confirm(self, reservation_id: str, user_id: str) -> int:
        settled = await self._repository.confirm(reservation_id, user_id, correlation_id.get())
        _log("reservation confirmed", reservation_id=reservation_id, qty=settled.qty)
        return settled.qty

    async def release(self, reservation_id: str, user_id: str) -> int:
        settled = await self._repository.release(reservation_id, user_id, correlation_id.get())
        await self._return_units(settled)
        _log("reservation released", reservation_id=reservation_id, qty=settled.qty)
        return settled.qty

    async def expire_due(self) -> None:
        for freed in await self._repository.expire_due(correlation_id.get()):
            _log("holds expired", qty=freed.qty, **freed.key._asdict())
            await self._counter.give_back(freed.key, freed.qty)

    async def reconcile(self) -> None:
        for key, available in await self._repository.availability():
            await self._counter.set(key, available)

    async def _return_units(self, settled: Settled) -> None:
        if settled.freed:
            await self._counter.give_back(settled.freed.key, settled.freed.qty)
