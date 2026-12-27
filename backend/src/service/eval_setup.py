"""Seeds stock and test shoppers for automated tests."""

import asyncio
import logging
from uuid import uuid4

from src.base.auth import TokenService
from src.base.logging import correlation_id
from src.dals.inventory.interface import AdmissionCounter, FlashRegistry, InventoryRepository
from src.models.inventory import EvalUser, StockKey, room_name

logger = logging.getLogger(__name__)


class EvalSetupService:
    def __init__(
        self,
        repository: InventoryRepository,
        counter: AdmissionCounter,
        registry: FlashRegistry,
        tokens: TokenService,
    ) -> None:
        self._repository = repository
        self._counter = counter
        self._registry = registry
        self._tokens = tokens

    async def setup(self, key: StockKey, stock: int, users: int) -> list[EvalUser]:
        is_flash = await self._repository.seed(key, stock, correlation_id.get())
        await self._counter.set(key, stock)
        # Without this a new product would be open until the next flash sync.
        await self._registry.set_flash(room_name(key), is_flash)
        fields = {**key._asdict(), "stock": stock, "users": users, "is_flash": is_flash}
        logger.info("stock seeded", extra={"fields": fields})
        # Signing many tokens is CPU work; keep it off the event loop.
        return await asyncio.to_thread(self._mint, users)

    def _mint(self, count: int) -> list[EvalUser]:
        ids = [f"usr_{uuid4().hex}" for _ in range(count)]
        return [EvalUser(id=user_id, token=self._tokens.issue(user_id)) for user_id in ids]
