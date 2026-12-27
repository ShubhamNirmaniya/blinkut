"""Fixtures for PostgreSQL and Redis from deploy/docker-compose.data.yml.

Only tests that request them need the containers.
"""

import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from src.base.clients import HttpInventoryClient
from src.base.config import (
    CatalogSettings,
    CheckoutSettings,
    InventorySettings,
    ProtectionSettings,
)
from src.base.redis import create_redis
from src.base.sql import Database
from tests.shop import WEBHOOK_SECRET, FakePayments, Shop

BACKEND = Path(__file__).resolve().parents[1]
DB_PASSWORD = os.getenv("TEST_DB_PASSWORD", "local-only")
POSTGRES = os.getenv("TEST_POSTGRES_HOST", "127.0.0.1:55432")
REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:56379/1")
DB_NAME = "blinkut_test"
OWNER_URL = f"postgresql+asyncpg://blinkut:{DB_PASSWORD}@{POSTGRES}/{DB_NAME}"
NOTIFICATION_URL = f"postgresql+asyncpg://notification_app:{DB_PASSWORD}@{POSTGRES}/{DB_NAME}"
SERVICE_TOKEN = "test-service-token"


def inventory_settings(**overrides: object) -> InventorySettings:
    values: dict[str, object] = {
        "database_url": f"postgresql+asyncpg://inventory_app:{DB_PASSWORD}@{POSTGRES}/{DB_NAME}",
        "redis_url": REDIS_URL,
        "jwt_secret": "test-jwt-secret-of-sufficient-length",
        "service_token": SERVICE_TOKEN,
        "eval_setup_enabled": True,
    }
    return InventorySettings.model_validate(values | overrides)


# Most tests send far more than a real shopper would, and far more at once than one process takes.
UNLIMITED = ProtectionSettings(
    rate_limit_enabled=False,
    max_in_flight=100_000,
    pool_timeout_seconds=60,
    waiting_room_rate=100_000,
    waiting_room_burst=100_000,
)


async def _create_database() -> None:
    engine = create_async_engine(
        OWNER_URL.rsplit("/", 1)[0] + "/blinkut", isolation_level="AUTOCOMMIT"
    )
    async with engine.connect() as connection:
        found = await connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": DB_NAME}
        )
        if not found:
            await connection.execute(text(f"CREATE DATABASE {DB_NAME}"))
    await engine.dispose()


@pytest.fixture(scope="session")
def migrated() -> None:
    asyncio.run(_create_database())
    env = os.environ | {
        "MIGRATION_DATABASE_URL": OWNER_URL,
        "INVENTORY_DB_PASSWORD": DB_PASSWORD,
        "CHECKOUT_DB_PASSWORD": DB_PASSWORD,
        "NOTIFICATION_DB_PASSWORD": DB_PASSWORD,
    }
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=env, check=True
    )


@pytest.fixture
async def owner(migrated: None) -> AsyncIterator[Database]:
    """Owner connection on empty tables, for arranging and asserting."""
    database = Database(OWNER_URL, pool_size=2)
    async with database.transaction() as connection:
        await connection.execute(
            text("TRUNCATE inventory.outbox, inventory.reservation, inventory.stock")
        )
        await connection.execute(
            text(
                "TRUNCATE checkout.outbox, checkout.webhook_inbox, "
                "checkout.idempotency_record, checkout.orders"
            )
        )
        await connection.execute(text("TRUNCATE notification.sent"))
    yield database
    await database.close()


@pytest.fixture
async def redis(migrated: None) -> AsyncIterator[Redis]:
    client = create_redis(REDIS_URL)
    await client.flushdb()
    yield client
    await client.aclose()


async def _client_for(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", timeout=60
        ) as client:
            yield client


@pytest.fixture
async def api(owner: Database, redis: Redis) -> AsyncIterator[httpx.AsyncClient]:
    from src.main import create_inventory_app

    async for client in _client_for(create_inventory_app(inventory_settings(), "api", UNLIMITED)):
        yield client


@pytest.fixture
async def api_without_eval(owner: Database, redis: Redis) -> AsyncIterator[httpx.AsyncClient]:
    from src.main import create_inventory_app

    settings = inventory_settings(eval_setup_enabled=False)
    async for client in _client_for(create_inventory_app(settings, "api", UNLIMITED)):
        yield client


@pytest.fixture(scope="session", autouse=True)
def local_queue_credentials() -> None:
    """ElasticMQ accepts any credentials, but the client insists on having some."""
    os.environ.setdefault("AWS_ACCESS_KEY_ID", "local")
    os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "local")


@pytest.fixture
async def catalog_api(redis: Redis) -> AsyncIterator[httpx.AsyncClient]:
    from src.main import create_catalog_app

    settings = CatalogSettings(
        redis_url=REDIS_URL, inventory_url="http://inventory", service_token=SERVICE_TOKEN
    )
    async for client in _client_for(create_catalog_app(settings, "api")):
        yield client


def checkout_settings(**overrides: object) -> CheckoutSettings:
    values: dict[str, object] = {
        "database_url": f"postgresql+asyncpg://checkout_app:{DB_PASSWORD}@{POSTGRES}/{DB_NAME}",
        "jwt_secret": "test-jwt-secret-of-sufficient-length",
        "service_token": SERVICE_TOKEN,
        "payment_service_token": "test-payment-token",
        "webhook_secret": WEBHOOK_SECRET,
        "inventory_url": "http://inventory",
        "payment_url": "http://payment",
        "checkout_unit_price_minor": 500,
    }
    return CheckoutSettings.model_validate(values | overrides)


@pytest.fixture
async def shop(api: httpx.AsyncClient, owner: Database) -> AsyncIterator[Shop]:
    """Checkout wired to the real inventory service in-process, with a fake payment provider."""
    from src.main import create_checkout_app

    inventory_app = api._transport.app  # type: ignore[attr-defined]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=inventory_app), base_url="http://inventory"
    ) as internal:
        inventory = HttpInventoryClient(internal, SERVICE_TOKEN)
        payments = FakePayments()
        app = create_checkout_app(checkout_settings(), "api", inventory, payments, UNLIMITED)
        async for client in _client_for(app):
            yield Shop(api, client, owner, app.state.checkout, inventory, payments)
