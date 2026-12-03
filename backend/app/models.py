"""Strongly typed Pydantic models for WikiPulse backend and normalized events."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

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
PulseSummaryStatus = Literal["ready", "unavailable", "empty", "error"]
VandalismClassification = Literal["likely_suspicious", "needs_review", "insufficient_evidence"]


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
    ai_status: Literal["available", "unavailable"] = "unavailable"
    ai_provider: str = "none"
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


class PulseSummary(BaseModel):
    """Global AI pulse summary broadcast periodically to connected clients."""

    model_config = ConfigDict(frozen=True)

    text: str
    generated_at: int
    status: PulseSummaryStatus = "ready"
    scope: Literal["global"] = "global"
    window_minutes: int = 5
    edits_per_minute: int = 0
    edits_last_5m: int = 0
    error: str | None = None


class VandalismAssessment(BaseModel):
    """Structured metadata-based vandalism assessment for a candidate event."""

    model_config = ConfigDict(frozen=True)

    event_id: str
    wiki: str
    classification: VandalismClassification
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str
    signals: list[str]
    metadata_limitation: str = (
        "Assessment is based on Wikimedia event metadata only; article diffs and full "
        "content are unavailable, so vandalism cannot be proven from metadata alone."
    )
    assessed_at: int
    source: Literal["ai", "heuristic"] = "ai"


class SnapshotPayload(BaseModel):
    """Initial snapshot and /api/snapshot payload."""

    model_config = ConfigDict(frozen=True)

    stats: StatsSnapshot
    recent_edits: list[NormalizedEdit]
    active_wikis: list[str]
    stream_source: StreamSource
    stream_state: StreamState
    summary: PulseSummary | None = None
    vandalism_assessments: dict[str, VandalismAssessment] = Field(default_factory=dict)
