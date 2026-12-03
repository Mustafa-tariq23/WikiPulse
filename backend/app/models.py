"""Strongly typed Pydantic models for WikiPulse backend and normalized events."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

TimestampSource = Literal["event_timestamp", "meta_dt", "ingest_time"]
StreamSource = Literal["live", "replay", "none"]
StreamState = Literal[
    "idle",
    "connecting",
    "connected",
    "reconnecting",
    "replaying",
    "completed",
    "disconnected",
]


class NormalizedEdit(BaseModel):
    """Canonical representation of a Wikimedia EventStreams recentchange event."""

    model_config = ConfigDict(frozen=True)

    event_id: str
    type: str
    wiki: str
    title: str
    title_url: str | None = None
    user: str
    comment: str = ""
    namespace: int = 0
    timestamp: int
    timestamp_source: TimestampSource = "event_timestamp"
    bot: bool = False
    minor: bool = False
    length_old: int | None = None
    length_new: int | None = None
    length_delta: int | None = None
    revision_old: int | None = None
    revision_new: int | None = None
    log_type: str | None = None
    log_action: str | None = None


class NormalizerStats(BaseModel):
    """Operational counters exposed by EventNormalizer."""

    processed: int = 0
    malformed: int = 0
    duplicates: int = 0
    missing_timestamp_dropped: int = 0
    generated_ids: int = 0


class HealthResponse(BaseModel):
    """Health check payload preserving starter/stream_client.py top-level keys."""

    status: str = "ok"
    clients: int = 0
    service: str = "wikipulse-backend"
    stream_source: StreamSource = "live"
    stream_state: StreamState = "idle"
    events_received: int = 0
    events_processed: int = 0
    late_events_dropped: int = 0
    normalizer: NormalizerStats


class TopPage(BaseModel):
    """Most-edited page entry within the rolling 5-minute window."""

    model_config = ConfigDict(frozen=True)

    wiki: str
    title: str
    title_url: str | None = None
    count: int
    last_edited: int


class EpmHistoryPoint(BaseModel):
    """One-minute bucket count for the separate 10-minute EPM history."""

    model_config = ConfigDict(frozen=True)

    minute: str
    count: int


class StatsSnapshot(BaseModel):
    """Point-in-time rolling statistics snapshot, globally or filtered by wiki."""

    model_config = ConfigDict(frozen=True)

    edits_per_minute: int
    edits_last_5m: int
    epm_history: list[EpmHistoryPoint]
    top_pages: list[TopPage]
    active_wikis: list[str]
    wiki_filter: str | None = None
    as_of: int
    epm_window_seconds: int = 60
    top_pages_window_seconds: int = 300


class SnapshotPayload(BaseModel):
    """Initial snapshot and /api/snapshot payload."""

    model_config = ConfigDict(frozen=True)

    stats: StatsSnapshot
    recent_edits: list[NormalizedEdit]
    active_wikis: list[str]
    stream_source: StreamSource
    stream_state: StreamState
