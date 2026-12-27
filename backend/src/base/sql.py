"""Async PostgreSQL access. Tables are schema-qualified; each service has its own role."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine


class Database:
    def __init__(self, url: str, pool_size: int = 20, pool_timeout: float = 30) -> None:
        self._engine = create_async_engine(
            url, pool_size=pool_size, max_overflow=0, pool_timeout=pool_timeout
        )

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncConnection]:
        """Commit on success, roll back on any error."""
        async with self._engine.begin() as connection:
            yield connection

    async def close(self) -> None:
        await self._engine.dispose()
