"""Inventory domain rules and API contracts. Depends on no infrastructure."""

from enum import StrEnum
from typing import NamedTuple

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

MAX_STOCK = 10_000_000
MAX_EVAL_USERS = 100_000
MAX_ID_LENGTH = 64


class ReservationStatus(StrEnum):
    HELD = "HELD"
    CONFIRMED = "CONFIRMED"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"


class Transition(StrEnum):
    APPLY = "apply"
    ALREADY_DONE = "already_done"
    REFUSED = "refused"


class StockKey(NamedTuple):
    store_id: str
    product_id: str


class StockNotFoundError(Exception):
    pass


class SoldOutError(Exception):
    pass


class ReservationNotFoundError(Exception):
    pass


class ReservationNotHeldError(Exception):
    pass


class InvalidQuantityError(Exception):
    pass


def check_quantity(qty: int, max_qty: int) -> None:
    if not 1 <= qty <= max_qty:
        raise InvalidQuantityError


def transition(current: ReservationStatus, target: ReservationStatus) -> Transition:
    """Only a held reservation can change. Repeating the winning action is harmless."""
    if current is ReservationStatus.HELD:
        return Transition.APPLY
    freed_already = target is ReservationStatus.RELEASED and current is ReservationStatus.EXPIRED
    if current is target or freed_already:
        return Transition.ALREADY_DONE
    return Transition.REFUSED


Identifier = str


class ReserveRequest(BaseModel):
    store_id: Identifier = Field(min_length=1, max_length=MAX_ID_LENGTH)
    product_id: Identifier = Field(min_length=1, max_length=MAX_ID_LENGTH)
    qty: int


class ReserveResponse(BaseModel):
    reservation_id: str


class SagaStepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(min_length=1, max_length=MAX_ID_LENGTH)
    hold_until: AwareDatetime | None = None


class SagaStepResponse(BaseModel):
    qty: int


class EvalSetupRequest(BaseModel):
    store_id: Identifier = Field(min_length=1, max_length=MAX_ID_LENGTH)
    product_id: Identifier = Field(min_length=1, max_length=MAX_ID_LENGTH)
    stock: int = Field(ge=0, le=MAX_STOCK)
    users: int = Field(ge=0, le=MAX_EVAL_USERS)


class EvalUser(BaseModel):
    id: str
    token: str


class EvalSetupResponse(BaseModel):
    users: list[EvalUser]


def room_name(key: StockKey) -> str:
    """The waiting room in front of a flash product."""
    return f"{key.store_id}:{key.product_id}"
