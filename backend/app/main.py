"""WikiPulse FastAPI backend entrypoint (Milestone 1.3).

Provenance: Directly evolves `starter/stream_client.py` (which remains untouched in `starter/`
as an assessment reference). Preserves `STREAM_URL`, `HEADERS`, `GET /health` top-level keys
(`status`, `clients`), and `WS /ws`, while replacing blocking `requests.get`, bare
`except: pass`, deprecated `@app.on_event("startup")`, and unsafe direct socket writes with
FastAPI `lifespan`, `WikimediaStreamClient` / `JsonlReplayRunner`, `EventManager`, and
concurrency-safe `WebSocketHub`.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
from typing import AsyncIterator

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv

from app.ai.client import LLMClient, create_llm_client
from app.ai.summary import PulseSummaryService
from app.ai.vandalism import VandalismAssessmentService
from app.config import DEFAULT_USER_AGENT, STREAM_URL, Settings
from app.event_manager import EventManager
from app.models import HealthResponse, SnapshotPayload
from app.stream_client import JsonlReplayRunner, WikimediaStreamClient

logger = logging.getLogger(__name__)

# Load local .env if present (never overrides explicit process environment variables).
load_dotenv(override=False)

# Preserved from starter/stream_client.py for compatibility and provenance.
HEADERS = {"User-Agent": DEFAULT_USER_AGENT}


async def _stats_broadcaster_loop(
    manager: EventManager,
    interval_seconds: float,
    stop_event: asyncio.Event,
) -> None:
    """Periodically broadcast updated rolling statistics until stopped."""
    try:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
                break
            except asyncio.TimeoutError:
                pass
            if stop_event.is_set():
                break
            manager.broadcast_stats_tick()
    except asyncio.CancelledError:
        raise


def create_app(
    settings: Settings | None = None,
    *,
    llm_client: LLMClient | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application with lifespan-managed background tasks."""
    cfg = settings or Settings.from_env()
    manager = EventManager(cfg)
    ai_client = llm_client or create_llm_client(cfg)
    manager.set_ai_status(available=ai_client.is_available, provider=ai_client.provider_name)

    summary_service = PulseSummaryService(
        cfg,
        ai_client,
        stats_provider=lambda: manager.stats.get_snapshot(wiki=None),
        recent_edits_provider=lambda: manager.recent_edits,
        on_summary=manager.record_summary,
    )
    vandalism_service = VandalismAssessmentService(
        cfg,
        ai_client,
        on_assessment=manager.record_vandalism_assessment,
    )
    manager.set_edit_listener(vandalism_service.submit)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        stop_event = asyncio.Event()
        tasks: list[asyncio.Task[None]] = []
        stream_client: WikimediaStreamClient | None = None

        application.state.stop_event = stop_event
        application.state.background_tasks = tasks

        tasks.append(
            asyncio.create_task(
                _stats_broadcaster_loop(manager, cfg.stats_broadcast_interval_seconds, stop_event),
                name="stats-broadcaster",
            )
        )
        tasks.append(
            asyncio.create_task(
                summary_service.run(stop_event),
                name="ai-pulse-summary",
            )
        )
        tasks.append(
            asyncio.create_task(
                vandalism_service.run(stop_event),
                name="ai-vandalism-worker",
            )
        )

        if cfg.stream_source == "live":
            stream_client = WikimediaStreamClient(
                cfg,
                on_event=manager.ingest_raw_json,
                on_state_change=manager.set_stream_state,
            )
            tasks.append(asyncio.create_task(stream_client.run(stop_event), name="wikimedia-sse"))
        elif cfg.stream_source == "replay":
            replay_runner = JsonlReplayRunner(
                cfg,
                on_event=manager.ingest_raw_json,
                on_state_change=manager.set_stream_state,
            )
            tasks.append(asyncio.create_task(replay_runner.run(stop_event), name="jsonl-replay"))
        else:
            manager.set_stream_state("idle")

        application.state.stream_client = stream_client

        try:
            yield
        finally:
            stop_event.set()
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if stream_client is not None:
                await stream_client.aclose()
            await ai_client.aclose()
            await manager.hub.close_all()
            tasks.clear()

    application = FastAPI(title="WikiPulse Backend", version="0.3.0", lifespan=lifespan)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=True,
        allow_methods=["GET", "OPTIONS"],
        allow_headers=["*"],
    )

    application.state.settings = cfg
    application.state.event_manager = manager
    application.state.normalizer = manager.normalizer
    application.state.llm_client = ai_client
    application.state.summary_service = summary_service
    application.state.vandalism_service = vandalism_service
    application.state.background_tasks = []

    @application.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return manager.get_health()

    @application.get("/api/snapshot", response_model=SnapshotPayload)
    async def snapshot(wiki: str | None = Query(default=None)) -> SnapshotPayload:
        return manager.get_snapshot(wiki=wiki)

    @application.websocket("/ws")
    async def websocket_endpoint(
        ws: WebSocket,
        wiki: str | None = Query(default=None),
    ) -> None:
        conn = await manager.hub.connect(ws, wiki_filter=wiki)
        manager.hub.enqueue(
            conn,
            {"type": "snapshot", "data": manager.get_snapshot(wiki=conn.wiki_filter).model_dump()},
        )
        try:
            while True:
                raw_text = await ws.receive_text()
                try:
                    msg = json.loads(raw_text)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict) and msg.get("type") == "set_filter":
                    manager.hub.set_filter(conn, msg.get("wiki"))
                    manager.hub.enqueue(
                        conn,
                        {
                            "type": "snapshot",
                            "data": manager.get_snapshot(wiki=conn.wiki_filter).model_dump(),
                        },
                    )
        except WebSocketDisconnect:
            pass
        finally:
            await manager.hub.disconnect(conn)

    return application


app = create_app()
