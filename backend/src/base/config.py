"""Environment-backed configuration, one class per concern."""

from typing import Literal, Self

from pydantic import Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ServiceName = Literal["inventory", "checkout", "catalog", "notification", "payment"]
ProcessRole = Literal["api", "worker"]

MIN_JWT_SECRET_LENGTH = 32


class ProcessSettings(BaseSettings):
    """What this process is."""

    model_config = SettingsConfigDict(frozen=True)

    service_name: ServiceName
    process_role: ProcessRole = "api"


class InventorySettings(BaseSettings):
    model_config = SettingsConfigDict(frozen=True)

    database_url: SecretStr
    redis_url: str
    jwt_secret: SecretStr = Field(min_length=MIN_JWT_SECRET_LENGTH)
    service_token: SecretStr = Field(min_length=1)
    db_pool_size: int = Field(default=20, ge=1)
    eval_setup_enabled: bool = False
    reservation_ttl_seconds: int = Field(default=300, ge=1)
    max_reservation_qty: int = Field(default=10, ge=1)
    token_ttl_seconds: int = Field(default=86_400, ge=1)
    expiry_interval_seconds: float = Field(default=1.0, gt=0)
    reconcile_interval_seconds: float = Field(default=5.0, gt=0)


class CheckoutSettings(BaseSettings):
    model_config = SettingsConfigDict(frozen=True)

    database_url: SecretStr
    jwt_secret: SecretStr = Field(min_length=MIN_JWT_SECRET_LENGTH)
    service_token: SecretStr = Field(min_length=1)
    payment_service_token: SecretStr = Field(min_length=1)
    webhook_secret: SecretStr = Field(min_length=1)
    redis_url: str | None = Field(default=None, description="For rate limits; unset to skip them")
    inventory_url: str
    payment_url: str
    db_pool_size: int = Field(default=20, ge=1)
    checkout_unit_price_minor: int = Field(default=4_999, ge=1, description="Price in paise")
    payment_deadline_seconds: int = Field(default=120, ge=1)
    hold_grace_seconds: int = Field(default=30, ge=0)
    webhook_tolerance_seconds: int = Field(default=300, ge=0)
    recovery_interval_seconds: float = Field(default=1.0, gt=0)
    http_timeout_seconds: float = Field(default=2.0, gt=0)


class ProtectionSettings(BaseSettings):
    """Spike protection. Rates are per second; a burst is what may arrive at once."""

    model_config = SettingsConfigDict(frozen=True)

    rate_limit_enabled: bool = True
    shopper_rate: float = Field(default=20, gt=0)
    shopper_burst: int = Field(default=40, ge=1)
    # A load test sends everything from one address, so these are deliberately high.
    address_rate: float = Field(default=5_000, gt=0)
    address_burst: int = Field(default=10_000, ge=1)
    overall_rate: float = Field(default=8_000, gt=0)
    overall_burst: int = Field(default=16_000, ge=1)
    max_in_flight: int = Field(default=500, ge=1, description="Per process")
    pool_timeout_seconds: float = Field(default=2.0, gt=0)
    retry_after_seconds: int = Field(default=1, ge=1)
    waiting_room_rate: float = Field(default=200, gt=0, description="Admissions per product")
    waiting_room_burst: int = Field(default=200, ge=1)
    catalog_cache_seconds: float = Field(default=1.0, ge=0)


class SqsSettings(BaseSettings):
    model_config = SettingsConfigDict(frozen=True, env_parse_none_str="")

    aws_region: str = "ap-south-1"
    sqs_endpoint_url: str | None = Field(default=None, description="ElasticMQ; unset for AWS")
    inventory_events_queue: str = "inventory-events.fifo"
    order_events_queue: str = "order-events.fifo"
    relay_interval_seconds: float = Field(default=0.2, gt=0)


class CatalogSettings(BaseSettings):
    model_config = SettingsConfigDict(frozen=True)

    redis_url: str
    inventory_url: str
    service_token: SecretStr = Field(min_length=1)
    replay_page_size: int = Field(default=500, ge=1, le=1000)
    http_timeout_seconds: float = Field(default=5.0, gt=0)


class NotificationSettings(BaseSettings):
    model_config = SettingsConfigDict(frozen=True)

    database_url: SecretStr
    db_pool_size: int = Field(default=5, ge=1)


class PaymentSettings(BaseSettings):
    """Mock payment provider settings, read from PAYMENT_* variables."""

    model_config = SettingsConfigDict(env_prefix="PAYMENT_", frozen=True)

    webhook_url: HttpUrl
    webhook_secret: SecretStr = Field(min_length=1)
    service_token: SecretStr = Field(min_length=1)
    min_delay_seconds: float = Field(default=1.0, ge=0)
    max_delay_seconds: float = Field(default=5.0, ge=0)
    failure_rate: float = Field(default=0.1, ge=0, le=1)
    drop_rate: float = Field(default=0.0, ge=0, le=1)
    duplicate_rate: float = Field(default=0.1, ge=0, le=1)
    max_attempts: int = Field(default=5, ge=1)
    retry_backoff_seconds: float = Field(default=1.0, ge=0)
    request_timeout_seconds: float = Field(default=5.0, gt=0)

    @model_validator(mode="after")
    def check_delay_range(self) -> Self:
        if self.min_delay_seconds > self.max_delay_seconds:
            raise ValueError("min_delay_seconds must not exceed max_delay_seconds")
        return self
