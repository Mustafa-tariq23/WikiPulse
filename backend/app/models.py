"""Strongly typed Pydantic models for WikiPulse backend and normalized events."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

TimestampSource = Literal["event_timestamp", "meta_dt", "ingest_time"]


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
    normalizer: NormalizerStats
