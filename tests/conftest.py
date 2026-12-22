import os
from pathlib import Path
from uuid import uuid4

import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from sqlalchemy import URL, create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from leadbridge.main import app
from leadbridge.models import WebhookEvent, Job


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def postgres_test_engine():
    password = os.getenv("POSTGRES_TEST_PASSWORD") or dotenv_values(
        Path(__file__).resolve().parents[1] / ".env"
    ).get("POSTGRES_TEST_PASSWORD")
    if not password:
        pytest.fail("Set POSTGRES_TEST_PASSWORD to run the PostgreSQL integration tests.")

    engine = create_engine(
        URL.create(
            "postgresql+psycopg",
            username="leadbridge",
            password=password,
            host="127.0.0.1",
            port=5436,
            database="leadbridge_test",
        ),
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=15000"},
    )
    try:
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != "leadbridge_test":
                pytest.fail("PostgreSQL integration tests require the leadbridge_test database.")
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def webhook_session_factory(postgres_test_engine):
    schema = f"webhook_test_{uuid4().hex}"
    engine = postgres_test_engine.execution_options(schema_translate_map={None: schema})

    with engine.begin() as connection:
        connection.execute(CreateSchema(schema))
        WebhookEvent.__table__.create(connection)
        Job.__table__.create(connection)

    try:
        yield sessionmaker(bind=engine)
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))


@pytest.fixture
def webhook_payload():
    return {
        "event_id": "evt-persistence-123",
        "event_type": "lead.created",
        "lead_id": "lead-456",
        "name": "Alex Rivera",
        "email": "alex@example.com",
        "message": "Please send a quote.",
    }
