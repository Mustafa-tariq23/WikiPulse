"""Unit and dataset-invariant tests for EventNormalizer."""

from __future__ import annotations

import json
from pathlib import Path

from app.normalizer import EventNormalizer

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_EVENTS_PATH = REPO_ROOT / "sample_events.jsonl"


def _base_event(**overrides: object) -> dict[str, object]:
    event: dict[str, object] = {
        "$schema": "/mediawiki/recentchange/1.0.0",
        "meta": {
            "uri": "https://en.wikipedia.org/wiki/Renewable_energy",
            "id": "021ebf8c-5ca5-5656-99d7-0375c3926734",
            "dt": "2026-11-18T10:00:00Z",
            "domain": "en.wikipedia.org",
        },
        "id": 176200004,
        "type": "edit",
        "namespace": 0,
        "title": "Renewable energy",
        "title_url": "https://en.wikipedia.org/wiki/Renewable_energy",
        "comment": "/* Overview */ Clarified wording",
        "timestamp": 1794996000,
        "user": "ExampleBot04",
        "bot": True,
        "minor": False,
        "server_name": "en.wikipedia.org",
        "wiki": "enwiki",
        "length": {"old": 13829, "new": 14031},
        "revision": {"old": 10000004, "new": 10000005},
    }
    event.update(overrides)
    return event


def test_valid_edit_event() -> None:
    normalizer = EventNormalizer()
    edit = normalizer.normalize_dict(_base_event())

    assert edit is not None
    assert edit.event_id == "021ebf8c-5ca5-5656-99d7-0375c3926734"
    assert edit.type == "edit"
    assert edit.wiki == "enwiki"
    assert edit.title == "Renewable energy"
    assert edit.user == "ExampleBot04"
    assert edit.comment == "/* Overview */ Clarified wording"
    assert edit.namespace == 0
    assert edit.timestamp == 1794996000
    assert edit.bot is True
    assert edit.minor is False
    assert edit.length_old == 13829
    assert edit.length_new == 14031
    assert edit.length_delta == 202
    assert edit.revision_old == 10000004
    assert edit.revision_new == 10000005
    assert normalizer.stats.processed == 1


def test_new_page_event_nullable_revision_old() -> None:
    normalizer = EventNormalizer()
    payload = _base_event(
        type="new",
        minor=True,
        bot=False,
        length={"old": 0, "new": 23290},
        revision={"old": None, "new": 10000007},
    )
    edit = normalizer.normalize_dict(payload)

    assert edit is not None
    assert edit.type == "new"
    assert edit.length_old == 0
    assert edit.length_new == 23290
    assert edit.length_delta == 23290
    assert edit.revision_old is None
    assert edit.revision_new == 10000007


def test_log_and_categorize_events() -> None:
    normalizer = EventNormalizer()

    log_payload = {
        "meta": {"id": "log-1", "dt": "2026-11-18T10:00:00Z"},
        "id": 1,
        "type": "log",
        "namespace": -1,
        "title": "Mars",
        "user": "ExampleEditor002",
        "timestamp": 1794996000,
        "wiki": "enwiki",
        "bot": False,
        "log_type": "delete",
        "log_action": "protect",
    }
    cat_payload = {
        "meta": {"id": "cat-1", "dt": "2026-11-18T10:00:08Z"},
        "id": 2,
        "type": "categorize",
        "namespace": 0,
        "title": "London",
        "user": "ExampleBot18",
        "timestamp": 1794996008,
        "wiki": "enwiki",
        "bot": True,
    }

    log_edit = normalizer.normalize_dict(log_payload)
    cat_edit = normalizer.normalize_dict(cat_payload)

    assert log_edit is not None
    assert log_edit.type == "log"
    assert log_edit.namespace == -1
    assert log_edit.log_type == "delete"
    assert log_edit.log_action == "protect"
    assert log_edit.length_old is None
    assert log_edit.revision_new is None

    assert cat_edit is not None
    assert cat_edit.type == "categorize"
    assert cat_edit.bot is True
    assert cat_edit.log_type is None
    assert cat_edit.length_delta is None


