"""Operator command: rebuild the catalog from inventory's retained events.

Run in a catalog container: python -m src.jobs.replay
"""

import asyncio
import logging
from uuid import uuid4

import httpx

from src.base.clients import HttpEventFeed
from src.base.config import CatalogSettings
from src.base.logging import configure_logging, correlation_id
from src.base.redis import create_redis
from src.dals.catalog.redis import RedisCatalogView
from src.service.catalog import CatalogService

logger = logging.getLogger("src.jobs.replay")


async def replay(settings: CatalogSettings) -> int:
    redis = create_redis(settings.redis_url)
    service = CatalogService(RedisCatalogView(redis), settings.replay_page_size)
    try:
        async with httpx.AsyncClient(
            base_url=settings.inventory_url, timeout=settings.http_timeout_seconds
        ) as client:
            feed = HttpEventFeed(client, settings.service_token.get_secret_value())
            return await service.rebuild(feed)
    finally:
        await redis.aclose()


def main() -> None:
    configure_logging("catalog-replay")
    correlation_id.set(f"replay-{uuid4().hex[:8]}")
    applied = asyncio.run(replay(CatalogSettings()))
    logger.info("catalog rebuilt", extra={"fields": {"events": applied}})


if __name__ == "__main__":
    main()
