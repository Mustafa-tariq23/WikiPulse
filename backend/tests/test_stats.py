"""Deterministic unit and replay-invariant tests for RollingStatsEngine."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path

from app.models import NormalizedEdit
from app.normalizer import EventNormalizer
from app.stats import RollingStatsEngine

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_EVENTS_PATH = REPO_ROOT / "sample_events.jsonl"

_COUNTER = 0


def _make_edit(
    *,
    timestamp: int,
    title: str = "Python",
    wiki: str = "enwiki",
    event_type: str = "edit",
    bot: bool = False,
    namespace: int = 0,
    title_url: str | None = None,
) -> NormalizedEdit:
    global _COUNTER
    _COUNTER += 1
    return NormalizedEdit(
        event_id=f"ev-{_COUNTER}",
        type=event_type,
        wiki=wiki,
        title=title,
        title_url=title_url or f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}",
        user="Tester",
        comment="test",
        namespace=namespace,
        timestamp=timestamp,
        bot=bot,
    )


def test_empty_statistics() -> None:
    engine = RollingStatsEngine(mode="live", clock=lambda: 1_700_000_000.0)
    snap = engine.get_snapshot()

    assert snap.edits_per_minute == 0
    assert snap.edits_last_5m == 0
    assert snap.top_pages == []
    assert snap.active_wikis == []
    assert snap.epm_history == []
    assert snap.as_of == 1_700_000_000


def test_single_edit() -> None:
    now = 1_700_000_100
    engine = RollingStatsEngine(mode="live", clock=lambda: float(now))
    assert engine.record(_make_edit(timestamp=now - 5, title="Mars", wiki="enwiki")) is True

    snap = engine.get_snapshot()
    assert snap.edits_per_minute == 1
    assert snap.edits_last_5m == 1
    assert len(snap.top_pages) == 1
    assert snap.top_pages[0].wiki == "enwiki"
    assert snap.top_pages[0].title == "Mars"
    assert snap.top_pages[0].count == 1
    assert snap.active_wikis == ["enwiki"]


def test_multiple_edits_same_page_and_same_title_different_wikis() -> None:
    now = 1_700_000_200
    engine = RollingStatsEngine(mode="live", clock=lambda: float(now))

    for offset in (10, 20, 30):
        engine.record(_make_edit(timestamp=now - offset, title="London", wiki="enwiki"))
    for offset in (5, 15):
        engine.record(_make_edit(timestamp=now - offset, title="London", wiki="frwiki"))

    snap = engine.get_snapshot()
    assert snap.edits_per_minute == 5
    assert snap.edits_last_5m == 5
    assert [(p.wiki, p.title, p.count) for p in snap.top_pages] == [
        ("enwiki", "London", 3),
        ("frwiki", "London", 2),
    ]


def test_multiple_pages_and_wikis_top_10_ordering() -> None:
    now = 1_700_000_500
    engine = RollingStatsEngine(mode="live", clock=lambda: float(now))

    # Create 12 distinct pages with counts 1..12
    for count in range(1, 13):
        wiki = "enwiki" if count % 2 == 0 else "dewiki"
        title = f"Page_{count:02d}"
        for i in range(count):
            engine.record(_make_edit(timestamp=now - i, title=title, wiki=wiki))

    snap = engine.get_snapshot()
    assert len(snap.top_pages) == 10
    counts = [p.count for p in snap.top_pages]
    assert counts == [12, 11, 10, 9, 8, 7, 6, 5, 4, 3]
    assert snap.top_pages[0].title == "Page_12"
    assert snap.top_pages[-1].title == "Page_03"
    assert set(snap.active_wikis) == {"enwiki", "dewiki"}


def test_60_second_window_expiration() -> None:
    t = 1_700_001_000
    engine = RollingStatsEngine(mode="live", clock=lambda: float(t))

    engine.record(_make_edit(timestamp=t - 10, title="Recent"))
    engine.record(_make_edit(timestamp=t - 50, title="Older"))
    assert engine.get_snapshot().edits_per_minute == 2

    # Advance 15 seconds: Older is now 65s old (>60s) -> leaves EPM, remains in 5m Top 10
    t += 15
    snap = engine.get_snapshot()
    assert snap.edits_per_minute == 1
    assert snap.edits_last_5m == 2
    assert len(snap.top_pages) == 2


def test_5_minute_window_expiration_and_memory_cleanup() -> None:
    t = 1_700_002_000
    engine = RollingStatsEngine(mode="live", clock=lambda: float(t))

    engine.record(_make_edit(timestamp=t - 10, title="TempPage", wiki="eswiki"))
    assert engine.get_snapshot().edits_last_5m == 1

    # Advance 301 seconds -> event is 311s old, must expire completely
    t += 301
    snap = engine.get_snapshot()
    assert snap.edits_per_minute == 0
    assert snap.edits_last_5m == 0
    assert snap.top_pages == []
    assert snap.active_wikis == []
    # Verify internal dictionaries purged zero-count keys (no unbounded memory leak)
    assert len(engine._page_counts_5m) == 0
    assert len(engine._page_meta_5m) == 0
    assert len(engine._counts_5m_by_wiki) == 0
    assert len(engine._epm_by_wiki) == 0


def test_exact_window_boundaries() -> None:
    now = 1_700_003_000
    engine = RollingStatsEngine(mode="live", clock=lambda: float(now))

    # Half-open (now - W, now]: exactly 60s old is excluded from EPM, 59s old is included
    engine.record(_make_edit(timestamp=now - 60, title="Exact60"))
    engine.record(_make_edit(timestamp=now - 59, title="Inside59"))
    # Exactly 300s old is excluded from 5m Top-10, 299s old is included
    engine.record(_make_edit(timestamp=now - 300, title="Exact300"))
    engine.record(_make_edit(timestamp=now - 299, title="Inside299"))

    snap = engine.get_snapshot()
    assert snap.edits_per_minute == 1
    assert snap.edits_last_5m == 3
    titles_5m = {p.title for p in snap.top_pages}
    assert titles_5m == {"Inside59", "Exact60", "Inside299"}
    assert "Exact300" not in titles_5m


def test_out_of_order_timestamps_and_lateness_policy() -> None:
    # Replay mode: out-of-order within 5m watermark admitted and evicted at own timestamp
    replay = RollingStatsEngine(mode="replay")
    replay.record(_make_edit(timestamp=1_700_004_100, title="First"))
    assert replay.record(_make_edit(timestamp=1_700_004_050, title="OutOfOrder50s")) is True
    assert replay.record(_make_edit(timestamp=1_700_004_010, title="OutOfOrder90s")) is True

    snap = replay.get_snapshot()
    assert snap.as_of == 1_700_004_100
    assert snap.edits_per_minute == 2  # 100 and 50 are within 60s; 10 is 90s old
    assert snap.edits_last_5m == 3

    # Replay event older than 5m behind watermark is dropped
    assert replay.record(_make_edit(timestamp=1_700_003_800, title="TooOldReplay")) is False
    assert replay.late_events_dropped == 1

    # Live mode: respects max_lateness_seconds policy and future skew clamping
    now = 1_700_005_000
    live = RollingStatsEngine(mode="live", clock=lambda: float(now), max_lateness_seconds=120)
    assert live.record(_make_edit(timestamp=now - 119, title="AcceptedLate")) is True
    assert live.record(_make_edit(timestamp=now - 120, title="DroppedLate")) is False
    assert live.late_events_dropped == 1

    # Future skew (> now + 5) clamped to `now` so it expires on schedule
    assert live.record(_make_edit(timestamp=now + 500, title="FutureSkew")) is True
    assert live.get_snapshot(now=now + 301).edits_last_5m == 0


def test_wiki_filtering_consistency() -> None:
    now = 1_700_006_000
    engine = RollingStatsEngine(mode="live", clock=lambda: float(now))

    engine.record(_make_edit(timestamp=now - 10, title="AI", wiki="enwiki"))
    engine.record(_make_edit(timestamp=now - 120, title="AI", wiki="enwiki"))
    engine.record(_make_edit(timestamp=now - 15, title="IA", wiki="frwiki"))
    engine.record(_make_edit(timestamp=now - 20, title="KI", wiki="dewiki"))

    fr_snap = engine.get_snapshot(wiki="frwiki")
    assert fr_snap.wiki_filter == "frwiki"
    assert fr_snap.edits_per_minute == 1
    assert fr_snap.edits_last_5m == 1
    assert [(p.wiki, p.title, p.count) for p in fr_snap.top_pages] == [("frwiki", "IA", 1)]
    # active_wikis always stays global so the UI filter selector keeps all wikis
    assert set(fr_snap.active_wikis) == {"enwiki", "frwiki", "dewiki"}
    assert sum(pt.count for pt in fr_snap.epm_history) == 1


def test_excludes_log_and_categorize_events() -> None:
    now = 1_700_007_000
    engine = RollingStatsEngine(mode="live", clock=lambda: float(now))

    assert engine.record(_make_edit(timestamp=now - 5, event_type="edit", title="A")) is True
    assert engine.record(_make_edit(timestamp=now - 4, event_type="new", title="B")) is True
    assert engine.record(_make_edit(timestamp=now - 3, event_type="log", title="C")) is False
    assert engine.record(_make_edit(timestamp=now - 2, event_type="categorize", title="D")) is False

    snap = engine.get_snapshot()
    assert snap.edits_per_minute == 2
    assert snap.edits_last_5m == 2
    assert {p.title for p in snap.top_pages} == {"A", "B"}


def test_bot_edits_and_all_namespaces_counted() -> None:
    now = 1_700_008_000
    engine = RollingStatsEngine(mode="live", clock=lambda: float(now))

    assert engine.record(_make_edit(timestamp=now - 5, title="BotPage", bot=True, namespace=6)) is True
    assert engine.record(_make_edit(timestamp=now - 3, title="Talk:BotPage", bot=False, namespace=1)) is True

    snap = engine.get_snapshot()
    assert snap.edits_per_minute == 2
    assert snap.edits_last_5m == 2
    assert {p.title for p in snap.top_pages} == {"BotPage", "Talk:BotPage"}


def test_advancing_time_without_new_events_decays_stats() -> None:
    clock_now = [1_700_009_000]
    engine = RollingStatsEngine(mode="live", clock=lambda: float(clock_now[0]))

    engine.record(_make_edit(timestamp=clock_now[0] - 5, title="QuietPage"))
    assert engine.get_snapshot().edits_per_minute == 1
    assert engine.get_snapshot().edits_last_5m == 1

    # 60s of silence -> EPM decays to 0 while 5m Top-10 still retains the edit
    clock_now[0] += 60
    mid_snap = engine.get_snapshot()
    assert mid_snap.edits_per_minute == 0
    assert mid_snap.edits_last_5m == 1
    assert len(mid_snap.top_pages) == 1

    # 300s of silence -> 5m window clears completely
    clock_now[0] += 240
    idle_snap = engine.get_snapshot()
    assert idle_snap.edits_per_minute == 0
    assert idle_snap.edits_last_5m == 0
    assert idle_snap.top_pages == []


def test_epm_history_ten_minute_buckets_separate_from_windows() -> None:
    # Minute 100..111 (epoch seconds 6000..6719)
    engine = RollingStatsEngine(mode="replay")
    for minute_idx in range(100, 112):
        # Record 2 events per minute in enwiki, 1 in frwiki
        ts = minute_idx * 60 + 10
        engine.record(_make_edit(timestamp=ts, wiki="enwiki", title="P1"))
        engine.record(_make_edit(timestamp=ts + 1, wiki="enwiki", title="P1"))
        engine.record(_make_edit(timestamp=ts + 2, wiki="frwiki", title="P2"))

    snap_global = engine.get_snapshot()
    assert len(snap_global.epm_history) == 10
    assert all(pt.count == 3 for pt in snap_global.epm_history)
    # 5m window holds minutes 107..111 (plus partial 106 depending on sec offset) while history retains 10 buckets
    assert len(engine._history_global) == 10

    snap_fr = engine.get_snapshot(wiki="frwiki")
    assert len(snap_fr.epm_history) == 10
    assert all(pt.count == 1 for pt in snap_fr.epm_history)


def test_sample_events_jsonl_replay_matches_programmatic_reference() -> None:
    normalizer = EventNormalizer(mode="replay")
    engine = RollingStatsEngine(mode="replay")

    counted_events: list[NormalizedEdit] = []
    with SAMPLE_EVENTS_PATH.open("r", encoding="utf-8") as fh:
        for line in fh:
            edit = normalizer.normalize_line(line)
            if edit is not None:
                recorded = engine.record(edit)
                if edit.type in {"edit", "new"} and recorded:
                    counted_events.append(edit)

    watermark = max(e.timestamp for e in counted_events)
    expected_epm = sum(1 for e in counted_events if e.timestamp > watermark - 60)
    expected_5m = [e for e in counted_events if e.timestamp > watermark - 300]
    page_counts = Counter((e.wiki, e.title) for e in expected_5m)
    page_last_edited: dict[tuple[str, str], int] = {}
    for e in expected_5m:
        key = (e.wiki, e.title)
        page_last_edited[key] = max(page_last_edited.get(key, e.timestamp), e.timestamp)
    expected_top_pages = sorted(
        page_counts.items(),
        key=lambda item: (-item[1], -page_last_edited[item[0]], item[0][0], item[0][1]),
    )[:10]

    snap = engine.get_snapshot()
    assert snap.as_of == watermark
    assert snap.edits_per_minute == expected_epm
    assert snap.edits_last_5m == len(expected_5m)
    assert [(p.wiki, p.title, p.count) for p in snap.top_pages] == [
        (w, t, c) for (w, t), c in expected_top_pages
    ]

    # Verify per-wiki consistency against programmatic reference
    fr_snap = engine.get_snapshot(wiki="frwiki")
    expected_fr_epm = sum(1 for e in counted_events if e.wiki == "frwiki" and e.timestamp > watermark - 60)
    expected_fr_5m = [e for e in expected_5m if e.wiki == "frwiki"]
    assert fr_snap.edits_per_minute == expected_fr_epm
    assert fr_snap.edits_last_5m == len(expected_fr_5m)
