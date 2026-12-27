import pytest

from src.base import signing

SECRET = "test-secret"
BODY = b'{"order_id":"o1"}'
NOW = 1_700_000_000


def test_valid_signature_is_accepted() -> None:
    header = signing.sign(SECRET, NOW, BODY)
    assert signing.verify(SECRET, header, BODY, NOW)


@pytest.mark.parametrize(
    ("offset", "accepted"), [(300, True), (-300, True), (301, False), (-301, False)]
)
def test_timestamp_tolerance(offset: int, accepted: bool) -> None:
    header = signing.sign(SECRET, NOW, BODY)
    assert signing.verify(SECRET, header, BODY, NOW + offset) is accepted


def test_changed_body_or_secret_is_rejected() -> None:
    header = signing.sign(SECRET, NOW, BODY)
    assert not signing.verify(SECRET, header, BODY + b" ", NOW)
    assert not signing.verify("other", header, BODY, NOW)


@pytest.mark.parametrize(
    "header", ["", "garbage", "t=abc,v1=00", f"t={NOW}", "v1=00", f"t={NOW},v1=é"]
)
def test_malformed_header_is_rejected(header: str) -> None:
    assert not signing.verify(SECRET, header, BODY, NOW)
