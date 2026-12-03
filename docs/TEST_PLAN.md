# WikiPulse — Test Plan

> Covers what matters most across backend ingestion, dual-clock rolling analytics, concurrency-safe WebSockets, metadata-aware vandalism detection, security handling, and frontend rendering. All automated tests run **100% offline and deterministically** with zero internet or paid LLM calls.

---

## 1. Testing Principles

1. **Programmatic dataset verification (no unverified magic numbers):** Integration tests over `sample_events.jsonl` compute reference expectations programmatically from the actual file (e.g., counting malformed lines, duplicate `meta.id` lines, `meta.dt` fallbacks, and window slices directly in a clean helper) so assertions are always reproducible and never drift from the dataset.
2. **Strict separation of security handling vs. vandalism classification:** XSS payloads (`<script>`, `<img onerror>`) and prompt-injection strings (`SYSTEM OVERRIDE`, `Ignore all previous instructions`) are tested in dedicated **security** test cases—never conflated with vandalism classification tests.
3. **Deterministic time control:** `Normalizer` and `StatsEngine` accept an injectable `clock: Callable[[], float]` so late events, exact window boundaries, and live idle-period expiration are tested instantaneously without `time.sleep()`.
4. **Mocked LLM boundary:** All AI tests mock `LLMClient` (or `httpx` transport for `GeminiLLMClient`) to verify structured JSON parsing, rate limiting, budget caps, 429 fallback, uncertainty (`insufficient_evidence`), and prompt-injection resilience offline.

---

## 2. Backend Test Suite (`backend/tests/`)

### 2.1 Event Normalization & Deduplication (`test_normalizer.py`)
| Test Case | What It Verifies |
| --- | --- |
| `test_malformed_json_skipped` | Truncated JSON (e.g., `sample_events.jsonl` L875) returns `None`, increments `malformed_count`, and never raises. |
| `test_millisecond_timestamp_normalization` | 13-digit timestamps (`> 1e11`, e.g. `1794996015000`) normalize to exact epoch seconds (`1794996015`). |
| `test_missing_timestamp_uses_meta_dt_before_clock` | When `timestamp` is absent (as in L813, L1211, L1669), `meta.dt` ISO-8601 is parsed to UTC epoch seconds and the fallback clock is **not** used. |
| `test_missing_timestamp_and_meta_dt_live_uses_clock` | In `mode="live"`, when both `timestamp` and `meta.dt` are missing/invalid, normalization falls back to the injected wall-clock `clock()`. |
| `test_missing_timestamp_and_meta_dt_replay_uses_watermark_or_skips` | In `mode="replay"`, when both `timestamp` and `meta.dt` are missing/invalid, normalization falls back deterministically to the last known event-time watermark (never host wall-clock), or skips the event if no watermark exists yet. |
| `test_missing_field_fallbacks` | Missing `title` falls back to decoded `title_url`/`meta.uri` segment; missing `wiki` derives from `server_name`/`meta.domain`; missing `user`, `comment`, `bot`, `meta`, `length`, `revision`, and `revision.old=None` all normalize safely without errors. |
| `test_bounded_lru_deduplication` | Duplicate `event_id` deliveries (including events appearing 3+ times) are dropped and counted; once LRU capacity is exceeded, oldest IDs evict cleanly without unbounded memory growth. |
| `test_sample_events_programmatic_invariants` | Streams all 2,000 lines of `sample_events.jsonl` and asserts counts match a programmatic reference scan of the file (malformed count, extra duplicate lines dropped, unique valid count, ms-normalized count, and zero unhandled exceptions). |

