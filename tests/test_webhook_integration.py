import hmac
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from leadbridge import service
from leadbridge.database import get_session_factory
from leadbridge.main import app
from leadbridge.models import Job, WebhookEvent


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
ACKNOWLEDGMENT = {"event_id": EVENT["event_id"], "status": "accepted"}
SIGNATURE_HEADER = "X-Webhook-Signature"
TIMESTAMP_HEADER = "X-Webhook-Timestamp"


def encode_event(event: dict[str, str]) -> bytes:
    return json.dumps(event, separators=(",", ":")).encode("utf-8")


PAYLOAD = encode_event(EVENT)
SPACED_PAYLOAD = json.dumps(EVENT, indent=2).encode("utf-8")
REORDERED_PAYLOAD = encode_event(dict(reversed(EVENT.items())))
MALFORMED_PAYLOAD = PAYLOAD[:-1]


@pytest.fixture(autouse=True)
def webhook_environment(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)
    monkeypatch.setattr("leadbridge.main.time", lambda: NOW)


@pytest.fixture
def webhook_client(monkeypatch, webhook_session_factory):
    def override_get_session_factory():
        return webhook_session_factory

    with monkeypatch.context() as overrides:
        overrides.setitem(
            app.dependency_overrides, get_session_factory, override_get_session_factory
        )
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client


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


def assert_persisted_event_and_job(session_factory):
    with session_factory() as verifier:
        stored_event = verifier.scalars(select(WebhookEvent)).one()
        job = verifier.scalars(select(Job)).one()
        assert stored_event.event_id == EVENT["event_id"]
        assert stored_event.payload == EVENT
        assert job.webhook_event_id == stored_event.id
        assert (job.status, job.attempts) == ("pending", 0)
        return stored_event.id, job.id


def assert_no_webhook_records(session_factory):
    with session_factory() as verifier:
        assert verifier.scalars(select(WebhookEvent)).all() == []
        assert verifier.scalars(select(Job)).all() == []


def assert_rejected(response, status_code, detail, session_factory):
    assert response.status_code == status_code
    assert response.json() == {"detail": detail}
    assert_no_webhook_records(session_factory)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(PAYLOAD, id="compact-json"),
        pytest.param(SPACED_PAYLOAD, id="json-with-whitespace"),
    ],
)
def test_webhook_accepts_authenticated_event(
    webhook_client, webhook_session_factory, payload: bytes
) -> None:
    response = webhook_client.post(
        "/webhooks/leads", content=payload, headers=signed_headers(payload)
    )

    assert response.status_code == 200
    assert response.json() == ACKNOWLEDGMENT
    assert_persisted_event_and_job(webhook_session_factory)


@pytest.mark.parametrize(
    "retry_payload",
    [
        pytest.param(PAYLOAD, id="identical-json"),
        pytest.param(REORDERED_PAYLOAD, id="reordered-keys"),
    ],
)
def test_webhook_accepts_equivalent_retry_without_duplication(
    webhook_client, webhook_session_factory, retry_payload: bytes
) -> None:
    first = webhook_client.post(
        "/webhooks/leads", content=PAYLOAD, headers=signed_headers(PAYLOAD)
    )
    assert first.status_code == 200
    assert first.json() == ACKNOWLEDGMENT
    original_ids = assert_persisted_event_and_job(webhook_session_factory)

    retry = webhook_client.post(
        "/webhooks/leads", content=retry_payload, headers=signed_headers(retry_payload)
    )

    assert retry.status_code == 200
    assert retry.json() == first.json()
    assert assert_persisted_event_and_job(webhook_session_factory) == original_ids


def test_webhook_rejects_conflicting_retry_and_preserves_original(
    webhook_client, webhook_session_factory
) -> None:
    first = webhook_client.post(
        "/webhooks/leads", content=PAYLOAD, headers=signed_headers(PAYLOAD)
    )
    assert first.status_code == 200
    assert first.json() == ACKNOWLEDGMENT
    original_ids = assert_persisted_event_and_job(webhook_session_factory)

    conflicting_payload = encode_event(EVENT | {"message": "Please cancel the quote."})
    retry = webhook_client.post(
        "/webhooks/leads",
        content=conflicting_payload,
        headers=signed_headers(conflicting_payload),
    )

    assert retry.status_code == 409
    assert assert_persisted_event_and_job(webhook_session_factory) == original_ids


