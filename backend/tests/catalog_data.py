"""Stock snapshots for catalog tests."""

from src.models.events import StockSnapshot


def snapshot(
    product_id: str = "p1", available: int = 5, version: int = 1, store_id: str = "s1"
) -> StockSnapshot:
    return StockSnapshot(
        store_id=store_id,
        product_id=product_id,
        name=product_id,
        is_flash=False,
        total=available,
        held=0,
        sold=0,
        available=available,
        version=version,
    )
