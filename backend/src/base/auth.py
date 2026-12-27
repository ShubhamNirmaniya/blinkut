"""Shopper JWTs and the service-to-service token."""

import hmac
import time
from typing import Annotated

import jwt
from fastapi import Depends, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from src.base.errors import ApiError

ALGORITHM = "HS256"

bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


class InvalidTokenError(Exception):
    pass


class TokenService:
    def __init__(self, secret: str, ttl_seconds: int) -> None:
        self._secret = secret
        self._ttl_seconds = ttl_seconds

    def issue(self, user_id: str) -> str:
        now = int(time.time())
        claims = {"sub": user_id, "iat": now, "exp": now + self._ttl_seconds}
        return jwt.encode(claims, self._secret, algorithm=ALGORITHM)

    def verify(self, token: str) -> str:
        """Return the user id of a valid, unexpired token."""
        try:
            claims = jwt.decode(
                token, self._secret, algorithms=[ALGORITHM], options={"require": ["sub", "exp"]}
            )
        except jwt.PyJWTError as error:
            raise InvalidTokenError from error
        return str(claims["sub"])


def _unauthorized() -> ApiError:
    return ApiError(
        status.HTTP_401_UNAUTHORIZED,
        "unauthorized",
        "A valid bearer token is required",
        {"WWW-Authenticate": "Bearer"},
    )


async def current_user(request: Request, credentials: Credentials) -> str:
    """Dependency: the authenticated shopper's id."""
    if credentials is None:
        raise _unauthorized()
    tokens: TokenService = request.app.state.tokens
    try:
        return tokens.verify(credentials.credentials)
    except InvalidTokenError as error:
        raise _unauthorized() from error


async def require_service_token(request: Request, credentials: Credentials) -> None:
    expected: str = request.app.state.service_token
    if credentials is None or not hmac.compare_digest(
        credentials.credentials.encode(), expected.encode()
    ):
        raise _unauthorized()


CurrentUser = Annotated[str, Depends(current_user)]
