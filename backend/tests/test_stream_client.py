"""Unit tests for SSE parsing, async Wikimedia SSE reconnection, and offline JSONL replay."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import AsyncIterator

import httpx

from app.config import Settings
from app.event_manager import EventManager
from app.models import StreamState
from app.stream_client import JsonlReplayRunner, SSEParser, WikimediaStreamClient

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_EVENTS_PATH = REPO_ROOT / "sample_events.jsonl"


def _sample_event_json(event_id: str, title: str = "Python", ts: int = 1_794_996_000) -> str:
    return json.dumps(
        {
            "meta": {"id": event_id, "dt": "2026-11-18T10:00:00Z"},
            "id": 100,
            "type": "edit",
            "namespace": 0,
            "title": title,
            "user": "Editor1",
            "comment": "copyedit",
            "timestamp": ts,
            "wiki": "enwiki",
            "bot": False,
        }
    )


def test_sse_parser_multiline_data_comments_id_and_boundaries() -> None:
    parser = SSEParser()
    lines = [
        ":ok\n",
        "event: message\n",
        "id: evt-42\n",
        'data: {"part":\n',
        'data: "value"}\n',
        "\n",
        "id: evt-43\n",
        "data: second-event\n",
        "\n",
    ]
    events = []
    for line in lines:
        ev = parser.feed_line(line)
        if ev is not None:
            events.append(ev)

    assert len(events) == 2
    assert events[0].event_id == "evt-42"
    assert events[0].event_type == "message"
    assert events[0].data == '{"part":\n"value"}'
    assert events[1].event_id == "evt-43"
    assert events[1].data == "second-event"
    assert parser.last_event_id == "evt-43"


def test_stream_client_parses_events_and_handles_malformed_json() -> None:
    async def run_test() -> None:
        stop_event = asyncio.Event()
        manager = EventManager(Settings(stream_source="live"))
        seen_requests: list[httpx.Request] = []

        valid_1 = _sample_event_json("sse-1", title="Mars")
        valid_2 = _sample_event_json("sse-2", title="London")

        class MockSSEStream(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                yield (
                    f":comment line\n"
                    f"id: cursor-1\n"
                    f"data: {valid_1}\n\n"
                    f"data: {{malformed-json\n\n"
                    f"id: cursor-2\n"
                    f"data: {valid_2}\n\n"
                ).encode("utf-8")
                stop_event.set()

        def handler(request: httpx.Request) -> httpx.Response:
            seen_requests.append(request)
            return httpx.Response(200, stream=MockSSEStream())

        transport = httpx.MockTransport(handler)
        client = WikimediaStreamClient(
            Settings(stream_source="live"),
            on_event=manager.ingest_raw_json,
            on_state_change=manager.set_stream_state,
            client_factory=lambda: httpx.AsyncClient(transport=transport),
            sleep=lambda _: asyncio.sleep(0),
        )

        await client.run(stop_event)

        assert len(seen_requests) == 1
        assert seen_requests[0].headers["user-agent"] == "WikiPulse/0.1 (take-home starter)"
        assert manager.normalizer.stats.processed == 2
        assert manager.normalizer.stats.malformed == 1
        assert len(manager.recent_edits) == 2
        assert manager.recent_edits[0].title == "London"
        assert client.last_event_id == "cursor-2"

    asyncio.run(run_test())


def test_stream_client_reconnects_with_exponential_backoff_and_last_event_id() -> None:
    async def run_test() -> None:
        stop_event = asyncio.Event()
        manager = EventManager(Settings(stream_source="live"))
        observed_states: list[StreamState] = []
        observed_delays: list[float] = []
        captured_headers: list[dict[str, str]] = []
        call_count = 0

        async def fake_sleep(delay: float) -> None:
            observed_delays.append(delay)

        class DropMidStream(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                payload = _sample_event_json("first-1", title="Page1")
                yield f"id: resume-99\ndata: {payload}\n\n".encode("utf-8")
                raise httpx.ReadError("upstream reset")

        class FinalStream(httpx.AsyncByteStream):
            async def __aiter__(self) -> AsyncIterator[bytes]:
                payload = _sample_event_json("second-2", title="Page2")
                yield f"id: resume-100\ndata: {payload}\n\n".encode("utf-8")
                stop_event.set()

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            captured_headers.append(dict(request.headers))
            if call_count == 1:
                raise httpx.ConnectError("network down")
            if call_count == 2:
                return httpx.Response(503)
            if call_count == 3:
                return httpx.Response(200, stream=DropMidStream())
            return httpx.Response(200, stream=FinalStream())

        settings = Settings(
            stream_source="live",
            sse_initial_backoff_seconds=1.0,
            sse_max_backoff_seconds=3.0,
        )
        transport = httpx.MockTransport(handler)
        client = WikimediaStreamClient(
            settings,
            on_event=manager.ingest_raw_json,
            on_state_change=observed_states.append,
            client_factory=lambda: httpx.AsyncClient(transport=transport),
            sleep=fake_sleep,
        )

        await client.run(stop_event)

        assert call_count == 4
        assert client.reconnect_attempts == 3
        # Attempt 1 fail -> 1.0s; Attempt 2 HTTP 503 -> 2.0s; Attempt 3 connected (reset attempt=0) then drop -> 1.0s
        assert observed_delays == [1.0, 2.0, 1.0]
        # Fourth request must include Last-Event-ID from the dropped third connection
        assert captured_headers[3].get("last-event-id") == "resume-99"
        assert manager.normalizer.stats.processed == 2
        assert observed_states[-1] == "disconnected"
        assert "reconnecting" in observed_states

    asyncio.run(run_test())


def test_offline_jsonl_replay_uses_shared_pipeline_deterministically() -> None:
    async def run_test() -> None:
        settings = Settings(
            stream_source="replay",
            replay_file=str(SAMPLE_EVENTS_PATH),
            replay_speed=0.0,
            replay_loop=False,
            recent_events_limit=500,
        )
        manager = EventManager(settings)
        stop_event = asyncio.Event()
        runner = JsonlReplayRunner(
            settings,
            on_event=manager.ingest_raw_json,
            on_state_change=manager.set_stream_state,
        )

        await runner.run(stop_event)

        health = manager.get_health()
        snap = manager.get_snapshot()
        assert health.stream_source == "replay"
        assert health.stream_state == "completed"
        assert health.events_received == 2000
        assert health.normalizer.malformed == 1
        assert health.normalizer.duplicates == 30
        assert health.events_processed == 1969
        assert len(snap.recent_edits) == 500
        assert snap.stats.edits_last_5m > 0
        assert len(snap.stats.top_pages) == 10

    asyncio.run(run_test())
