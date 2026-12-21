import hmac
import json

import pytest


NOW = 1_700_000_000
SECRET = "leadbridge-integration-test-secret"
EVENT = {
    "event_id": "evt-123",
    "event_type": "lead.created",
    "lead_id": "lead-456",
    "name": "Alex Rivera",
    "email": "alex@example.com",
    "message": "Please send the quote to my home address.",
}
SIGNATURE_HEADER = "X-Webhook-Signature"
TIMESTAMP_HEADER = "X-Webhook-Timestamp"


def encode_event(event: dict[str, str]) -> bytes:
    return json.dumps(event, separators=(",", ":")).encode("utf-8")


PAYLOAD = encode_event(EVENT)
SPACED_PAYLOAD = json.dumps(EVENT, indent=2).encode("utf-8")
MALFORMED_PAYLOAD = PAYLOAD[:-1]


@pytest.fixture(autouse=True)
def webhook_environment(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr("leadbridge.main.time", lambda: NOW)


def signed_headers(
    payload: bytes, timestamp: int = NOW, secret: str = SECRET
) -> dict[str, str]:
    timestamp_header = str(timestamp)
    message = timestamp_header.encode("ascii") + b"." + payload
    signature = hmac.new(secret.encode("ascii"), message, "sha256").hexdigest()
    return {
        "Content-Type": "application/json",
        SIGNATURE_HEADER: signature,
        TIMESTAMP_HEADER: timestamp_header,
    }


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(PAYLOAD, id="compact-json"),
        pytest.param(SPACED_PAYLOAD, id="json-with-whitespace"),
    ],
)
def test_webhook_accepts_authenticated_event(client, payload: bytes) -> None:
    response = client.post(
        "/webhooks/leads", content=payload, headers=signed_headers(payload)
    )

    assert response.status_code == 200
    assert response.json() == {"status": "verified"}


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(MALFORMED_PAYLOAD, id="malformed-json"),
        pytest.param(
            encode_event(
                {
                    key: value
                    for key, value in EVENT.items()
                    if key not in {"event_id", "lead_id"}
                }
            ),
            id="missing-required-fields",
        ),
        pytest.param(
            encode_event(EVENT | {"email": "alex-at-example.com"}),
            id="invalid-email",
        ),
        pytest.param(
            encode_event(EVENT | {"phone": "+1-202-555-0142"}),
            id="unexpected-field",
        ),
    ],
)
def test_webhook_rejects_authenticated_invalid_event_without_exposing_data(
    client, payload: bytes
) -> None:
    response = client.post(
        "/webhooks/leads", content=payload, headers=signed_headers(payload)
    )

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid webhook payload"}


@pytest.mark.parametrize("header", [SIGNATURE_HEADER, TIMESTAMP_HEADER])
def test_webhook_rejects_missing_header(client, header: str) -> None:
    headers = signed_headers(PAYLOAD)
    del headers[header]

    response = client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert response.status_code == 400


@pytest.mark.parametrize(
    "empty_headers",
    [
        pytest.param((SIGNATURE_HEADER,), id="empty-signature"),
        pytest.param((TIMESTAMP_HEADER,), id="empty-timestamp"),
        pytest.param((SIGNATURE_HEADER, TIMESTAMP_HEADER), id="both-empty"),
    ],
)
def test_webhook_rejects_empty_headers(client, empty_headers: tuple[str, ...]) -> None:
    headers = signed_headers(PAYLOAD)
    headers.update(dict.fromkeys(empty_headers, ""))

    response = client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert response.status_code == 400


@pytest.mark.parametrize(
    "timestamp",
    [
        pytest.param("not-a-timestamp", id="non-numeric"),
        pytest.param(f"0{NOW}", id="non-canonical-leading-zero"),
    ],
)
def test_webhook_rejects_invalid_timestamp_header(client, timestamp: str) -> None:
    headers = signed_headers(PAYLOAD)
    headers[TIMESTAMP_HEADER] = timestamp

    response = client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert response.status_code == 400


def test_webhook_rejects_wrong_secret(client) -> None:
    headers = signed_headers(PAYLOAD, secret="different-integration-test-secret")

    response = client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert response.status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(PAYLOAD, id="valid-event"),
        pytest.param(MALFORMED_PAYLOAD, id="malformed-json"),
    ],
)
def test_webhook_rejects_invalid_signature_before_payload_validation(
    client, payload: bytes
) -> None:
    headers = signed_headers(payload)
    headers[SIGNATURE_HEADER] = "invalid-signature"

    response = client.post("/webhooks/leads", content=payload, headers=headers)

    assert response.status_code == 403


@pytest.mark.parametrize(
    "modified_payload",
    [
        pytest.param(
            encode_event(EVENT | {"lead_id": "lead-789"}),
            id="modified-value",
        ),
        pytest.param(SPACED_PAYLOAD, id="modified-whitespace"),
    ],
)
def test_webhook_rejects_modified_payload(client, modified_payload: bytes) -> None:
    response = client.post(
        "/webhooks/leads", content=modified_payload, headers=signed_headers(PAYLOAD)
    )

    assert response.status_code == 403


def test_webhook_rejects_modified_timestamp(client) -> None:
    headers = signed_headers(PAYLOAD)
    headers[TIMESTAMP_HEADER] = str(NOW + 1)

    response = client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert response.status_code == 403


@pytest.mark.parametrize(
    "offset",
    [
        pytest.param(-301, id="expired"),
        pytest.param(301, id="too-far-in-the-future"),
    ],
)
def test_webhook_rejects_timestamp_outside_tolerance(client, offset: int) -> None:
    response = client.post(
        "/webhooks/leads", content=PAYLOAD, headers=signed_headers(PAYLOAD, NOW + offset)
    )

    assert response.status_code == 403
