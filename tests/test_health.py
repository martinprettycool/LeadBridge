from fastapi.testclient import TestClient

from leadbridge.main import app


def test_health(client) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
