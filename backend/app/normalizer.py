"""Wikimedia EventStreams recentchange event parsing, normalization, and deduplication."""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timezone
import json
import logging
import math
import time
from typing import Any, Callable, Literal
from urllib.parse import unquote
from uuid import uuid4

from pydantic import ValidationError

from app.models import NormalizedEdit, NormalizerStats

logger = logging.getLogger(__name__)

_MS_THRESHOLD = 100_000_000_000  # 1e11: distinguishes 13-digit ms from 10-digit epoch seconds
_SPECIAL_DOMAINS = {
    "commons.wikimedia.org": "commonswiki",
    "www.wikidata.org": "wikidatawiki",
    "meta.wikimedia.org": "metawiki",
    "species.wikimedia.org": "specieswiki",
}


def _normalize_bool(value: Any, default: bool = False) -> bool:
    """Normalize booleans, 0/1 ints, and common string representations safely."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value == 1:
            return True
        if value == 0:
            return False
        return default
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if cleaned in {"true", "1", "yes"}:
            return True
        if cleaned in {"false", "0", "no"}:
            return False
    return default


def _safe_int(value: Any) -> int | None:
    """Return int only if value is a genuine int (excluding bool)."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _non_empty_str(value: Any) -> str | None:
    """Return stripped string if non-empty, otherwise None."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped:
            return stripped
    return None


def _parse_iso_dt(dt_value: Any) -> int | None:
    """Parse an ISO-8601 UTC timestamp string (e.g. meta.dt) into epoch seconds."""
    dt_str = _non_empty_str(dt_value)
    if dt_str is None:
        return None
    try:
        parsed = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp())


def _normalize_timestamp(
    raw: dict[str, Any],
    *,
    mode: Literal["live", "replay"],
    clock: Callable[[], float],
    last_watermark: int | None,
) -> int | None:
    """Resolve event timestamp via numeric timestamp -> meta.dt -> mode-specific fallback."""
    ts_raw = raw.get("timestamp")
    if isinstance(ts_raw, (int, float)) and not isinstance(ts_raw, bool):
        if math.isfinite(ts_raw) and ts_raw >= 0:
            return int(ts_raw // 1000) if ts_raw > _MS_THRESHOLD else int(ts_raw)

    meta = raw.get("meta")
    if isinstance(meta, dict):
        from_meta = _parse_iso_dt(meta.get("dt"))
        if from_meta is not None:
            return from_meta

    # Final fallback differs by mode so replay remains deterministic without wall-clock drift.
    if mode == "live":
        return int(clock())
    return last_watermark


def _extract_event_id(raw: dict[str, Any]) -> tuple[str, bool]:
    """Extract canonical event ID: meta.id -> rc-{id} -> generated UUID."""
    meta = raw.get("meta")
    if isinstance(meta, dict):
        meta_id = _non_empty_str(meta.get("id"))
        if meta_id is not None:
            return meta_id, False

    raw_id = raw.get("id")
    int_id = _safe_int(raw_id)
    if int_id is not None:
        return f"rc-{int_id}", False
    str_id = _non_empty_str(raw_id)
    if str_id is not None:
        return f"rc-{str_id}", False

    return f"gen-{uuid4()}", True


def _extract_wiki(raw: dict[str, Any]) -> str:
    """Extract wiki code directly or infer from server_name / meta.domain."""
    wiki = _non_empty_str(raw.get("wiki"))
    if wiki is not None:
        return wiki

    meta = raw.get("meta")
    domain = _non_empty_str(raw.get("server_name")) or (
        _non_empty_str(meta.get("domain")) if isinstance(meta, dict) else None
    )
    if domain is not None:
        lower = domain.lower()
        if lower in _SPECIAL_DOMAINS:
            return _SPECIAL_DOMAINS[lower]
        if lower.endswith(".wikipedia.org"):
            lang = lower.split(".", 1)[0].replace("-", "_")
            if lang:
                return f"{lang}wiki"
    return "unknown"


def _extract_title(raw: dict[str, Any]) -> str:
    """Extract page title directly or decode from title_url / meta.uri."""
    title = _non_empty_str(raw.get("title"))
    if title is not None:
        return title

    meta = raw.get("meta")
    url = _non_empty_str(raw.get("title_url")) or (
        _non_empty_str(meta.get("uri")) if isinstance(meta, dict) else None
    )
    if url is not None and "/wiki/" in url:
        slug = url.split("/wiki/", 1)[1].split("#", 1)[0].split("?", 1)[0]
        decoded = unquote(slug).replace("_", " ").strip()
        if decoded:
            return decoded
    return "(untitled)"


def _extract_length(raw: dict[str, Any]) -> tuple[int | None, int | None, int | None]:
    """Safely extract length.old, length.new, and compute length_delta."""
    length = raw.get("length")
    if not isinstance(length, dict):
        return None, None, None
    old_len = _safe_int(length.get("old"))
    new_len = _safe_int(length.get("new"))
    delta = (new_len - old_len) if (old_len is not None and new_len is not None) else None
    return old_len, new_len, delta


def _extract_revision(raw: dict[str, Any]) -> tuple[int | None, int | None]:
    """Safely extract revision.old (nullable on new pages) and revision.new."""
    revision = raw.get("revision")
    if not isinstance(revision, dict):
        return None, None
    return _safe_int(revision.get("old")), _safe_int(revision.get("new"))


class EventNormalizer:
    """Validates, normalizes, and deduplicates Wikimedia recentchange events."""

    def __init__(
        self,
        *,
        mode: Literal["live", "replay"] = "live",
        clock: Callable[[], float] = time.time,
        max_seen_ids: int = 10_000,
        deduplicate: bool = True,
    ) -> None:
        if max_seen_ids < 1:
            raise ValueError("max_seen_ids must be >= 1")
        self._mode = mode
        self._clock = clock
        self._max_seen_ids = max_seen_ids
        self._deduplicate = deduplicate
        self._seen_ids: OrderedDict[str, None] = OrderedDict()
        self._last_watermark: int | None = None

        self._processed = 0
        self._malformed = 0
        self._duplicates = 0
        self._missing_timestamp_dropped = 0
        self._generated_ids = 0

    @property
    def stats(self) -> NormalizerStats:
        """Return a snapshot of normalization counters."""
        return NormalizerStats(
            processed=self._processed,
            malformed=self._malformed,
            duplicates=self._duplicates,
            missing_timestamp_dropped=self._missing_timestamp_dropped,
            generated_ids=self._generated_ids,
        )

    def _is_duplicate(self, event_id: str) -> bool:
        """Check and update bounded LRU cache of seen event IDs."""
        if not self._deduplicate:
            return False
        if event_id in self._seen_ids:
            self._seen_ids.move_to_end(event_id)
            return True
        self._seen_ids[event_id] = None
        if len(self._seen_ids) > self._max_seen_ids:
            self._seen_ids.popitem(last=False)
        return False

    def normalize_line(self, raw_line: str) -> NormalizedEdit | None:
        """Parse a raw JSON line and normalize it, returning None on blank/invalid input."""
        stripped = raw_line.strip()
        if not stripped:
            return None
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError as exc:
            self._malformed += 1
            logger.warning("Skipping malformed JSON event: %s", exc)
            return None
        return self.normalize_dict(payload)

    def normalize_dict(self, payload: Any) -> NormalizedEdit | None:
        """Normalize an already-decoded JSON payload into a NormalizedEdit."""
        if not isinstance(payload, dict):
            self._malformed += 1
            logger.warning("Skipping non-object event payload of type %s", type(payload).__name__)
            return None

        event_type = _non_empty_str(payload.get("type"))
        if event_type is None:
            self._malformed += 1
            logger.warning("Skipping event missing required 'type' field")
            return None

        timestamp = _normalize_timestamp(
            payload,
            mode=self._mode,
            clock=self._clock,
            last_watermark=self._last_watermark,
        )
        if timestamp is None:
            self._missing_timestamp_dropped += 1
            logger.warning("Dropping replay event missing timestamp and meta.dt before watermark")
            return None
        if self._last_watermark is None or timestamp > self._last_watermark:
            self._last_watermark = timestamp

        event_id, was_generated = _extract_event_id(payload)
        if was_generated:
            self._generated_ids += 1

        if self._is_duplicate(event_id):
            self._duplicates += 1
            return None

        raw_comment = payload.get("comment")
        comment = raw_comment.replace("\x00", "") if isinstance(raw_comment, str) else ""

        namespace = _safe_int(payload.get("namespace"))
        length_old, length_new, length_delta = _extract_length(payload)
        revision_old, revision_new = _extract_revision(payload)

        try:
            edit = NormalizedEdit(
                event_id=event_id,
                type=event_type,
                wiki=_extract_wiki(payload),
                title=_extract_title(payload),
                title_url=_non_empty_str(payload.get("title_url")),
                user=_non_empty_str(payload.get("user")) or "unknown",
                comment=comment,
                namespace=namespace if namespace is not None else 0,
                timestamp=timestamp,
                bot=_normalize_bool(payload.get("bot"), default=False),
                minor=_normalize_bool(payload.get("minor"), default=False),
                length_old=length_old,
                length_new=length_new,
                length_delta=length_delta,
                revision_old=revision_old,
                revision_new=revision_new,
                log_type=_non_empty_str(payload.get("log_type")),
                log_action=_non_empty_str(payload.get("log_action")),
            )
        except ValidationError as exc:
            self._malformed += 1
            logger.warning("Skipping event failing model validation: %s", exc)
            return None

        self._processed += 1
        return edit
