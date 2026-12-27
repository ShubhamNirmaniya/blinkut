import json
import logging
import time

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.base.auth import InvalidTokenError, TokenService
from src.base.errors import install_error_handling
from src.base.logging import JsonFormatter

SECRET = "test-jwt-secret-of-sufficient-length"


def test_token_round_trip() -> None:
    tokens = TokenService(SECRET, 60)
    assert tokens.verify(tokens.issue("u1")) == "u1"


@pytest.mark.parametrize(
    "token",
    [
        "junk",
        jwt.encode({"sub": "u1", "exp": int(time.time()) - 1}, SECRET, algorithm="HS256"),
        jwt.encode({"sub": "u1"}, SECRET, algorithm="HS256"),
        jwt.encode({"sub": "u1", "exp": 2**33}, "another-secret-of-sufficient-size", "HS256"),
    ],
)
def test_bad_expired_or_foreign_tokens_are_rejected(token: str) -> None:
    with pytest.raises(InvalidTokenError):
        TokenService(SECRET, 60).verify(token)


def test_errors_share_one_shape_and_hide_internals() -> None:
    class Boom(Exception):
        pass

    app = FastAPI()
    install_error_handling(app, {Boom: (409, "boom", "It broke")})

    @app.get("/domain")
    def domain() -> None:
        raise Boom

    @app.get("/crash")
    def crash() -> None:
        raise RuntimeError("password=hunter2")

    client = TestClient(app)
    assert client.get("/domain").json() == {"error": "boom", "message": "It broke"}
    crashed = client.get("/crash", headers={"X-Correlation-ID": "abc"})
    assert (crashed.status_code, crashed.headers["X-Correlation-ID"]) == (500, "abc")
    assert crashed.json() == {"error": "internal_error", "message": "Unexpected error"}


def test_logs_redact_secrets() -> None:
    record = logging.LogRecord(
        "src",
        logging.INFO,
        "f",
        1,
        "Bearer abc.def whsec_example_value postgresql://u:hunter2@db/x",
        None,
        None,
    )
    record.fields = {"service_token": "s3cret", "order_id": "o1"}
    entry = json.loads(JsonFormatter("inventory").format(record))
    line = json.dumps(entry)
    for secret in ("abc.def", "whsec_example", "hunter2", "s3cret"):
        assert secret not in line
    assert (entry["order_id"], entry["service"]) == ("o1", "inventory")