def test_webhook_rolls_back_when_job_creation_fails(
    webhook_client, webhook_session_factory, monkeypatch
) -> None:
    real_create_job = service.create_job
    flushed_event_ids = []

    def create_job_then_fail(session, webhook_event_id):
        stored_event = session.get(WebhookEvent, webhook_event_id)
        assert stored_event is not None
        assert stored_event.payload == EVENT

        real_create_job(session, webhook_event_id)
        session.flush()
        job = session.scalars(select(Job)).one()
        assert job.webhook_event_id == stored_event.id
        flushed_event_ids.append(stored_event.event_id)
        raise RuntimeError("Job creation failed")

    monkeypatch.setattr(service, "create_job", create_job_then_fail)
    response = webhook_client.post(
        "/webhooks/leads", content=PAYLOAD, headers=signed_headers(PAYLOAD)
    )

    assert response.status_code == 500
    assert flushed_event_ids == [EVENT["event_id"]]
    assert_no_webhook_records(webhook_session_factory)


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
    webhook_client, webhook_session_factory, payload: bytes
) -> None:
    response = webhook_client.post(
        "/webhooks/leads", content=payload, headers=signed_headers(payload)
    )

    assert_rejected(response, 422, "Invalid webhook payload", webhook_session_factory)


@pytest.mark.parametrize("header", [SIGNATURE_HEADER, TIMESTAMP_HEADER])
def test_webhook_rejects_missing_header(
    webhook_client, webhook_session_factory, header: str
) -> None:
    headers = signed_headers(PAYLOAD)
    del headers[header]

    response = webhook_client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert_rejected(response, 400, "Missing webhook headers", webhook_session_factory)


@pytest.mark.parametrize(
    "empty_headers",
    [
        pytest.param((SIGNATURE_HEADER,), id="empty-signature"),
        pytest.param((TIMESTAMP_HEADER,), id="empty-timestamp"),
        pytest.param((SIGNATURE_HEADER, TIMESTAMP_HEADER), id="both-empty"),
    ],
)
def test_webhook_rejects_empty_headers(
    webhook_client, webhook_session_factory, empty_headers: tuple[str, ...]
) -> None:
    headers = signed_headers(PAYLOAD)
    headers.update(dict.fromkeys(empty_headers, ""))

    response = webhook_client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert_rejected(response, 400, "Missing webhook headers", webhook_session_factory)


@pytest.mark.parametrize(
    ("timestamp", "detail"),
    [
        pytest.param("not-a-timestamp", "Invalid timestamp", id="non-numeric"),
        pytest.param(
            f"0{NOW}", "Invalid timestamp format", id="non-canonical-leading-zero"
        ),
    ],
)
def test_webhook_rejects_invalid_timestamp_header(
    webhook_client, webhook_session_factory, timestamp: str, detail: str
) -> None:
    headers = signed_headers(PAYLOAD)
    headers[TIMESTAMP_HEADER] = timestamp

    response = webhook_client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert_rejected(response, 400, detail, webhook_session_factory)


def test_webhook_rejects_wrong_secret(webhook_client, webhook_session_factory) -> None:
    headers = signed_headers(PAYLOAD, secret="different-integration-test-secret")

    response = webhook_client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert_rejected(response, 403, "Webhook verification failed", webhook_session_factory)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(PAYLOAD, id="valid-event"),
        pytest.param(MALFORMED_PAYLOAD, id="malformed-json"),
    ],
)
def test_webhook_rejects_invalid_signature_before_payload_validation(
    webhook_client, webhook_session_factory, payload: bytes
) -> None:
    headers = signed_headers(payload)
    headers[SIGNATURE_HEADER] = "invalid-signature"

    response = webhook_client.post("/webhooks/leads", content=payload, headers=headers)

    assert_rejected(response, 403, "Webhook verification failed", webhook_session_factory)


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
def test_webhook_rejects_modified_payload(
    webhook_client, webhook_session_factory, modified_payload: bytes
) -> None:
    response = webhook_client.post(
        "/webhooks/leads", content=modified_payload, headers=signed_headers(PAYLOAD)
    )

    assert_rejected(response, 403, "Webhook verification failed", webhook_session_factory)


def test_webhook_rejects_modified_timestamp(
    webhook_client, webhook_session_factory
) -> None:
    headers = signed_headers(PAYLOAD)
    headers[TIMESTAMP_HEADER] = str(NOW + 1)

    response = webhook_client.post("/webhooks/leads", content=PAYLOAD, headers=headers)

    assert_rejected(response, 403, "Webhook verification failed", webhook_session_factory)


@pytest.mark.parametrize(
    "offset",
    [
        pytest.param(-301, id="expired"),
        pytest.param(301, id="too-far-in-the-future"),
    ],
)
def test_webhook_rejects_timestamp_outside_tolerance(
    webhook_client, webhook_session_factory, offset: int
) -> None:
    response = webhook_client.post(
        "/webhooks/leads", content=PAYLOAD, headers=signed_headers(PAYLOAD, NOW + offset)
    )

    assert_rejected(response, 403, "Webhook verification failed", webhook_session_factory)