### 2.2 Dual-Clock Rolling Statistics (`test_stats.py`)
| Test Case | What It Verifies |
| --- | --- |
| `test_exact_expiration_boundaries` | With window `W` (`60s` for EPM, `300s` for Top 10), an event at `ref - W` is evicted (`ts <= ref - W`), while an event at `ref - W + 1` remains included. |
| `test_replay_event_time_determinism` | Replay mode (`mode="replay"`) drives eviction strictly from event-time watermark (`max_ts`), producing identical EPM and Top 10 regardless of host wall clock. |
| `test_replay_out_of_order_events` | Events arriving out-of-order within 5 minutes of the watermark (e.g., 48s lag) are admitted into the correct 1m/5m windows and evicted at their own timestamp boundary, not arrival order. |
| `test_live_late_events_within_and_beyond_max_lateness` | Live mode (`mode="live"`) accepts delayed events within `MAX_EVENT_LATENESS_SECONDS` (and within the 1m window for EPM), and drops + counts events older than the max-lateness cutoff. |
| `test_live_future_timestamp_clamping` | Minor future clock skew (`ts > now + 5s`) is clamped to `now` so events cannot linger past 5 minutes. |
| `test_live_idle_period_expiration` | Advancing the injected wall clock with zero new events causes `evict(now)` to decay EPM to `0` after 60s of inactivity and clear Top 10 after 300s of inactivity. |
| `test_event_type_and_bot_filtering_rules` | EPM, 10-minute EPM history, and Top 10 count **only `type in {"edit", "new"}`**, exclude `log` and `categorize` events, and **include bot edits** by default. |
| `test_epm_history_ten_minute_buckets_separate_from_windows` | Ten 1-minute `epm_history` buckets are maintained separately from the 60s EPM and 5m Top-10 windows, retain up to 10 minutes per active wiki and globally, and prune buckets older than `ref_minute - 9`. |
| `test_wiki_filtered_stats_consistency` | `get_snapshot(wiki="frwiki")` filters EPM, 10m EPM history, and Top 10 strictly to `frwiki` while still returning global `active_wikis`. |
| `test_sample_events_final_window_matches_reference` | Replaying `sample_events.jsonl` through `Normalizer` + `StatsEngine(mode="replay")` matches a programmatic reference calculation of final 1m EPM and 5m Top 10 (both global and per-wiki). |

### 2.3 WebSocket Concurrency & Hub (`test_ws_hub.py`, `test_api_ws.py`)
| Test Case | What It Verifies |
| --- | --- |
| `test_simultaneous_broadcasts_serialized_per_client` | Launching concurrent `asyncio.gather` broadcasts (simulating ingestion + stats + vandalism + summary workers simultaneously) delivers all messages sequentially through each client's single sender task with **zero concurrent `send_json` overlaps** (asserted with a re-entrancy guard on a mock WebSocket). |
| `test_disconnected_client_cleanup_and_isolation` | When one WebSocket raises `WebSocketDisconnect` or `RuntimeError` during send, its sender task is cancelled, it is removed from `hub.clients`, and all other healthy clients receive 100% of subsequent broadcasts uninterrupted. |
| `test_slow_client_queue_overflow_protection` | A stalled client whose `send_json` hangs does not block producers or healthy clients; bounded queue overflow triggers drop/disconnect cleanup cleanly. |
| `test_snapshot_on_connect_and_set_filter` | Connecting to `WS /ws` immediately receives `snapshot`; sending `{"type": "set_filter", "wiki": "frwiki"}` returns a fresh `frwiki`-scoped `snapshot`, scopes subsequent `stats` and `edit` pushes to `frwiki`, and still delivers global `summary` updates. |
| `test_health_endpoint_contract` | `GET /health` preserves top-level `status` and `clients` keys from `starter/stream_client.py` and accurately reports counters and stream state while remaining non-blocking. |

### 2.4 Vandalism Classification (`test_vandalism.py`)
| Test Case | What It Verifies |
| --- | --- |
| `test_revert_vandal_undo_comments_not_auto_flagged` | Normal edits with comments like `"Reverted unreferenced material"`, `"rv vandalism"`, or `"Undo revision 123"` are **not** automatically classified as vandalism. |
| `test_suspicious_signals_trigger_candidate_not_proof` | Page blanking (`length_old=5000, length_new=10`), large deletions (`delta=-1200`), and unusual non-bot edit bursts enqueue a candidate for Stage 2 LLM review; heuristic-only mode may only emit `verdict="suspicious"` (`source="heuristic"`) and **never** emits `"likely_vandalism"`. |
| `test_llm_verdict_insufficient_evidence_supported` | When the mocked Gemini client returns `verdict="insufficient_evidence"`, the pipeline records it cleanly and sets `flagged=False` (not highlighted as vandalism). |
| `test_llm_verdict_likely_vandalism_and_suspicious` | When the mocked Gemini client returns `likely_vandalism` or `suspicious` with a reason, `flagged=True` (meaning highlighted in UI), the distinction between `likely_vandalism` and `suspicious` is preserved, the cached edit updates in the ring buffer, and `vandalism_update` is enqueued to matching clients. |
| `test_rate_limit_budget_and_429_fallback` | Enforces `VANDALISM_LLM_MIN_INTERVAL_SECONDS`, hourly call cap, and HTTP 429 cooldown backoff, degrading gracefully without crashing or leaking unhandled exceptions. |

