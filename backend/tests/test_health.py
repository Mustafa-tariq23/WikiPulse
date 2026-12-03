"""Focused unit tests for FastAPI health endpoint (Milestone 1.1)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import HEADERS, STREAM_URL, create_app


def test_health_endpoint_contract() -> None:
    app = create_app()
    client = TestClient(app)

    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()

    assert payload["status"] == "ok"
    assert payload["clients"] == 0
    assert payload["service"] == "wikipulse-backend"
    assert payload["normalizer"] == {
        "processed": 0,
        "malformed": 0,
        "duplicates": 0,
        "missing_timestamp_dropped": 0,
        "generated_ids": 0,
    }


def test_starter_constants_preserved() -> None:
    assert STREAM_URL == "https://stream.wikimedia.org/v2/stream/recentchange"
    assert "User-Agent" in HEADERS
