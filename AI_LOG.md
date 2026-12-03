# AI Usage Log (`AI_LOG.md`)

This log documents how AI assistance was used while building WikiPulse, including concrete examples of what was accepted, rejected, or corrected, as well as tasks intentionally performed without AI.

---

## Example 1 — Architecture & Dataset Planning (`sample_events.jsonl` Audit)

- **What was asked:** Inspect `WikiPulse_Brief.pdf`, the starter files (`starter/stream_client.py`, `starter/LiveFeed.tsx`), and `sample_events.jsonl` to produce requirements, architecture, and implementation plans before writing code.
- **What AI suggested:** Initial plans proposed flagging comments containing words like `"revert"`, `"vandal"`, and `"undo"` as heuristic vandalism indicators, treating XSS/prompt-injection payloads as vandalism signals, supporting OpenAI/Anthropic/Gemini simultaneously, and initially summarized `sample_events.jsonl` as having 29 duplicate events.
- **What was kept:** Splitting the backend into modular components (`normalizer.py`, `stats.py`, `stream_client.py`, `event_manager.py`, `ws_hub.py`, `ai/`), preserving starter `/health` and `/ws` contracts, and using a per-client outgoing queue with a single sender task.
- **What was changed or rejected (and why):**
  - Rejected auto-flagging `"revert"`/`"undo"`/`"vandal"` comments because Wikipedia editors routinely use those words in good-faith anti-vandalism reverts.
  - Separated XSS and prompt-injection payloads into security test cases rather than vandalism indicators.
  - Scoped AI integration to a single provider (Google Gemini Free API) behind a small `LLMClient` protocol to avoid speculative multi-provider code.
  - Re-ran a programmatic check on `sample_events.jsonl` after noticing a discrepancy: one `meta.id` appeared three times, making the exact count **30 extra duplicate lines** across **29 duplicate ID groups** (`1,969` unique valid events out of `2,000` lines).

---

## Example 2 — Normalizer Timestamp Fallback & Deduplication Order (Milestone 1.1)

- **What was asked:** Implement the initial backend foundation and `EventNormalizer` handling Wikimedia `recentchange` schemas, missing fields, malformed JSON, and duplicate event IDs.
- **What AI suggested:** The first implementation (`f99e82e`) fell back to the previous event's watermark timestamp when a replay event lacked `timestamp` and `meta.dt`, inserted `event_id` into the deduplication LRU cache before constructing the Pydantic `NormalizedEdit` model, and used `<` on `_MS_THRESHOLD` (`100_000_000_000`) while casting large numbers to float.
- **What was kept:** The modular field extractors (`_extract_wiki`, `_extract_title`, `_extract_length`, `_extract_revision`), bounded `OrderedDict` LRU deduplication, and immutable `NormalizedEdit` model.
- **What was changed or rejected (and why):**
  - **Caught AI errors during review (`bb82637`, `25f497c`):** Reusing an earlier event's timestamp in replay mode fabricates timestamps for un-timestamped records, so replay mode was corrected to drop those events and increment `missing_timestamp_dropped`, and `timestamp_source` (`event_timestamp` | `meta_dt` | `ingest_time`) was added for provenance.
  - Reordered `normalize_dict()` to validate `NormalizedEdit` *before* inserting `event_id` into `_seen_ids` so a malformed event cannot poison deduplication for a subsequent valid event.
  - Guarded integer timestamps without float casts (avoiding `OverflowError` on huge integers), rejected `NaN`/`inf`/negative/bool values, and changed `_MS_THRESHOLD` to `<=` (`>=` lower bound) with boundary tests.

---

## Example 3 — WebSocket Reconnection Backoff Stability (Milestone 1.4)

- **What was asked:** Build the React + TypeScript dashboard and a centralized `useWikiPulse` WebSocket hook with exponential reconnection backoff (`1s` → `2s` → `4s` → `8s` → `15s` cap).
- **What AI suggested:** In commit `45392c3`, `useWikiPulse.ts` reset `reconnectAttemptRef.current = 0` immediately inside `ws.onopen`.
- **What was kept:** Single-WebSocket hook lifecycle, runtime message validation (`parseServerMessage`), snapshot state replacement on connect/filter change, and `useEffect` unmount cleanup.
- **What was changed or rejected (and why):**
  - **Caught subtle bug (`f39ca51`):** If a server accepts a WebSocket handshake and closes immediately afterward, resetting `reconnectAttemptRef.current = 0` in `onopen` keeps every retry stuck at `1s` forever instead of backing off exponentially.
  - Replaced the immediate reset with a 30-second `stabilityTimer` cleared on disconnect/unmount, and added fake-timer regression tests verifying backoff escalation across repeated open/close cycles and reset after 30s of stability.

---

## Example 4 — Out-of-Order Burst Tracking & 5-Minute Summary Window (Milestone 1.5A)

- **What was asked:** Add backend Pulse Summary and two-stage Vandalism Assessment workflows without rewriting existing ingestion or rolling-statistics modules.
- **What AI suggested:** Initial commit `d36d521` implemented `PageBurstTracker` with a FIFO `deque` assuming chronological arrival and unbounded per-page entries within 60s, and `PulseSummaryService._build_payload()` built `wiki_distribution` and `recent_edit_sample` directly from the full 500-event recent buffer.
- **What was kept:** `GeminiLLMClient` shared RPM/hourly/429 limits, `<UNTRUSTED_*>` prompt delimiters, `PulseSummaryService` overlap lock + last-valid-summary preservation, and Stage-1 non-flagging of bots/reverts/XSS.
- **What was changed or rejected (and why):**
  - **Caught AI flaws during review (`34391b6`, `28a8b35`):** Out-of-order events in `sample_events.jsonl` broke FIFO `deque` eviction and left stale timestamps inflating burst counts; replaced with a per-page `heapq` min-heap tracking `max_ts` and strictly bounded to the 4 newest timestamps per page.
  - Filtered `PulseSummaryService` samples and `wiki_distribution` strictly to `stats.as_of - stats.top_pages_window_seconds < edit.timestamp <= stats.as_of` so neither stale (>5m) nor future-dated buffered events skew summaries or trigger LLM calls when the 5m window is empty.

---

## What AI Was Deliberately NOT Used For

While AI assisted with code generation, code reviews, bug detection, diff inspection, and automated repository/secret checks, the following responsibilities were intentionally kept out of AI involvement:

- **Credentials and local secrets:** Actual API keys (including `GEMINI_API_KEY`) and local `.env` credentials were kept strictly local on the developer's machine and were never shared in prompts, logs, or committed files.
- **Final acceptance, scoping, and repository decisions:** The human developer evaluated AI review findings, decided what belonged in mandatory scope vs. optional extras, and retained final control over when to commit, branch, push, or submit changes.
- **Core deterministic pipeline & model permissions:** Event normalization, deduplication, and rolling-window math were kept strictly deterministic without runtime LLM involvement, and the LLM provider is never granted tool access or action-execution permissions.
