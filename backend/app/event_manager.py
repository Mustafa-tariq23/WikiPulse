"""Shared event coordinator connecting normalization, rolling stats, recent history, and WebSockets."""

from __future__ import annotations

from collections import OrderedDict, deque
import time
from typing import Callable, Literal

from app.config import Settings
from app.models import (
    HealthResponse,
    NormalizedEdit,
    PulseSummary,
    SnapshotPayload,
    StreamState,
    VandalismAssessment,
)
from app.normalizer import EventNormalizer
from app.stats import RollingStatsEngine
from app.ws_hub import WebSocketHub


class EventManager:
    """Coordinates incoming events, rolling statistics, bounded history, and WebSocket hub."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings or Settings.from_env()
        pipeline_mode = "replay" if self.settings.stream_source == "replay" else "live"

        self.normalizer = EventNormalizer(mode=pipeline_mode, clock=clock)
        self.stats = RollingStatsEngine(mode=pipeline_mode, clock=clock)
        self.hub = WebSocketHub(
            max_queue_size=self.settings.ws_client_queue_size,
            send_timeout_seconds=self.settings.ws_send_timeout_seconds,
        )
        self.hub.set_snapshot_provider(lambda wiki: self.get_snapshot(wiki=wiki).model_dump())

        self._recent_edits: deque[NormalizedEdit] = deque(maxlen=self.settings.recent_events_limit)
        self._vandalism_assessments: OrderedDict[str, VandalismAssessment] = OrderedDict()
        self._latest_summary: PulseSummary | None = None
        self._on_edit_accepted: Callable[[NormalizedEdit], None] | None = None
        self._events_received = 0
        self._stream_state: StreamState = "idle"
        self._ai_status: Literal["available", "unavailable"] = "unavailable"
        self._ai_provider: str = "none"

    @property
    def stream_state(self) -> StreamState:
        """Return current upstream ingestion state."""
        return self._stream_state

    @property
    def recent_edits(self) -> list[NormalizedEdit]:
        """Return recent normalized edits ordered newest first."""
        return list(self._recent_edits)

    @property
    def latest_summary(self) -> PulseSummary | None:
        """Return the latest global PulseSummary, if any."""
        return self._latest_summary

    def set_edit_listener(self, listener: Callable[[NormalizedEdit], None] | None) -> None:
        """Register a non-blocking callback invoked after an edit is recorded."""
        self._on_edit_accepted = listener

    def set_ai_status(self, *, available: bool, provider: str) -> None:
        """Record configured AI availability for /health observability."""
        self._ai_status = "available" if available else "unavailable"
        self._ai_provider = provider

    def set_stream_state(self, state: StreamState) -> None:
        """Update upstream stream state and notify connected WebSocket clients."""
        self._stream_state = state
        self.hub.broadcast_status(
            {
                "stream_source": self.settings.stream_source,
                "stream_state": state,
            }
        )

    def ingest_raw_json(self, raw_json: str) -> NormalizedEdit | None:
        """Parse, normalize, record, and broadcast a single raw JSON event string."""
        self._events_received += 1
        edit = self.normalizer.normalize_line(raw_json)
        if edit is None:
            return None
        self.process_edit(edit)
        return edit

    def process_edit(self, edit: NormalizedEdit) -> None:
        """Record a normalized edit into stats/history and broadcast to matching clients."""
        self.stats.record(edit)
        self._recent_edits.appendleft(edit)
        self.hub.broadcast_edit(edit.model_dump(), wiki=edit.wiki)
        if self._on_edit_accepted is not None:
            self._on_edit_accepted(edit)

    def record_summary(self, summary: PulseSummary) -> None:
        """Cache a new global PulseSummary and broadcast it to all connected clients."""
        self._latest_summary = summary
        self.hub.broadcast_summary(summary.model_dump())

    def record_vandalism_assessment(self, assessment: VandalismAssessment) -> None:
        """Cache a bounded VandalismAssessment and broadcast it to matching clients."""
        self._vandalism_assessments[assessment.event_id] = assessment
        self._vandalism_assessments.move_to_end(assessment.event_id)
        while len(self._vandalism_assessments) > self.settings.recent_events_limit:
            self._vandalism_assessments.popitem(last=False)
        self.hub.broadcast_vandalism_update(assessment.model_dump(), wiki=assessment.wiki)

    def get_snapshot(self, wiki: str | None = None, now: int | None = None) -> SnapshotPayload:
        """Build a point-in-time snapshot of statistics, recent edits, and AI state."""
        wiki_filter = wiki.strip() if isinstance(wiki, str) and wiki.strip() else None
        stats_snap = self.stats.get_snapshot(now=now, wiki=wiki_filter)
        if wiki_filter is None:
            recent = list(self._recent_edits)
            assessments = dict(self._vandalism_assessments)
        else:
            recent = [edit for edit in self._recent_edits if edit.wiki == wiki_filter]
            assessments = {
                eid: item
                for eid, item in self._vandalism_assessments.items()
                if item.wiki == wiki_filter
            }

        return SnapshotPayload(
            stats=stats_snap,
            recent_edits=recent,
            active_wikis=stats_snap.active_wikis,
            stream_source=self.settings.stream_source,
            stream_state=self._stream_state,
            summary=self._latest_summary,
            vandalism_assessments=assessments,
        )

    def broadcast_stats_tick(self, now: int | None = None) -> None:
        """Push periodic rolling statistics to all connected WebSocket clients."""
        self.hub.broadcast_stats(
            lambda wiki: self.stats.get_snapshot(now=now, wiki=wiki).model_dump()
        )

    def get_health(self) -> HealthResponse:
        """Return operational health and ingestion counters."""
        norm_stats = self.normalizer.stats
        return HealthResponse(
            status="ok",
            clients=self.hub.client_count,
            service="wikipulse-backend",
            stream_source=self.settings.stream_source,
            stream_state=self._stream_state,
            events_received=self._events_received,
            events_processed=norm_stats.processed,
            late_events_dropped=self.stats.late_events_dropped,
            ai_status=self._ai_status,
            ai_provider=self._ai_provider,
            normalizer=norm_stats,
        )
