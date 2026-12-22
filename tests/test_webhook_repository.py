import pytest
from sqlalchemy import select

from leadbridge.models import WebhookEvent
from leadbridge.repository import get_event_by_id, insert_event


def test_insert_returns_id_and_leaves_commit_to_caller(
    webhook_session_factory, webhook_payload
):
    event_id = webhook_payload["event_id"]

    with webhook_session_factory() as writer:
        row_id = insert_event(writer, event_id, webhook_payload)
        assert type(row_id) is int
        with webhook_session_factory() as reader:
            assert reader.scalars(select(WebhookEvent)).all() == []
        writer.commit()

    with webhook_session_factory() as reader:
        rows = reader.scalars(select(WebhookEvent)).all()
        assert len(rows) == 1
        stored = get_event_by_id(reader, event_id)
        assert stored is rows[0]
        assert stored.id == row_id
        assert stored.event_id == event_id
        assert stored.payload == webhook_payload
        assert get_event_by_id(reader, "missing-event") is None


@pytest.mark.parametrize(
    "new_message",
    [None, "Please cancel the quote."],
    ids=["identical", "conflicting"],
)
def test_insert_duplicate_preserves_original_row(
    webhook_session_factory, webhook_payload, new_message
):
    event_id = webhook_payload["event_id"]
    duplicate = dict(webhook_payload)
    if new_message is not None:
        duplicate["message"] = new_message

    with webhook_session_factory.begin() as writer:
        row_id = insert_event(writer, event_id, webhook_payload)

    with webhook_session_factory.begin() as retry:
        assert insert_event(retry, event_id, duplicate) is None

    with webhook_session_factory() as reader:
        rows = reader.scalars(select(WebhookEvent)).all()
        assert [(row.id, row.event_id, row.payload) for row in rows] == [
            (row_id, event_id, webhook_payload)
        ]
