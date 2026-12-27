"""Which products are flash products, and so have a waiting room."""

from src.base.logging import correlation_id
from src.dals.inventory.interface import FlashRegistry, InventoryRepository
from src.models.inventory import StockKey, room_name


class FlashSaleService:
    def __init__(self, repository: InventoryRepository, registry: FlashRegistry) -> None:
        self._repository = repository
        self._registry = registry

    async def set_flash(self, key: StockKey, is_flash: bool) -> None:
        await self._repository.set_flash(key, is_flash, correlation_id.get())
        await self._registry.set_flash(room_name(key), is_flash)

    async def sync(self) -> None:
        """Restore the waiting room's list from the database."""
        keys = await self._repository.flash_products()
        await self._registry.replace_flash([room_name(key) for key in keys])
