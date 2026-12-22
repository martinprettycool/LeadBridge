import json

import pytest
from pydantic import ValidationError

from leadbridge.schemas import LeadCreatedEvent


REQUIRED_FIELDS = ("event_id", "event_type", "lead_id", "name", "email", "message")


@pytest.fixture
def event_data() -> dict[str, str]:
    return {
        "event_id": "evt-123",
        "event_type": "lead.created",
        "lead_id": "lead-456",
        "name": "Alex Rivera",
        "email": "alex@example.com",
        "message": "Please send me more information.",
    }


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({}, id="standard-event"),
        pytest.param(
            {"name": "  Sofía Rivera  ", "message": "\nMe interesa.\t"},
            id="preserves-whitespace-in-name-and-message",
        ),
        pytest.param({"email": "alex+leads@example.com"}, id="email-with-plus-tag"),
    ],
)
def test_accepts_valid_event(event_data, overrides) -> None:
    data = event_data | overrides
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")

    assert LeadCreatedEvent.model_validate(data).model_dump() == data
    assert LeadCreatedEvent.model_validate_json(payload).model_dump() == data


@pytest.mark.parametrize("field", REQUIRED_FIELDS)
def test_rejects_missing_field(event_data, field) -> None:
    del event_data[field]

    with pytest.raises(ValidationError) as error:
        LeadCreatedEvent.model_validate(event_data)

    assert [(item["loc"], item["type"]) for item in error.value.errors()] == [
        ((field,), "missing")
    ]


@pytest.mark.parametrize("field", REQUIRED_FIELDS)
@pytest.mark.parametrize(
    "value",
    [
        pytest.param(123, id="integer"),
        pytest.param(True, id="boolean"),
        pytest.param(None, id="null"),
        pytest.param(["text"], id="list"),
        pytest.param({"value": "text"}, id="object"),
        pytest.param(b"alex@example.com", id="bytes"),
    ],
)
def test_rejects_incorrect_field_type(event_data, field, value) -> None:
    with pytest.raises(ValidationError) as error:
        LeadCreatedEvent.model_validate(event_data | {field: value})

    expected_type = "literal_error" if field == "event_type" else "string_type"
    assert [(item["loc"], item["type"]) for item in error.value.errors()] == [
        ((field,), expected_type)
    ]


@pytest.mark.parametrize(
    "email", ["alex.example.com", "@example.com", "alex@", "alex@exa mple.com"]
)
def test_rejects_invalid_email(event_data, email) -> None:
    with pytest.raises(ValidationError) as error:
        LeadCreatedEvent.model_validate(event_data | {"email": email})

    assert error.value.errors()[0]["loc"] == ("email",)
    assert error.value.errors()[0]["type"] == "value_error"


@pytest.mark.parametrize("event_type", ["lead.updated", "Lead.Created", "lead.created "])
def test_rejects_unsupported_event_type(event_data, event_type) -> None:
    with pytest.raises(ValidationError) as error:
        LeadCreatedEvent.model_validate(event_data | {"event_type": event_type})

    assert error.value.errors()[0]["loc"] == ("event_type",)
    assert error.value.errors()[0]["type"] == "literal_error"


@pytest.mark.parametrize("field", REQUIRED_FIELDS)
@pytest.mark.parametrize(
    "value", [pytest.param("", id="empty"), pytest.param(" \t\n", id="blank")]
)
def test_rejects_empty_or_blank_values(event_data, field, value) -> None:
    with pytest.raises(ValidationError) as error:
        LeadCreatedEvent.model_validate(event_data | {field: value})

    assert error.value.errors()[0]["loc"] == (field,)


@pytest.mark.parametrize("field", ["event_id", "lead_id"])
@pytest.mark.parametrize("value", [" id-123", "id-123\t", "\u00a0id-123\u00a0"])
def test_rejects_surrounding_whitespace_on_ids(event_data, field, value) -> None:
    with pytest.raises(ValidationError) as error:
        LeadCreatedEvent.model_validate(event_data | {field: value})

    assert error.value.errors()[0]["loc"] == (field,)
    assert error.value.errors()[0]["type"] == "value_error"


@pytest.mark.parametrize("field", ["source", "eventId"])
def test_rejects_extra_fields(event_data, field) -> None:
    with pytest.raises(ValidationError) as error:
        LeadCreatedEvent.model_validate(event_data | {field: "unexpected"})

    assert error.value.errors()[0]["loc"] == (field,)
    assert error.value.errors()[0]["type"] == "extra_forbidden"


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b'{"event_id":', id="truncated-object"),
        pytest.param(b"{'event_id': 'evt-123'}", id="single-quoted-object"),
        pytest.param(b'{"name":"\xff"}', id="invalid-utf8"),
    ],
)
def test_rejects_invalid_json_bytes(payload) -> None:
    with pytest.raises(ValidationError) as error:
        LeadCreatedEvent.model_validate_json(payload)

    assert error.value.errors()[0]["type"] == "json_invalid"
