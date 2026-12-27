"""Entry point and routing. SERVICE_NAME and PROCESS_ROLE choose what a process runs.

Run: python -m uvicorn src.main:create_app --factory
"""

import random
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import httpx
from fastapi import FastAPI, status

from src.base.auth import TokenService
from src.base.backpressure import install_backpressure
from src.base.clients import (
    HttpInventoryClient,
    HttpPaymentClient,
    InventoryClient,
    PaymentClient,
)
from src.base.config import (
    CatalogSettings,
    CheckoutSettings,
    InventorySettings,
    NotificationSettings,
    PaymentSettings,
    ProcessRole,
    ProcessSettings,
    ProtectionSettings,
    SqsSettings,
)
from src.base.errors import ErrorMap, install_error_handling
from src.base.http import HttpxWebhookSender
from src.base.logging import configure_logging
from src.base.rate_limit import RateLimiter
from src.base.redis import create_redis
from src.base.sql import Database
from src.base.sqs import open_queue
from src.base.waiting_room import WaitingRoom
from src.dals.catalog.redis import RedisCatalogView
from src.dals.checkout.sql import SqlOrderRepository
from src.dals.inventory.admission import RedisAdmissionCounter
from src.dals.inventory.sql import SqlInventoryRepository
from src.dals.notification.sql import SqlNotificationRepository
from src.dals.outbox.sql import SqlOutbox
from src.dals.payment.memory import InMemoryChargeRepository
from src.handlers.order_events import order_events_job
from src.handlers.stock_events import stock_events_job
from src.jobs.expiry import expiry_job
from src.jobs.flash_sync import flash_sync_job
from src.jobs.outbox_relay import outbox_relay_job
from src.jobs.reconcile import reconcile_job
from src.jobs.runner import JobRunner
from src.jobs.saga_recovery import saga_recovery_job
from src.jobs.webhook_delivery import DeliveryOptions, WebhookDeliveryJob
from src.models.inventory import (
    InvalidQuantityError,
    ReservationNotFoundError,
    ReservationNotHeldError,
    SoldOutError,
    StockNotFoundError,
)
from src.models.order import (
    IdempotencyKeyReusedError,
    InvalidSignatureError,
    OrderNotFoundError,
    ReservationUnavailableError,
    UnreadableNotificationError,
)
from src.routers import catalog as catalog_router
from src.routers import checkout as checkout_router
from src.routers import eval as eval_router
from src.routers import inventory as inventory_router
from src.routers import payment_router
from src.service.catalog import CatalogService
from src.service.checkout import CheckoutService
from src.service.eval_setup import EvalSetupService
from src.service.event_feed import EventFeedService
from src.service.flash import FlashSaleService
from src.service.inventory import InventoryService
from src.service.notification import NotificationService
from src.service.payment_service import (
    ChargeConflictError,
    ChargeNotFoundError,
    OutcomePolicy,
    PaymentService,
)
from src.service.payment_webhook import PaymentWebhookService

INVENTORY_ERRORS: ErrorMap = {
    StockNotFoundError: (status.HTTP_404_NOT_FOUND, "stock_not_found", "No such product here"),
    SoldOutError: (status.HTTP_409_CONFLICT, "sold_out", "Not enough stock"),
    ReservationNotFoundError: (
        status.HTTP_404_NOT_FOUND,
        "reservation_not_found",
        "No such reservation",
    ),
    ReservationNotHeldError: (
        status.HTTP_409_CONFLICT,
        "reservation_not_held",
        "The reservation is no longer held",
    ),
    InvalidQuantityError: (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "invalid_request",
        "Quantity is out of range",
    ),
}
CHECKOUT_ERRORS: ErrorMap = {
    OrderNotFoundError: (status.HTTP_404_NOT_FOUND, "order_not_found", "No such order"),
    ReservationUnavailableError: (
        status.HTTP_409_CONFLICT,
        "reservation_unavailable",
        "The reservation cannot be checked out",
    ),
    IdempotencyKeyReusedError: (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "idempotency_key_reused",
        "This Idempotency-Key was used for another reservation",
    ),
    InvalidSignatureError: (
        status.HTTP_401_UNAUTHORIZED,
        "invalid_signature",
        "The signature is missing, wrong or stale",
    ),
    UnreadableNotificationError: (
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "invalid_request",
        "The order or the payment outcome cannot be determined",
    ),
}
PAYMENT_ERRORS: ErrorMap = {
    ChargeConflictError: (
        status.HTTP_409_CONFLICT,
        "charge_conflict",
        "This order already has a charge for a different amount",
    ),
    ChargeNotFoundError: (status.HTTP_404_NOT_FOUND, "charge_not_found", "No such charge"),
}

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def _base_app(
    title: str,
    errors: ErrorMap,
    lifespan: Lifespan,
    protection: ProtectionSettings | None = None,
) -> FastAPI:
    app = FastAPI(title=title, version="1.0.0", lifespan=lifespan)
    if protection:
        # Added first, so that refusals still pass through the correlation id middleware.
        install_backpressure(app, protection.max_in_flight, protection.retry_after_seconds)
    install_error_handling(app, errors)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


