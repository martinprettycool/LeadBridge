import hmac

import pytest

from leadbridge.security import verify_webhook


NOW = 1_700_000_000
PAYLOAD = b'{"id":1}'
SECRET = b"webhook-test-secret"


def sign_webhook(timestamp: int) -> str:
    message = b"%d.%s" % (timestamp, PAYLOAD)
    return hmac.digest(SECRET, message, "sha256").hex()


@pytest.mark.parametrize(
    ("offset", "expected"),
    [
        pytest.param(0, True, id="valid-signed-webhook"),
        pytest.param(-301, False, id="expired"),
        pytest.param(301, False, id="too-far-in-future"),
        pytest.param(-300, True, id="past-boundary"),
        pytest.param(300, True, id="future-boundary"),
    ],
)
def test_verify_webhook_default_tolerance(offset: int, expected: bool) -> None:
    timestamp = NOW + offset
    signature = sign_webhook(timestamp)

    assert verify_webhook(PAYLOAD, SECRET, signature, timestamp, NOW) is expected


@pytest.mark.parametrize(
    ("payload", "timestamp"),
    [
        pytest.param(PAYLOAD, NOW + 1, id="modified-timestamp"),
        pytest.param(b'{"id":2}', NOW, id="modified-payload"),
    ],
)
def test_verify_webhook_rejects_modified_signed_input(
    payload: bytes, timestamp: int
) -> None:
    signature = sign_webhook(NOW)

    assert verify_webhook(payload, SECRET, signature, timestamp, NOW) is False


def test_verify_webhook_rejects_invalid_signature() -> None:
    assert verify_webhook(PAYLOAD, SECRET, "0" * 64, NOW, NOW) is False


@pytest.mark.parametrize(
    ("offset", "tolerance", "expected"),
    [
        pytest.param(-60, 60, True, id="shorter-tolerance-at-boundary"),
        pytest.param(-61, 60, False, id="shorter-tolerance-outside-boundary"),
        pytest.param(600, 600, True, id="longer-tolerance-at-boundary"),
        pytest.param(601, 600, False, id="longer-tolerance-outside-boundary"),
    ],
)
def test_verify_webhook_custom_tolerance(
    offset: int, tolerance: int, expected: bool
) -> None:
    timestamp = NOW + offset
    signature = sign_webhook(timestamp)

    assert verify_webhook(
        PAYLOAD, SECRET, signature, timestamp, NOW, tolerance_seconds=tolerance
    ) is expected


def test_verify_webhook_rejects_signature_over_payload_alone() -> None:
    signature = hmac.digest(SECRET, PAYLOAD, "sha256").hex()

    assert verify_webhook(PAYLOAD, SECRET, signature, NOW, NOW) is False
