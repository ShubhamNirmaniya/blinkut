"""Reads the payment webhook body, including common variants (spec.md External Contract)."""

from dataclasses import dataclass
from hashlib import sha256

from pydantic import AliasChoices, BaseModel, Field, ValidationError

from src.models.order import ID_PATTERN, UnreadableNotificationError

_BY_STATUS = {"SUCCEEDED": True, "FAILED": False}
_BY_TYPE = {"payment.succeeded": True, "payment.failed": False}


class _Body(BaseModel):
    event_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        pattern=r"^[^\x00]*$",
        validation_alias=AliasChoices("event_id", "eventId", "id"),
    )
    order_id: str = Field(pattern=ID_PATTERN, validation_alias=AliasChoices("order_id", "orderId"))
    status: str | None = None
    type: str | None = None


@dataclass(frozen=True)
class PaymentNotification:
    event_id: str
    order_id: str
    succeeded: bool


def parse_notification(body: bytes) -> PaymentNotification:
    """The order and the outcome must be unambiguous."""
    try:
        parsed = _Body.model_validate_json(body)
    except ValidationError as error:
        raise UnreadableNotificationError from error
    outcomes = {
        outcome
        for outcome in (
            _BY_STATUS.get((parsed.status or "").upper()),
            _BY_TYPE.get(parsed.type or ""),
        )
        if outcome is not None
    }
    if len(outcomes) != 1:
        raise UnreadableNotificationError
    # Without an id, an identical body counts as the same event.
    event_id = parsed.event_id or sha256(body).hexdigest()
    return PaymentNotification(event_id, parsed.order_id, outcomes.pop())
