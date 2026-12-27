"""Shared test actions."""

import httpx
from sqlalchemy import text

from src.base.sql import Database


async def seed(api: httpx.AsyncClient, stock: int, users: int = 1) -> list[dict[str, str]]:
    response = await api.post(
        "/api/eval/setup",
        json={"store_id": "s1", "product_id": "p1", "stock": stock, "users": users},
    )
    assert response.status_code == 200, response.text
    result: list[dict[str, str]] = response.json()["users"]
    return result


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def reserve(api: httpx.AsyncClient, token: str, qty: int = 1) -> httpx.Response:
    return await api.post(
        "/api/cart/reserve",
        json={"store_id": "s1", "product_id": "p1", "qty": qty},
        headers=bearer(token),
    )


async def stock_row(owner: Database) -> tuple[int, int, int]:
    """(total, held, sold) of the seeded product."""
    async with owner.transaction() as connection:
        row = (
            await connection.execute(text("SELECT total, held, sold FROM inventory.stock"))
        ).one()
    return row.total, row.held, row.sold
