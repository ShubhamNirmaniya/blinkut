"""Catalog use cases: list products, follow stock changes, rebuild from retained events."""

import logging
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from typing import Protocol

from src.dals.catalog.interface import CatalogView
from src.models.catalog import CatalogUnavailableError, EventPage, ProductList
from src.models.events import EventEnvelope, StockSnapshot

__all__ = ["CatalogService", "EventFeed", "EventPage"]

logger = logging.getLogger(__name__)

# Store ids come from the public, so the cache is bounded.
MAX_CACHED_STORES = 2_000


class EventFeed(Protocol):
    async def page(self, after_id: int, limit: int) -> EventPage: ...


def _newest(snapshots: Sequence[StockSnapshot]) -> list[StockSnapshot]:
    """Every snapshot is complete, so only the latest one per product matters."""
    latest: dict[tuple[str, str], StockSnapshot] = {}
    for item in snapshots:
        key = (item.store_id, item.product_id)
        if key not in latest or item.version > latest[key].version:
            latest[key] = item
    return list(latest.values())


def _snapshots(events: Sequence[EventEnvelope]) -> list[StockSnapshot]:
    return [StockSnapshot.model_validate(event.data) for event in events]


class CatalogService:
    def __init__(
        self,
        view: CatalogView,
        page_size: int = 500,
        cache_seconds: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._view = view
        self._page_size = page_size
        self._cache_seconds = cache_seconds
        self._clock = clock
        self._cache: OrderedDict[str, tuple[float, ProductList]] = OrderedDict()

    async def products(self, store_id: str) -> ProductList:
        """A cached list while it is fresh; the last one read if the view cannot be."""
        cached = self._cache.get(store_id)
        if cached and self._clock() < cached[0]:
            return cached[1]
        try:
            products = await self._view.products(store_id)
        except Exception as error:
            logger.warning("catalog view unreadable", exc_info=True)
            if cached is None:
                raise CatalogUnavailableError from error
            self._remember(store_id, cached[1])
            return cached[1]
        listing = ProductList(
            store_id=store_id, products=sorted(products, key=lambda item: item.product_id)
        )
        self._remember(store_id, listing)
        return listing

    def _remember(self, store_id: str, listing: ProductList) -> None:
        self._cache[store_id] = (self._clock() + self._cache_seconds, listing)
        self._cache.move_to_end(store_id)
        if len(self._cache) > MAX_CACHED_STORES:
            self._cache.popitem(last=False)

    async def stock_changed(self, snapshots: Sequence[StockSnapshot]) -> None:
        await self._view.apply(_newest(snapshots))

    async def rebuild(self, feed: EventFeed) -> int:
        """Build a new view from the feed, then switch to it. Returns the events read."""
        generation = await self._view.start_rebuild()
        applied, after_id = 0, 0
        try:
            while True:
                page = await feed.page(after_id, self._page_size)
                if not page.events:
                    break
                await self._view.apply_to(generation, _newest(_snapshots(page.events)))
                applied += len(page.events)
                after_id = page.next_after_id
            await self._view.switch(generation)
        except Exception:
            await self._view.abandon(generation)
            raise
        return applied