def create_inventory_app(
    settings: InventorySettings,
    role: ProcessRole,
    protection: ProtectionSettings | None = None,
) -> FastAPI:
    configure_logging(f"inventory-{role}")
    limits = protection or ProtectionSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = Database(
            settings.database_url.get_secret_value(),
            settings.db_pool_size,
            limits.pool_timeout_seconds,
        )
        redis = create_redis(settings.redis_url)
        waiting_room = WaitingRoom(redis, limits.waiting_room_rate, limits.waiting_room_burst)
        app.state.limiter = RateLimiter(redis, "inventory", limits)
        app.state.waiting_room = waiting_room
        repository = SqlInventoryRepository(database)
        counter = RedisAdmissionCounter(redis)
        tokens = TokenService(settings.jwt_secret.get_secret_value(), settings.token_ttl_seconds)
        inventory = InventoryService(
            repository,
            counter,
            settings.reservation_ttl_seconds,
            settings.max_reservation_qty,
        )
        app.state.tokens = tokens
        app.state.service_token = settings.service_token.get_secret_value()
        app.state.inventory = inventory
        app.state.eval_setup = EvalSetupService(repository, counter, waiting_room, tokens)
        outbox = SqlOutbox(database, "inventory")
        app.state.event_feed = EventFeedService(outbox)
        try:
            if role == "worker":
                sqs = SqsSettings()
                async with open_queue(
                    sqs.inventory_events_queue, sqs.aws_region, sqs.sqs_endpoint_url
                ) as queue:
                    jobs = [
                        expiry_job(inventory, settings.expiry_interval_seconds),
                        reconcile_job(inventory, settings.reconcile_interval_seconds),
                        flash_sync_job(
                            FlashSaleService(repository, waiting_room),
                            settings.reconcile_interval_seconds,
                        ),
                        outbox_relay_job(outbox, queue, sqs.relay_interval_seconds),
                    ]
                    async with JobRunner(jobs):
                        yield
            else:
                yield
        finally:
            await redis.aclose()
            await database.close()

    app = _base_app("Blinkut inventory", INVENTORY_ERRORS, lifespan, limits)
    if role == "api":
        app.include_router(inventory_router.public)
        app.include_router(inventory_router.internal)
        app.include_router(inventory_router.events)
        if settings.eval_setup_enabled:
            app.include_router(eval_router.router)
    return app


def create_checkout_app(
    settings: CheckoutSettings,
    role: ProcessRole,
    inventory: InventoryClient | None = None,
    payments: PaymentClient | None = None,
    protection: ProtectionSettings | None = None,
) -> FastAPI:
    """`inventory` and `payments` replace the HTTP clients in tests."""
    configure_logging(f"checkout-{role}")
    limits = protection or ProtectionSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = Database(
            settings.database_url.get_secret_value(),
            settings.db_pool_size,
            limits.pool_timeout_seconds,
        )
        redis = create_redis(settings.redis_url) if settings.redis_url else None
        app.state.limiter = RateLimiter(redis, "checkout", limits) if redis else None
        timeout = settings.http_timeout_seconds
        async with (
            httpx.AsyncClient(base_url=settings.inventory_url, timeout=timeout) as to_inventory,
            httpx.AsyncClient(base_url=settings.payment_url, timeout=timeout) as to_payment,
        ):
            orders = SqlOrderRepository(database)
            service = CheckoutService(
                orders,
                inventory
                or HttpInventoryClient(to_inventory, settings.service_token.get_secret_value()),
                payments
                or HttpPaymentClient(to_payment, settings.payment_service_token.get_secret_value()),
                settings.checkout_unit_price_minor,
                settings.payment_deadline_seconds,
                settings.hold_grace_seconds,
            )
            # Checkout only verifies tokens, so their lifetime is not its concern.
            app.state.tokens = TokenService(settings.jwt_secret.get_secret_value(), 0)
            app.state.checkout = service
            app.state.payment_webhook = PaymentWebhookService(
                orders,
                service,
                settings.webhook_secret.get_secret_value(),
                settings.webhook_tolerance_seconds,
            )
            try:
                if role == "worker":
                    sqs = SqsSettings()
                    async with open_queue(
                        sqs.order_events_queue, sqs.aws_region, sqs.sqs_endpoint_url
                    ) as queue:
                        outbox = SqlOutbox(database, "checkout")
                        jobs = [
                            saga_recovery_job(service, settings.recovery_interval_seconds),
                            outbox_relay_job(outbox, queue, sqs.relay_interval_seconds),
                        ]
                        async with JobRunner(jobs):
                            yield
                else:
                    yield
            finally:
                if redis:
                    await redis.aclose()
                await database.close()

    app = _base_app("Blinkut checkout", CHECKOUT_ERRORS, lifespan, limits)
    if role == "api":
        app.include_router(checkout_router.router)
    return app


