from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event, select

from leadbridge import service
from leadbridge.exceptions import EventConflictError
from leadbridge.models import Job, WebhookEvent
from leadbridge.schemas import LeadCreatedEvent


def assert_persisted_event_and_job(session_factory, payload):
    with session_factory() as reader:
        stored_event = reader.scalars(select(WebhookEvent)).one()
        assert stored_event.event_id == payload["event_id"]
        assert stored_event.payload == payload

        job = reader.scalars(select(Job)).one()
        assert job.webhook_event_id == stored_event.id
        assert job.status == "pending"
        assert job.attempts == 0
        return stored_event.id, job.id


def receive_concurrently(session_factory, *payloads):
    barrier = Barrier(len(payloads), timeout=10)

    def receive(payload):
        with session_factory() as session:
            # Both workers check out a connection and start a transaction before inserting.
            event.listen(session, "after_begin", lambda *_: barrier.wait(), once=True)
            return service.receive_event(session, LeadCreatedEvent.model_validate(payload))

    with ThreadPoolExecutor(max_workers=len(payloads)) as executor:
        return [executor.submit(receive, payload) for payload in payloads]


def test_receive_new_event(webhook_session_factory, webhook_payload):
    incoming = LeadCreatedEvent.model_validate(webhook_payload)

    with webhook_session_factory() as session:
        assert service.receive_event(session, incoming) == {
            "event_id": incoming.event_id,
            "status": "accepted",
        }

    assert_persisted_event_and_job(webhook_session_factory, webhook_payload)


def test_receive_identical_retry(webhook_session_factory, webhook_payload):
    incoming = LeadCreatedEvent.model_validate(webhook_payload)
    acknowledgment = {"event_id": incoming.event_id, "status": "accepted"}

    with webhook_session_factory() as first:
        assert service.receive_event(first, incoming) == acknowledgment
    original_ids = assert_persisted_event_and_job(webhook_session_factory, webhook_payload)

    with webhook_session_factory() as retry:
        assert service.receive_event(retry, incoming) == acknowledgment

    assert assert_persisted_event_and_job(webhook_session_factory, webhook_payload) == original_ids


def test_receive_conflicting_retry(webhook_session_factory, webhook_payload):
    incoming = LeadCreatedEvent.model_validate(webhook_payload)
    conflicting = LeadCreatedEvent.model_validate(
        webhook_payload | {"message": "Cancel the quote."}
    )

    with webhook_session_factory() as first:
        assert service.receive_event(first, incoming) == {
            "event_id": incoming.event_id,
            "status": "accepted",
        }
    original_ids = assert_persisted_event_and_job(webhook_session_factory, webhook_payload)

    with webhook_session_factory() as retry:
        with pytest.raises(EventConflictError) as raised:
            service.receive_event(retry, conflicting)
        assert raised.type is EventConflictError

    assert assert_persisted_event_and_job(webhook_session_factory, webhook_payload) == original_ids


def test_receive_retry_when_stored_event_is_missing(
    webhook_session_factory, webhook_payload, monkeypatch
):
    incoming = LeadCreatedEvent.model_validate(webhook_payload)
    with webhook_session_factory() as first:
        assert service.receive_event(first, incoming) == {
            "event_id": incoming.event_id,
            "status": "accepted",
        }

    lookups = []

    def missing_event(session, event_id):
        lookups.append((session, event_id))
        return None

    monkeypatch.setattr(service, "get_event_by_id", missing_event)
    with webhook_session_factory() as retry:
        with pytest.raises(RuntimeError, match="^Existing event not found$") as raised:
            service.receive_event(retry, incoming)
        assert raised.type is RuntimeError
        assert lookups == [(retry, incoming.event_id)]

    assert_persisted_event_and_job(webhook_session_factory, webhook_payload)


def test_receive_concurrent_identical_events(webhook_session_factory, webhook_payload):
    futures = receive_concurrently(webhook_session_factory, webhook_payload, webhook_payload)
    acknowledgment = {"event_id": webhook_payload["event_id"], "status": "accepted"}

    assert [future.result() for future in futures] == [acknowledgment, acknowledgment]
    assert_persisted_event_and_job(webhook_session_factory, webhook_payload)


def test_receive_concurrent_conflicting_events(webhook_session_factory, webhook_payload):
    conflicting_payload = webhook_payload | {"message": "Cancel the quote."}
    futures = receive_concurrently(webhook_session_factory, webhook_payload, conflicting_payload)
    errors = [future.exception() for future in futures]

    assert errors.count(None) == 1
    winner = errors.index(None)
    assert type(errors[1 - winner]) is EventConflictError
    assert futures[winner].result() == {
        "event_id": webhook_payload["event_id"],
        "status": "accepted",
    }
    assert_persisted_event_and_job(
        webhook_session_factory, (webhook_payload, conflicting_payload)[winner]
    )


def test_receive_job_creation_failure_rolls_back_event_and_job(
    webhook_session_factory, webhook_payload, monkeypatch
):
    incoming = LeadCreatedEvent.model_validate(webhook_payload)
    real_create_job = service.create_job
    failure = RuntimeError("Job creation failed")

    def create_job_then_fail(session, webhook_event_id):
        stored_event = session.get(WebhookEvent, webhook_event_id)
        assert stored_event is not None
        assert stored_event.payload == webhook_payload

        real_create_job(session, webhook_event_id)
        session.flush()
        assert session.scalars(select(Job.webhook_event_id)).one() == webhook_event_id
        raise failure

    monkeypatch.setattr(service, "create_job", create_job_then_fail)
    with webhook_session_factory() as session:
        with pytest.raises(RuntimeError) as raised:
            service.receive_event(session, incoming)
        assert raised.value is failure
        assert not session.in_transaction()

    with webhook_session_factory() as reader:
        assert reader.scalars(select(WebhookEvent)).all() == []
        assert reader.scalars(select(Job)).all() == []
