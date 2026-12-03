"""Integration tests for AI lifespan workers and WebSocket broadcasts."""

from __future__ import annotations

import json
import time

from fastapi.testclient import TestClient

from app.ai.client import UnavailableLLMClient
from app.config import Settings
from app.main import create_app


class MockIntegrationLLMClient(UnavailableLLMClient):
    """Deterministic mock LLM returning valid structured outputs for both AI workers."""

    @property
    def is_available(self) -> bool:
        return True

    @property
    def provider_name(self) -> str:
        return "gemini"

    async def generate_json(self, *, system_prompt: str, user_payload: str, schema: type) -> object:
        if "<UNTRUSTED_ACTIVITY_DATA>" in user_payload:
            return schema.model_validate(
                {"summary": "Mocked pulse summary: active editing observed on enwiki."}
            )
        return schema.model_validate(
            {
                "classification": "needs_review",
                "confidence": 0.72,
                "reason": "Large content removal observed in metadata; diff unavailable.",
                "signals": ["page_blanking_or_near_blanking"],
            }
        )


def _receive_until_type(ws: object, target_type: str, max_messages: int = 50) -> dict[str, object]:
    for _ in range(max_messages):
        msg = ws.receive_json()  # type: ignore[attr-defined]
        if msg.get("type") == target_type:
            return msg
    raise AssertionError(f"Did not receive {target_type!r} within {max_messages} messages")


def test_ai_workers_lifespan_and_websocket_summary_and_vandalism_updates() -> None:
    settings = Settings(
        stream_source="none",
        summary_interval_seconds=0.05,
        stats_broadcast_interval_seconds=0.5,
    )
    app = create_app(settings, llm_client=MockIntegrationLLMClient())

    with TestClient(app) as client:
        health = client.get("/health").json()
        assert health["ai_status"] == "available"
        assert health["ai_provider"] == "gemini"

        with client.websocket_connect("/ws") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"

            # Inject a suspicious edit candidate (near-blanking) into EventManager
            suspicious_raw = json.dumps(
                {
                    "meta": {"id": "ai-ws-blank-1", "dt": "2026-11-18T10:00:00Z"},
                    "type": "edit",
                    "wiki": "enwiki",
                    "title": "Solar energy",
                    "user": "TestEditor",
                    "comment": "",
                    "timestamp": int(time.time()),
                    "bot": False,
                    "length": {"old": 4000, "new": 12},
                }
            )
            app.state.event_manager.ingest_raw_json(suspicious_raw)

            edit_msg = _receive_until_type(ws, "edit")
            assert edit_msg["data"]["event_id"] == "ai-ws-blank-1"

            vandal_msg = _receive_until_type(ws, "vandalism_update")
            assert vandal_msg["data"]["event_id"] == "ai-ws-blank-1"
            assert vandal_msg["data"]["classification"] == "needs_review"
            assert vandal_msg["data"]["confidence"] == 0.72

            summary_msg = _receive_until_type(ws, "summary")
            assert summary_msg["data"]["status"] == "ready"
            assert "Mocked pulse summary" in summary_msg["data"]["text"]

        # Snapshot endpoint also caches the latest summary and vandalism assessment
        api_snap = client.get("/api/snapshot").json()
        assert api_snap["summary"]["status"] == "ready"
        assert "ai-ws-blank-1" in api_snap["vandalism_assessments"]

    # Lifespan shutdown cleans up all background tasks including AI workers
    assert app.state.background_tasks == []


def test_backend_starts_and_runs_cleanly_without_api_key() -> None:
    settings = Settings(
        stream_source="none",
        llm_provider="gemini",
        gemini_api_key="",
        summary_interval_seconds=0.05,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        health = client.get("/health").json()
        assert health["status"] == "ok"
        assert health["ai_status"] == "unavailable"
        assert health["ai_provider"] == "none"

        snap = client.get("/api/snapshot").json()
        assert snap["stats"]["edits_per_minute"] == 0

    assert app.state.background_tasks == []
