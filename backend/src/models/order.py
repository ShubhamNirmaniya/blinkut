"""Order domain rules and API contracts. Depends on no infrastructure."""

from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# Also used in URLs between services, so nothing that could change a path.
ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
MAX_KEY_LENGTH = 128


class OrderStatus(StrEnum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"


class OrderStep(StrEnum):
    """Where the saga is."""

    HOLDING = "HOLDING"
    CHARGING = "CHARGING"
    AWAITING_PAYMENT = "AWAITING_PAYMENT"
    CONFIRMING = "CONFIRMING"
    RELEASING = "RELEASING"
    DONE = "DONE"


class FailureReason(StrEnum):
    PAYMENT_FAILED = "payment_failed"
    PAYMENT_TIMEOUT = "payment_timeout"
    RESERVATION_LOST = "reservation_lost"
    CHARGE_UNAVAILABLE = "charge_unavailable"
    RESERVATION_UNAVAILABLE = "reservation_unavailable"


# Steps from which a payment outcome, or the deadline, still decides the order.
UNDECIDED = (OrderStep.HOLDING, OrderStep.CHARGING, OrderStep.AWAITING_PAYMENT)


class Order(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    user_id: str
    reservation_id: str
    amount_minor: int | None
    correlation_id: str
    status: OrderStatus
    step: OrderStep
    payment_deadline: AwareDatetime
    refund_due: bool
    failure_reason: FailureReason | None
    overdue: bool = False


class OrderNotFoundError(Exception):
    pass


class ReservationUnavailableError(Exception):
    pass


class IdempotencyKeyReusedError(Exception):
    pass


class InvalidSignatureError(Exception):
    pass


class UnreadableNotificationError(Exception):
    pass


class StepRefusedError(Exception):
    """Another service said no, and will keep saying no."""


class DependencyUnavailableError(Exception):
    """Another service did not answer; try again later."""


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reservation_id: str = Field(pattern=ID_PATTERN)


class OrderResponse(BaseModel):
    id: str
    status: OrderStatus


class WebhookAck(BaseModel):
    received: bool = True