def test_missing_optional_and_core_fields_fallbacks() -> None:
    normalizer = EventNormalizer()
    payload = {
        "meta": {"id": "fallback-1", "dt": "2026-11-18T10:00:00Z", "domain": "fr.wikipedia.org"},
        "type": "edit",
        "title_url": "https://fr.wikipedia.org/wiki/Changement_climatique",
        "timestamp": 1794996000,
    }
    edit = normalizer.normalize_dict(payload)

    assert edit is not None
    assert edit.wiki == "frwiki"
    assert edit.title == "Changement climatique"
    assert edit.user == "unknown"
    assert edit.comment == ""
    assert edit.namespace == 0
    assert edit.bot is False
    assert edit.minor is False
    assert edit.length_old is None
    assert edit.length_delta is None


def test_millisecond_and_fallback_timestamps() -> None:
    # 1. Millisecond timestamp normalization
    norm_ms = EventNormalizer()
    ms_edit = norm_ms.normalize_dict(_base_event(timestamp=1794996015000))
    assert ms_edit is not None
    assert ms_edit.timestamp == 1794996015

    # 2. Missing/invalid timestamp resolves from meta.dt before clock
    clock_called = False

    def fail_if_called() -> float:
        nonlocal clock_called
        clock_called = True
        return 9999999999.0

    norm_dt = EventNormalizer(mode="live", clock=fail_if_called)
    no_ts_payload = _base_event()
    del no_ts_payload["timestamp"]
    dt_edit = norm_dt.normalize_dict(no_ts_payload)
    assert dt_edit is not None
    assert dt_edit.timestamp == 1794996000
    assert clock_called is False

    bad_ts_payload = _base_event(
        meta={"id": "bad-ts", "dt": "2026-11-18T10:01:00Z"},
        timestamp="not-a-number",
    )
    bad_ts_edit = norm_dt.normalize_dict(bad_ts_payload)
    assert bad_ts_edit is not None
    assert bad_ts_edit.timestamp == 1794996060
    assert clock_called is False

    # 3. Live mode falls back to clock() when both timestamp and meta.dt are missing
    norm_live = EventNormalizer(mode="live", clock=lambda: 1700000123.9)
    live_edit = norm_live.normalize_dict({"meta": {"id": "live-no-ts"}, "type": "edit", "title": "A"})
    assert live_edit is not None
    assert live_edit.timestamp == 1700000123

    # 4. Replay mode drops if no watermark exists yet, then uses watermark deterministically
    norm_replay = EventNormalizer(mode="replay", clock=lambda: 9999999999.0)
    dropped = norm_replay.normalize_dict({"meta": {"id": "replay-early"}, "type": "edit", "title": "A"})
    assert dropped is None
    assert norm_replay.stats.missing_timestamp_dropped == 1

    seed = norm_replay.normalize_dict(_base_event(timestamp=1794996200))
    assert seed is not None
    replayed = norm_replay.normalize_dict({"meta": {"id": "replay-no-ts"}, "type": "edit", "title": "B"})
    assert replayed is not None
    assert replayed.timestamp == 1794996200


def test_missing_identifiers_fallback_chain() -> None:
    normalizer = EventNormalizer()

    # Missing meta -> falls back to rc-{id}
    no_meta = _base_event(id=176201941)
    del no_meta["meta"]
    e1 = normalizer.normalize_dict(no_meta)
    assert e1 is not None
    assert e1.event_id == "rc-176201941"
    assert normalizer.stats.generated_ids == 0

    # Missing both meta.id and id -> generates synthetic ID and increments counter
    no_ids = {"type": "edit", "timestamp": 1794996000, "title": "Test"}
    e2 = normalizer.normalize_dict(no_ids)
    assert e2 is not None
    assert e2.event_id.startswith("gen-")
    assert normalizer.stats.generated_ids == 1


