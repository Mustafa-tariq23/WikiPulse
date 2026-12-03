"""Rolling statistics engine for WikiPulse (1m EPM, 5m Top-10, 10m EPM history)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import heapq
import time
from typing import Callable, Literal

from app.models import EpmHistoryPoint, NormalizedEdit, StatsSnapshot, TopPage

COUNTED_EVENT_TYPES: frozenset[str] = frozenset({"edit", "new"})
_FUTURE_SKEW_TOLERANCE_SECONDS = 5


def _format_minute_iso(minute_epoch: int) -> str:
    """Format a UTC minute index (epoch // 60) as ISO-8601 UTC string."""
    dt = datetime.fromtimestamp(minute_epoch * 60, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:00Z")


class RollingStatsEngine:
    """Maintains rolling 60s EPM, 5m Top-10 pages, and separate 10m EPM history buckets.

    Window semantics are half-open `(now - W, now]`: an event at `ts` is included iff
    `ts > now - W` (equivalently evicted once `ts <= now - W`).
    """

    def __init__(
        self,
        *,
        mode: Literal["live", "replay"] = "live",
        clock: Callable[[], float] = time.time,
        max_lateness_seconds: int = 300,
        epm_window_seconds: int = 60,
        top_pages_window_seconds: int = 300,
        history_minutes: int = 10,
    ) -> None:
        if max_lateness_seconds < 1 or epm_window_seconds < 1 or top_pages_window_seconds < 1:
            raise ValueError("Window and lateness bounds must be >= 1")
        if history_minutes < 1:
            raise ValueError("history_minutes must be >= 1")

        self._mode = mode
        self._clock = clock
        self._max_lateness_seconds = max_lateness_seconds
        self._epm_window_seconds = epm_window_seconds
        self._top_pages_window_seconds = top_pages_window_seconds
        self._history_minutes = history_minutes

        self._seq = 0
        self._watermark: int | None = None
        self._late_events_dropped = 0
        self._has_recorded_events = False

        # Rolling 60s EPM structures: heap of (ts, seq, wiki) + counters
        self._epm_heap: list[tuple[int, int, str]] = []
        self._epm_total = 0
        self._epm_by_wiki: dict[str, int] = defaultdict(int)

        # Rolling 5m Top-10 structures: heap of (ts, seq, wiki, title) + counters/metadata
        self._window_5m_heap: list[tuple[int, int, str, str]] = []
        self._total_5m = 0
        self._counts_5m_by_wiki: dict[str, int] = defaultdict(int)
        self._page_counts_5m: dict[tuple[str, str], int] = defaultdict(int)
        self._page_meta_5m: dict[tuple[str, str], tuple[str | None, int]] = {}

        # Separate 10-minute EPM history buckets keyed by minute_epoch = ts // 60
        self._history_global: dict[int, int] = defaultdict(int)
        self._history_by_wiki: dict[str, dict[int, int]] = defaultdict(lambda: defaultdict(int))

    @property
    def late_events_dropped(self) -> int:
        """Number of counted-type events dropped for exceeding lateness limits."""
        return self._late_events_dropped

    def _resolve_reference_now(self, now: int | None, candidate_ts: int | None = None) -> int:
        """Determine the reference timestamp for recording or snapshotting."""
        if now is not None:
            return int(now)
        if self._mode == "replay":
            if candidate_ts is not None:
                if self._watermark is None or candidate_ts > self._watermark:
                    self._watermark = candidate_ts
            return self._watermark if self._watermark is not None else 0
        return int(self._clock())

    def record(self, edit: NormalizedEdit, *, now: int | None = None) -> bool:
        """Register a normalized event. Returns True if counted, False if excluded or late."""
        if edit.type not in COUNTED_EVENT_TYPES:
            return False

        ref_now = self._resolve_reference_now(now, candidate_ts=edit.timestamp)

        effective_ts = edit.timestamp
        if self._mode == "live":
            # Clamp minor future clock skew so entries cannot outlive the 5-minute window.
            if effective_ts > ref_now + _FUTURE_SKEW_TOLERANCE_SECONDS:
                effective_ts = ref_now
            allowed_lateness = min(self._top_pages_window_seconds, self._max_lateness_seconds)
            if effective_ts <= ref_now - allowed_lateness:
                self._late_events_dropped += 1
                return False
        else:
            if effective_ts <= ref_now - self._top_pages_window_seconds:
                self._late_events_dropped += 1
                return False

        self._seq += 1
        seq = self._seq
        self._has_recorded_events = True

        # Update 5-minute window structures
        page_key = (edit.wiki, edit.title)
        heapq.heappush(self._window_5m_heap, (effective_ts, seq, edit.wiki, edit.title))
        self._total_5m += 1
        self._counts_5m_by_wiki[edit.wiki] += 1
        self._page_counts_5m[page_key] += 1

        prev_meta = self._page_meta_5m.get(page_key)
        if prev_meta is None:
            self._page_meta_5m[page_key] = (edit.title_url, effective_ts)
        else:
            prev_url, prev_ts = prev_meta
            latest_ts = max(prev_ts, effective_ts)
            latest_url = edit.title_url if effective_ts >= prev_ts and edit.title_url is not None else prev_url
            self._page_meta_5m[page_key] = (latest_url, latest_ts)

        # Update 60-second EPM heap only if event is inside the current 60s window
        if effective_ts > ref_now - self._epm_window_seconds:
            heapq.heappush(self._epm_heap, (effective_ts, seq, edit.wiki))
            self._epm_total += 1
            self._epm_by_wiki[edit.wiki] += 1

        # Update separate 10-minute history buckets
        minute_epoch = effective_ts // 60
        ref_minute = ref_now // 60
        min_kept_minute = ref_minute - (self._history_minutes - 1)
        if minute_epoch >= min_kept_minute:
            self._history_global[minute_epoch] += 1
            self._history_by_wiki[edit.wiki][minute_epoch] += 1

        self._evict(ref_now)
        return True

    def evict(self, now: int | None = None) -> None:
        """Public eviction trigger to expire stale window entries when time advances."""
        ref_now = self._resolve_reference_now(now)
        self._evict(ref_now)

    def _evict(self, ref_now: int) -> None:
        """Evict expired entries from 60s heap, 5m heap, and 10m history buckets."""
        epm_cutoff = ref_now - self._epm_window_seconds
        while self._epm_heap and self._epm_heap[0][0] <= epm_cutoff:
            _, _, wiki = heapq.heappop(self._epm_heap)
            self._epm_total -= 1
            remaining = self._epm_by_wiki[wiki] - 1
            if remaining <= 0:
                del self._epm_by_wiki[wiki]
            else:
                self._epm_by_wiki[wiki] = remaining

        cutoff_5m = ref_now - self._top_pages_window_seconds
        while self._window_5m_heap and self._window_5m_heap[0][0] <= cutoff_5m:
            _, _, wiki, title = heapq.heappop(self._window_5m_heap)
            self._total_5m -= 1

            wiki_rem = self._counts_5m_by_wiki[wiki] - 1
            if wiki_rem <= 0:
                del self._counts_5m_by_wiki[wiki]
            else:
                self._counts_5m_by_wiki[wiki] = wiki_rem

            page_key = (wiki, title)
            page_rem = self._page_counts_5m[page_key] - 1
            if page_rem <= 0:
                del self._page_counts_5m[page_key]
                self._page_meta_5m.pop(page_key, None)
            else:
                self._page_counts_5m[page_key] = page_rem

        min_kept_minute = (ref_now // 60) - (self._history_minutes - 1)
        for bucket in [m for m in self._history_global if m < min_kept_minute]:
            del self._history_global[bucket]

        empty_wikis: list[str] = []
        for wiki, buckets in self._history_by_wiki.items():
            for bucket in [m for m in buckets if m < min_kept_minute]:
                del buckets[bucket]
            if not buckets:
                empty_wikis.append(wiki)
        for wiki in empty_wikis:
            del self._history_by_wiki[wiki]

    def _build_epm_history(self, ref_now: int, wiki_filter: str | None) -> list[EpmHistoryPoint]:
        """Return up to `history_minutes` chronological 1-minute history points."""
        if not self._has_recorded_events:
            return []
        end_minute = ref_now // 60
        start_minute = end_minute - (self._history_minutes - 1)
        buckets = (
            self._history_by_wiki.get(wiki_filter, {})
            if wiki_filter is not None
            else self._history_global
        )
        return [
            EpmHistoryPoint(
                minute=_format_minute_iso(m),
                count=buckets.get(m, 0),
            )
            for m in range(start_minute, end_minute + 1)
        ]

    def get_snapshot(self, now: int | None = None, wiki: str | None = None) -> StatsSnapshot:
        """Compute current rolling statistics snapshot, optionally filtered by wiki."""
        ref_now = self._resolve_reference_now(now)
        self._evict(ref_now)

        wiki_filter = wiki.strip() if isinstance(wiki, str) and wiki.strip() else None

        if wiki_filter is None:
            epm = self._epm_total
            edits_5m = self._total_5m
            candidate_pages = self._page_counts_5m.items()
        else:
            epm = self._epm_by_wiki.get(wiki_filter, 0)
            edits_5m = self._counts_5m_by_wiki.get(wiki_filter, 0)
            candidate_pages = (
                (page_key, count)
                for page_key, count in self._page_counts_5m.items()
                if page_key[0] == wiki_filter
            )

        sorted_pages = sorted(
            candidate_pages,
            key=lambda item: (
                -item[1],
                -self._page_meta_5m[item[0]][1],
                item[0][0],
                item[0][1],
            ),
        )[:10]

        top_pages = [
            TopPage(
                wiki=page_wiki,
                title=page_title,
                title_url=self._page_meta_5m[(page_wiki, page_title)][0],
                count=count,
                last_edited=self._page_meta_5m[(page_wiki, page_title)][1],
            )
            for (page_wiki, page_title), count in sorted_pages
        ]

        active_wikis = [
            w for w, _ in sorted(self._counts_5m_by_wiki.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

        return StatsSnapshot(
            edits_per_minute=epm,
            edits_last_5m=edits_5m,
            epm_history=self._build_epm_history(ref_now, wiki_filter),
            top_pages=top_pages,
            active_wikis=active_wikis,
            wiki_filter=wiki_filter,
            as_of=ref_now,
            epm_window_seconds=self._epm_window_seconds,
            top_pages_window_seconds=self._top_pages_window_seconds,
        )
