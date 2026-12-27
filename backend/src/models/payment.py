"""Mock payment domain models and API contracts."""

from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

MAX_DEMO_DELAY_SECONDS = 600


class ChargeStatus(StrEnum):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class Outcome(StrEnum):
    """How a charge ends. TIMEOUT means no webhook is ever sent."""

    SUCCESS = "success"
    FAILURE = "failure"
    TIMEOUT = "timeout"


class ChargeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(min_length=1, max_length=64)
    amount_minor: int = Field(gt=0, description="Amount in paise")
    currency: str = Field(default="INR", pattern="^[A-Z]{3}$")
    outcome: Outcome | None = Field(default=None, description="Demo control")
    delay_seconds: float | None = Field(
        default=None, ge=0, le=MAX_DEMO_DELAY_SECONDS, description="Demo control"
    )


class Charge(BaseModel):
    id: str = Field(default_factory=lambda: f"ch_{uuid4().hex}")
    order_id: str
    amount_minor: int
    currency: str
    status: ChargeStatus = ChargeStatus.PENDING
    delivery_attempts: int = 0
    delivered: bool = False


class ChargeResponse(BaseModel):
    id: str
    order_id: str
    amount_minor: int
    currency: str
    status: ChargeStatus
    delivery_attempts: int
    delivered: bool


class PaymentEvent(BaseModel):
    """Webhook body. See docs/events/payment-webhook.md."""

    model_config = ConfigDict(frozen=True)

    event_id: str = Field(default_factory=lambda: f"evt_{uuid4().hex}")
    order_id: str
    status: ChargeStatus
