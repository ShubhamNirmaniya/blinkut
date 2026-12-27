"""Operator command: turn a product's waiting room on or off.

Run in an inventory container: python -m src.jobs.set_flash <store_id> <product_id> on|off
"""

import argparse
import asyncio
import logging
from uuid import uuid4

from src.base.config import InventorySettings, ProtectionSettings
from src.base.logging import configure_logging, correlation_id
from src.base.redis import create_redis
from src.base.sql import Database
from src.base.waiting_room import WaitingRoom
from src.dals.inventory.sql import SqlInventoryRepository
from src.models.inventory import StockKey, StockNotFoundError
from src.service.flash import FlashSaleService

logger = logging.getLogger("src.jobs.set_flash")


async def set_flash(key: StockKey, is_flash: bool) -> None:
    settings, limits = InventorySettings(), ProtectionSettings()
    database = Database(settings.database_url.get_secret_value(), pool_size=1)
    redis = create_redis(settings.redis_url)
    room = WaitingRoom(redis, limits.waiting_room_rate, limits.waiting_room_burst)
    try:
        await FlashSaleService(SqlInventoryRepository(database), room).set_flash(key, is_flash)
    finally:
        await redis.aclose()
        await database.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store_id")
    parser.add_argument("product_id")
    parser.add_argument("state", choices=("on", "off"))
    args = parser.parse_args()
    configure_logging("inventory-set-flash")
    correlation_id.set(f"set-flash-{uuid4().hex[:8]}")
    try:
        asyncio.run(set_flash(StockKey(args.store_id, args.product_id), args.state == "on"))
    except StockNotFoundError:
        parser.exit(1, "No such product in this store\n")
    logger.info(
        "flash setting changed",
        extra={
            "fields": {
                "store_id": args.store_id,
                "product_id": args.product_id,
                "is_flash": args.state == "on",
            }
        },
    )


if __name__ == "__main__":
    main()
