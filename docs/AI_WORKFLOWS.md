# WikiPulse AI Workflows (Backend)

WikiPulse runs two independent, asynchronous AI workflows behind a reusable `LLMClient` interface (`backend/app/ai/client.py`), configured for the Google Gemini Free API (`GEMINI_API_KEY` read strictly from backend environment variables / `.env`).

---

## 1. Pulse Summary (`backend/app/ai/summary.py`)

- **How it operates:** One shared background task (`PulseSummaryService`) refreshes every `SUMMARY_INTERVAL_SECONDS` (default `45s`) using an `_in_flight` guard so overlapping LLM calls never run, and broadcasts one global `summary` WebSocket message to all connected clients via `WebSocketHub`.
- **Data sent to the model:**
  - `edits_per_minute` (rolling 60s)
  - `edits_last_5m` (rolling 300s)
  - `most_edited_pages` (up to 10 pages: `wiki`, truncated `title`, `count`)
  - `wiki_distribution` (top wiki counts from recent edits)
  - `recent_edit_sample` (capped at `SUMMARY_RECENT_SAMPLE_LIMIT=10`, with `title` and `comment` truncated to `AI_MAX_COMMENT_CHARS=200` and wrapped inside `<UNTRUSTED_ACTIVITY_DATA>`)
- **Failure & empty-data handling:**
  - Skips LLM calls when the 5-minute window and recent buffer are empty (`status="empty"`).
  - On timeout, rate limit, provider error, or invalid JSON output, preserves the last valid `status="ready"` summary if one exists.

---

## 2. Two-Stage Vandalism Assessment (`backend/app/ai/vandalism.py`)

- **Stage 1 (Explainable heuristic candidate detector):**
  - Runs synchronously on accepted `edit`/`new` events without calling any LLM.
  - Emits explainable signals only for:
    - `page_blanking_or_near_blanking` (`length_old >= 500` and `length_new <= 50`)
    - `large_content_deletion` (`length_old >= 1000` and `>= 60%` removed)
    - `very_large_negative_delta` (`length_delta <= -1000`)
    - `unusual_repeated_editing` (`>= 4` non-bot edits to the same `(wiki, title)` within `60s`)
  - **Explicit non-rules:** Bot edits are skipped; `"revert"`, `"undo"`, and `"vandalism"` comments are not treated as proof of vandalism; XSS and prompt-injection strings are security concerns, not vandalism evidence.
- **Stage 2 (Async Gemini assessment worker):**
  - Candidates enter a bounded `asyncio.Queue(maxsize=VANDALISM_QUEUE_SIZE)` deduplicated by `event_id` (bounded LRU). Queue overflow drops new candidates cleanly without blocking ingestion or WebSocket broadcasts.
  - Data sent to the model: `event_id`, `wiki`, `type`, `namespace`, truncated `title`, truncated `user`, `bot`, `minor`, truncated `comment`, `length_old`, `length_new`, `length_delta`, `stage1_signals`, and `diff_available: false` wrapped inside `<UNTRUSTED_EDIT_METADATA>`.
  - Strict Pydantic validation enforces `classification` in `{"likely_suspicious", "needs_review", "insufficient_evidence"}`, `confidence` in `[0.0, 1.0]`, short `reason`, and `signals`.
  - Broadcasts `vandalism_update` over `WebSocketHub` and caches assessments in `EventManager`.
- **Why the vandalism detector is not definitive:** Wikimedia `recentchange` events provide **metadata only**—not the article diff or wikitext content—so intent cannot be proven from metadata alone. Every `VandalismAssessment` carries an explicit `metadata_limitation` notice and the model is encouraged to return `insufficient_evidence` when metadata is inconclusive.

---

## 3. Cost, Security & Availability Controls

- **Provider & feature rate limits:** Shared `GeminiLLMClient` enforces `GEMINI_MAX_RPM`, `GEMINI_MAX_CALLS_PER_HOUR`, and `GEMINI_429_COOLDOWN_SECONDS` across both workers, while each workflow enforces its own interval/per-minute/hourly limits (`SUMMARY_*`, `VANDALISM_*`).
- **Security:** `GEMINI_API_KEY` is passed via `x-goog-api-key` HTTP header (never in URLs, logs, WebSocket payloads, or React), no tools/actions are exposed to the model, and untrusted edit strings are truncated and delimited.
- **When AI is unavailable:** If `GEMINI_API_KEY` is missing or `LLM_PROVIDER=none`, `UnavailableLLMClient` is used. The backend starts and runs normally, `/health` reports `ai_status: "unavailable"`, Pulse Summary reports `status: "unavailable"`, and Vandalism Stage 2 skips LLM calls without crashing.