def test_invalid_json_and_malformed_structures() -> None:
    normalizer = EventNormalizer()

    assert normalizer.normalize_line("") is None
    assert normalizer.normalize_line('{"meta":{"id":"x"},"type":"edit"') is None  # truncated
    assert normalizer.normalize_line("[1, 2, 3]") is None  # non-dict
    assert normalizer.normalize_line('"just a string"') is None  # non-dict
    assert normalizer.normalize_dict({"meta": {"id": "no-type"}, "title": "X"}) is None  # missing type

    # Wrong nested types for meta/length/revision/namespace should not crash
    weird = normalizer.normalize_dict(
        {
            "meta": "bad-meta",
            "id": 55,
            "type": "edit",
            "namespace": "bad-ns",
            "timestamp": 1794996000,
            "length": ["not", "a", "dict"],
            "revision": 123,
        }
    )
    assert weird is not None
    assert weird.event_id == "rc-55"
    assert weird.namespace == 0
    assert weird.length_old is None
    assert weird.revision_new is None
    assert normalizer.stats.malformed == 4


def test_boolean_field_normalization() -> None:
    normalizer = EventNormalizer()
    cases = [
        ("b1", "true", "0", True, False),
        ("b2", "FALSE", "yes", False, True),
        ("b3", 1, 0, True, False),
        ("b4", "invalid", None, False, False),
    ]
    for eid, bot_val, minor_val, exp_bot, exp_minor in cases:
        edit = normalizer.normalize_dict(
            _base_event(meta={"id": eid, "dt": "2026-11-18T10:00:00Z"}, bot=bot_val, minor=minor_val)
        )
        assert edit is not None
        assert edit.bot is exp_bot
        assert edit.minor is exp_minor


def test_duplicate_detection_and_bounded_lru_eviction() -> None:
    normalizer = EventNormalizer(max_seen_ids=2)

    assert normalizer.normalize_dict(_base_event(meta={"id": "id-1", "dt": "2026-11-18T10:00:00Z"})) is not None
    assert normalizer.normalize_dict(_base_event(meta={"id": "id-1", "dt": "2026-11-18T10:00:00Z"})) is None
    assert normalizer.normalize_dict(_base_event(meta={"id": "id-1", "dt": "2026-11-18T10:00:00Z"})) is None
    assert normalizer.stats.duplicates == 2

    # Fill capacity (max_seen_ids=2) so id-1 is evicted after id-2 and id-3
    assert normalizer.normalize_dict(_base_event(meta={"id": "id-2", "dt": "2026-11-18T10:00:00Z"})) is not None
    assert normalizer.normalize_dict(_base_event(meta={"id": "id-3", "dt": "2026-11-18T10:00:00Z"})) is not None
    assert normalizer.normalize_dict(_base_event(meta={"id": "id-1", "dt": "2026-11-18T10:00:00Z"})) is not None


def test_sample_events_jsonl_programmatic_invariants() -> None:
    """Verify EventNormalizer against all lines of sample_events.jsonl programmatically."""
    expected_malformed = 0
    seen_canonical_ids: set[str] = set()
    expected_duplicates = 0
    expected_unique = 0

    with SAMPLE_EVENTS_PATH.open("r", encoding="utf-8") as fh:
        raw_lines = fh.readlines()

    for line in raw_lines:
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            expected_malformed += 1
            continue
        meta = obj.get("meta")
        mid = meta.get("id") if isinstance(meta, dict) and isinstance(meta.get("id"), str) else None
        eid = mid or f"rc-{obj['id']}"
        if eid in seen_canonical_ids:
            expected_duplicates += 1
        else:
            seen_canonical_ids.add(eid)
            expected_unique += 1

    normalizer = EventNormalizer(mode="replay")
    normalized_events = []
    for line in raw_lines:
        item = normalizer.normalize_line(line)
        if item is not None:
            normalized_events.append(item)

    stats = normalizer.stats
    assert len(normalized_events) == expected_unique
    assert stats.processed == expected_unique
    assert stats.malformed == expected_malformed
    assert stats.duplicates == expected_duplicates
    assert stats.missing_timestamp_dropped == 0
    assert stats.generated_ids == 0
    # Ensure every timestamp was normalized to 10-digit seconds (no ms left behind)
    assert all(1_000_000_000 <= e.timestamp <= 2_000_000_000 for e in normalized_events)
