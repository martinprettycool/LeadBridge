import hmac
import json

import pytest

from leadbridge.security import verify_signature


# RFC 4231, test case 1.
RFC_PAYLOAD = b"Hi There"
RFC_SECRET = b"\x0b" * 20
RFC_SIGNATURE = "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"


def test_verify_signature_accepts_known_hmac_sha256_vector() -> None:
    assert verify_signature(RFC_PAYLOAD, RFC_SECRET, RFC_SIGNATURE) is True


@pytest.mark.parametrize(
    ("payload", "secret"),
    [
        pytest.param(b"Hi there", RFC_SECRET, id="modified-payload"),
        pytest.param(RFC_PAYLOAD, b"\x0c" * 20, id="incorrect-secret"),
    ],
)
def test_verify_signature_rejects_mismatched_input(
    payload: bytes, secret: bytes
) -> None:
    assert verify_signature(payload, secret, RFC_SIGNATURE) is False


@pytest.mark.parametrize(
    "signature",
    [
        pytest.param("", id="empty"),
        pytest.param(RFC_SIGNATURE[:-1], id="too-short"),
        pytest.param(RFC_SIGNATURE + "0", id="too-long"),
        pytest.param("g" + RFC_SIGNATURE[1:], id="malformed-hex"),
        pytest.param("\u00e9" + RFC_SIGNATURE[1:], id="non-ascii-64-characters"),
    ],
)
def test_verify_signature_rejects_invalid_signature(signature: str) -> None:
    assert verify_signature(RFC_PAYLOAD, RFC_SECRET, signature) is False


@pytest.mark.parametrize(
    "equivalent_payload",
    [
        pytest.param(b'{"id": 1, "active": true}', id="different-whitespace"),
        pytest.param(b'{"active":true,"id":1}', id="different-key-order"),
    ],
)
def test_verify_signature_uses_exact_json_bytes(equivalent_payload: bytes) -> None:
    payload = b'{"id":1,"active":true}'
    signature = hmac.new(RFC_SECRET, payload, "sha256").hexdigest()

    assert payload != equivalent_payload
    assert json.loads(payload) == json.loads(equivalent_payload)
    assert verify_signature(payload, RFC_SECRET, signature) is True
    assert verify_signature(equivalent_payload, RFC_SECRET, signature) is False