def create_catalog_app(
    settings: CatalogSettings,
    role: ProcessRole,
    protection: ProtectionSettings | None = None,
) -> FastAPI:
    configure_logging(f"catalog-{role}")
    limits = protection or ProtectionSettings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        redis = create_redis(settings.redis_url)
        catalog = CatalogService(
            RedisCatalogView(redis), settings.replay_page_size, limits.catalog_cache_seconds
        )
        app.state.catalog = catalog
        app.state.limiter = RateLimiter(redis, "catalog", limits)
        try:
            if role == "worker":
                sqs = SqsSettings()
                async with (
                    open_queue(
                        sqs.inventory_events_queue, sqs.aws_region, sqs.sqs_endpoint_url
                    ) as queue,
                    JobRunner([stock_events_job(queue, catalog)]),
                ):
                    yield
            else:
                yield
        finally:
            await redis.aclose()

    app = _base_app("Blinkut catalog", {}, lifespan, limits)
    if role == "api":
        app.include_router(catalog_router.router)
    return app


def create_notification_app(settings: NotificationSettings, role: ProcessRole) -> FastAPI:
    configure_logging(f"notification-{role}")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = Database(settings.database_url.get_secret_value(), settings.db_pool_size)
        service = NotificationService(SqlNotificationRepository(database))
        try:
            if role == "worker":
                sqs = SqsSettings()
                async with (
                    open_queue(
                        sqs.order_events_queue, sqs.aws_region, sqs.sqs_endpoint_url
                    ) as queue,
                    JobRunner([order_events_job(queue, service)]),
                ):
                    yield
            else:
                yield
        finally:
            await database.close()

    return _base_app("Blinkut notification", {}, lifespan)


def create_payment_app(settings: PaymentSettings | None = None) -> FastAPI:
    config = settings or PaymentSettings()
    configure_logging("payment")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rng = random.Random()
        charges = InMemoryChargeRepository()
        async with httpx.AsyncClient(timeout=config.request_timeout_seconds) as client:
            delivery = WebhookDeliveryJob(
                charges,
                HttpxWebhookSender(client),
                DeliveryOptions(
                    url=str(config.webhook_url),
                    secret=config.webhook_secret.get_secret_value(),
                    max_attempts=config.max_attempts,
                    retry_backoff_seconds=config.retry_backoff_seconds,
                    duplicate_rate=config.duplicate_rate,
                ),
                rng,
            )
            policy = OutcomePolicy(
                rng,
                config.failure_rate,
                config.drop_rate,
                config.min_delay_seconds,
                config.max_delay_seconds,
            )
            app.state.service_token = config.service_token.get_secret_value()
            app.state.payment_service = PaymentService(charges, delivery, policy)
            try:
                yield
            finally:
                await delivery.close()

    app = _base_app("Blinkut mock payment provider", PAYMENT_ERRORS, lifespan)
    app.include_router(payment_router.router)
    return app


def create_app() -> FastAPI:
    process = ProcessSettings()
    if process.service_name == "payment":
        return create_payment_app()
    if process.service_name == "checkout":
        return create_checkout_app(CheckoutSettings(), process.process_role)
    if process.service_name == "catalog":
        return create_catalog_app(CatalogSettings(), process.process_role)
    if process.service_name == "notification":
        return create_notification_app(NotificationSettings(), process.process_role)
    return create_inventory_app(
        InventorySettings(),
        process.process_role,
    )
