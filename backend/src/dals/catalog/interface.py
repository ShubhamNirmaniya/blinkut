"""The product list, kept in generations so it can be rebuilt while being read."""

from collections.abc import Sequence
from typing import Protocol

from src.models.catalog import Product
from src.models.events import StockSnapshot


class CatalogView(Protocol):
    async def products(self, store_id: str) -> list[Product]: ...

    async def apply(self, snapshots: Sequence[StockSnapshot]) -> None:
        """Update the live view, and any being rebuilt, where the version is newer."""
        ...

    async def start_rebuild(self) -> str:
        """Open an empty generation, or raise RebuildInProgressError."""
        ...

    async def apply_to(self, generation: str, snapshots: Sequence[StockSnapshot]) -> None: ...

    async def switch(self, generation: str) -> None:
        """Make a rebuilt generation the live one."""
        ...

    async def abandon(self, generation: str) -> None: ...