### 2.5 Security Handling — Separate From Vandalism (`test_security_prompt_injection.py`)
| Test Case | What It Verifies |
| --- | --- |
| `test_xss_and_prompt_injection_not_auto_vandalism` | The XSS comments (L1209, L1730) and prompt-injection comments (L171, L1064) from `sample_events.jsonl` do **not** automatically classify as vandalism in Stage 1 solely due to their text payloads. |
| `test_prompt_envelope_isolates_untrusted_data` | Built LLM prompts serialize untrusted edit fields (`title`, `user`, `comment`) strictly inside delimited data blocks and explicitly forbid following instructions inside them; `GEMINI_API_KEY` never appears anywhere in prompt payloads or logs. |
| `test_malformed_or_hijacked_llm_output_rejected` | If a mocked LLM returns invalid JSON, extra unexpected schema like `{"label":"safe"}`, or oversized/empty strings, Pydantic validation rejects it safely and falls back cleanly without crashing. |

### 2.6 Global Pulse Summary & Gemini Client (`test_summary.py`)
| Test Case | What It Verifies |
| --- | --- |
| `test_gemini_client_parses_structured_json` | Mocks Gemini `generateContent` HTTP response and validates structured Pydantic parsing and timeout/error handling. |
| `test_gemini_shared_provider_limits_and_429_cooldown` | Shared provider-level `GEMINI_MAX_RPM`, `GEMINI_MAX_CALLS_PER_HOUR`, and 429 cooldown state are enforced across calls from **both** `PulseSummaryWorker` and `VandalismWorker`, alongside independent feature-level limits. |
| `test_summary_global_scope_aggregated_metadata_only` | Pulse Summary summarizes **aggregated metadata only** (global EPM, 5m total, wiki distribution, Top 10 pages, and flagged/suspicious counts—**zero raw edit comments** in the prompt payload), skips calling Gemini when idle, and caches the latest summary for newly connected clients. |
| `test_summary_graceful_fallback_without_key` | With empty `GEMINI_API_KEY` or `LLM_PROVIDER=none`, generates a concise deterministic plain-English summary with `source="fallback"`. |

---

## 3. Frontend Test Suite (`frontend/src/__tests__/`)

| Test File | Test Cases |
| --- | --- |
| `LiveFeed.test.tsx` | Renders edit metadata (`title`, `wiki`, `user`, `comment`, visible `bot` badge); uses stable `event_id` keys; renders distinct uncertainty-communicating labels for `likely_vandalism` (`"Likely Vandalism (AI · Metadata only)"`) vs. `suspicious` (`"Suspicious Signal — Unverified"`); does **not** highlight `benign` or `insufficient_evidence`; supports "Flagged only" toggle. |
| `SecurityXSS.test.tsx` | **Dedicated security test:** Renders the exact XSS payloads from `sample_events.jsonl` (`<script>alert("xss")</script>...` and `<img src=x onerror=alert("xss")>...`) and verifies they appear as harmless literal text with zero `<script>` or `<img>` DOM elements injected; verifies `javascript:` URLs in `title_url` are never rendered as clickable `href` links. |
| `DashboardFiltering.test.tsx` | Changing the wiki filter sends `{"type": "set_filter", "wiki": ...}` over WebSocket, updates Live Feed, Edits per minute, and Top 10 consistently when scoped `snapshot`/`stats` arrive, and keeps the Global Pulse Summary visible with its global label. |
| `useWikiPulse.test.ts` | Closes WebSocket cleanly on unmount (preventing `StrictMode` connection leaks), enforces the 200-item feed cap, merges `vandalism_update` messages into existing edits by `event_id`, and schedules reconnect with backoff on socket close. |

---

## 4. Test Execution Commands (Once Implemented)

```bash
# Backend unit & integration tests (offline)
pytest backend/tests -v

# Frontend unit, component & security tests + strict TypeScript build (offline)
cd frontend && npm test -- --run && npm run build
```
