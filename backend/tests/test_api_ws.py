"""Integration tests for FastAPI lifespan, REST snapshot/health, and /ws endpoint."""

from __future__ import annotations

import json
from pathlib import Path
import time

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_EVENTS_PATH = REPO_ROOT / "sample_events.jsonl"


def _receive_until_type(ws: object, target_type: str, max_messages: int = 50) -> dict[str, object]:
    for _ in range(max_messages):
        msg = ws.receive_json()  # type: ignore[attr-defined]
        if msg.get("type") == target_type:
            return msg
    raise AssertionError(f"Did not receive message of type {target_type!r} within {max_messages} messages")


def test_api_snapshot_and_websocket_replay_lifecycle() -> None:
    settings = Settings(
        stream_source="replay",
        replay_file=str(SAMPLE_EVENTS_PATH),
        replay_speed=0.0,
        replay_loop=False,
        recent_events_limit=25,
        stats_broadcast_interval_seconds=0.05,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        # Wait briefly for immediate replay to process sample_events.jsonl
        deadline = time.monotonic() + 5.0
        health_data: dict[str, object] = {}
        while time.monotonic() < deadline:
            resp = client.get("/health")
            assert resp.status_code == 200
            health_data = resp.json()
            if health_data["stream_state"] == "completed":
                break
            time.sleep(0.02)

        assert health_data["status"] == "ok"
        assert health_data["stream_source"] == "replay"
        assert health_data["stream_state"] == "completed"
        assert health_data["events_processed"] == 1969

        snap_resp = client.get("/api/snapshot")
        assert snap_resp.status_code == 200
        snap = snap_resp.json()
        assert len(snap["recent_edits"]) == 25
        assert snap["stats"]["edits_last_5m"] > 0
        assert len(snap["active_wikis"]) > 1

        fr_snap_resp = client.get("/api/snapshot?wiki=frwiki")
        assert fr_snap_resp.status_code == 200
        fr_snap = fr_snap_resp.json()
        assert fr_snap["stats"]["wiki_filter"] == "frwiki"
        assert all(e["wiki"] == "frwiki" for e in fr_snap["recent_edits"])

        with client.websocket_connect("/ws") as ws:
            initial = ws.receive_json()
            assert initial["type"] == "snapshot"
            assert len(initial["data"]["recent_edits"]) == 25
            assert len(initial["data"]["stats"]["top_pages"]) == 10

            # Periodic stats broadcast arrives
            stats_msg = _receive_until_type(ws, "stats")
            assert stats_msg["data"]["edits_last_5m"] > 0

            # set_filter returns a fresh wiki-scoped snapshot
            ws.send_text(json.dumps({"type": "set_filter", "wiki": "frwiki"}))
            filtered = _receive_until_type(ws, "snapshot")
            assert filtered["data"]["stats"]["wiki_filter"] == "frwiki"
            assert all(e["wiki"] == "frwiki" for e in filtered["data"]["recent_edits"])

    # After TestClient exits lifespan, all background tasks & WS clients must be cleaned up
    assert app.state.background_tasks == []
    assert app.state.event_manager.hub.client_count == 0


def test_websocket_receives_live_broadcasts_and_multiple_clients() -> None:
    settings = Settings(
        stream_source="none",
        recent_events_limit=50,
        stats_broadcast_interval_seconds=0.05,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        with client.websocket_connect("/ws") as ws1, client.websocket_connect("/ws?wiki=frwiki") as ws2:
            snap1 = ws1.receive_json()
            snap2 = ws2.receive_json()
            assert snap1["type"] == "snapshot"
            assert snap2["type"] == "snapshot"
            assert snap2["data"]["stats"]["wiki_filter"] == "frwiki"

            # Verify /health reports 2 connected WebSocket clients
            assert client.get("/health").json()["clients"] == 2

            # Ingest an enwiki edit and a frwiki edit via the EventManager
            en_raw = json.dumps(
                {
                    "meta": {"id": "ws-en-1", "dt": "2026-11-18T10:00:00Z"},
                    "type": "edit",
                    "wiki": "enwiki",
                    "title": "Mars",
                    "user": "U1",
                    "timestamp": int(time.time()),
                }
            )
            fr_raw = json.dumps(
                {
                    "meta": {"id": "ws-fr-1", "dt": "2026-11-18T10:00:01Z"},
                    "type": "edit",
                    "wiki": "frwiki",
                    "title": "Terre",
                    "user": "U2",
                    "timestamp": int(time.time()),
                }
            )
            app.state.event_manager.ingest_raw_json(en_raw)
            app.state.event_manager.ingest_raw_json(fr_raw)

            # ws1 receives both edits; ws2 receives only frwiki edit
            msg1_a = _receive_until_type(ws1, "edit")
            msg1_b = _receive_until_type(ws1, "edit")
            assert {msg1_a["data"]["wiki"], msg1_b["data"]["wiki"]} == {"enwiki", "frwiki"}

            msg2 = _receive_until_type(ws2, "edit")
            assert msg2["data"]["wiki"] == "frwiki"
            assert msg2["data"]["title"] == "Terre"

        # Exiting both WS contexts cleans up clients
        assert client.get("/health").json()["clients"] == 0

    assert app.state.background_tasks == []
