# WikiPulse

A real-time Wikimedia RecentChanges monitoring dashboard with rolling edit analytics, offline JSONL replay, and cost-controlled AI insights.

Built from the assessment starter files ([`starter/stream_client.py`](starter/stream_client.py) and [`starter/LiveFeed.tsx`](starter/LiveFeed.tsx), kept untouched as reference snapshots) into a modular FastAPI + WebSocket backend and React + TypeScript dashboard.

---

## Key Features

- **Live Wikimedia SSE Ingestion & Offline Replay:** Connects to `https://stream.wikimedia.org/v2/stream/recentchange` using a single async `httpx` connection per backend process (with `Last-Event-ID` resumption and exponential backoff), or replays `sample_events.jsonl` offline through the exact same pipeline.
- **Resilient Event Normalization:** Safely handles malformed JSON, millisecond vs. second epoch timestamps, ISO-8601 `meta.dt` fallbacks, missing fields, boolean variants, and bounded LRU deduplication by `event_id`.
- **Rolling Statistics Engine:** Computes rolling 60-second **edits per minute**, 5-minute **Top 10 most-edited pages** (grouped by `(wiki, title)`), and separate 10-minute **EPM history** buckets—counting `edit` and `new` events (including bots, excluding `log`/`categorize`).
- **Concurrency-Safe WebSocket Hub:** Assigns every browser client a bounded outgoing `asyncio.Queue` drained by a single dedicated sender task, preventing concurrent socket writes and isolating slow/disconnected clients with automatic snapshot resync.
- **Consistent Wiki Filtering:** Filter by any active wiki (or view all wikis) across Live Feed, Edits/min, 10m history, and Top 10 pages via `set_filter`, while keeping the AI Pulse Summary global.
- **Two Independent AI Workflows (Google Gemini Free API):**
  - **Global Pulse Summary:** Shared 45-second periodic plain-English summary of observable activity across all wikis.
  - **Two-Stage Vandalism Assessment:** Fast heuristic candidate detection + rate-limited async LLM triage with explicit uncertainty (`insufficient_evidence`) and metadata-only limitations.

---

## Architecture & Event Flow

```text
Wikimedia SSE (live) / sample_events.jsonl (replay)
        │
        ▼
WikimediaStreamClient / JsonlReplayRunner  (backend/app/stream_client.py)
        │  raw JSON lines
        ▼
EventNormalizer                            (backend/app/normalizer.py)
        │  validated NormalizedEdit (deduplicated)
        ▼
EventManager                               (backend/app/event_manager.py)
   ├──▶ RollingStatsEngine                 (backend/app/stats.py: 60s EPM, 5m Top 10, 10m history)
   ├──▶ Bounded recent buffer (500 edits)
   ├──▶ VandalismAssessmentService         (Stage 1 heuristics -> bounded queue -> Stage 2 Gemini)
   └──▶ WebSocketHub                       (per-client bounded queue + single sender task)
           ▲
           └── PulseSummaryService         (shared 45s global summary -> summary broadcast)
        │
        ▼  WS /ws (snapshot, edit, stats, status, summary, vandalism_update)
React + TypeScript Dashboard               (frontend/src/hooks/useWikiPulse.ts -> App.tsx)
```

---

## AI Workflows

### 1. Global Pulse Summary (`backend/app/ai/summary.py`)
- Runs in one shared backend task (`SUMMARY_INTERVAL_SECONDS=45.0`), prevented from overlapping via an in-flight guard, and broadcasts a single global `summary` message to all connected browsers.
- Sends aggregated metrics (`edits_per_minute`, `edits_last_5m`, up to 10 `most_edited_pages`, `wiki_distribution` over the active 5-minute window, and up to `SUMMARY_RECENT_SAMPLE_LIMIT=10` recent edits with truncated strings inside `<UNTRUSTED_ACTIVITY_DATA>`).
- Skips LLM calls when the 5-minute window is empty (`status: "empty"`) and preserves the last valid `status: "ready"` summary if a later call times out or fails.

### 2. Two-Stage Vandalism Assessment (`backend/app/ai/vandalism.py`)
- **Stage 1 (Heuristics, zero LLM cost):** Screens accepted `edit` and `new` non-bot events for `page_blanking_or_near_blanking`, `large_content_deletion`, `very_large_negative_delta`, and `unusual_repeated_editing` (4+ non-bot edits to a page within 60s, tracked with an out-of-order-safe bounded min-heap). Words such as `revert`, `undo`, or `vandalism` in comments, bot edits, and XSS/prompt-injection text are **not** treated as automatic vandalism evidence.
- **Stage 2 (Async Gemini triage):** Candidates enter a bounded queue (`VANDALISM_QUEUE_SIZE=64`), deduplicated by `event_id` and rate-limited (`VANDALISM_MAX_PER_MINUTE=6`). Responses are strictly validated via Pydantic into `likely_suspicious`, `needs_review`, or `insufficient_evidence` with `confidence` (`0.0`–`1.0`), `reason`, `signals`, and a `metadata_limitation` notice.
- **Metadata-only limitation:** Wikimedia RecentChanges metadata does **not** include the article diff or full wikitext content. Assessments cannot prove vandalism from metadata alone, and the UI presents them with confidence percentages and a metadata-only caveat rather than labeling edits as confirmed vandalism or unassessed edits as "safe".

### Provider, Rate Limits & Unavailable Behavior
- Single provider (`GeminiLLMClient` in `backend/app/ai/client.py`) using `x-goog-api-key` HTTP headers (never in URLs, logs, or WebSocket/frontend payloads), no model tools/actions, and shared provider-level limits (`GEMINI_MAX_RPM=10`, `GEMINI_MAX_CALLS_PER_HOUR=150`, `GEMINI_429_COOLDOWN_SECONDS=60.0`) alongside per-workflow limits.
- When `GEMINI_API_KEY` is blank or `LLM_PROVIDER=none`, the backend uses `UnavailableLLMClient` and continues streaming, computing rolling stats, and serving the dashboard normally while reporting `ai_status: "unavailable"`.

---

## Technology Stack

- **Backend:** Python 3.11+ (verified on 3.14.6), FastAPI, Uvicorn, Pydantic v2, `httpx`, `python-dotenv`, `pytest`
- **Frontend:** React 18, TypeScript, Vite 6, Vitest, React Testing Library, ESLint

---

## Repository Structure

```text
.
├── .env.example                 # Root backend environment template (no secrets)
├── WikiPulse_Brief.pdf          # Original assessment brief
├── sample_events.jsonl          # 2,000-line Wikimedia recording for offline replay & tests
├── starter/                     # Untouched original starter files (reference snapshots)
│   ├── stream_client.py
│   └── LiveFeed.tsx
├── docs/                        # Requirements, architecture, implementation, test & AI docs
├── backend/
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py              # FastAPI app, lifespan, /health, /api/snapshot, /ws
│   │   ├── config.py            # Environment-driven Settings
│   │   ├── models.py            # Pydantic models
│   │   ├── normalizer.py        # Event parsing, normalization, deduplication
│   │   ├── stats.py             # Rolling 60s EPM, 5m Top-10, 10m EPM history
│   │   ├── stream_client.py     # Async Wikimedia SSE client + JSONL replay runner
│   │   ├── event_manager.py     # Shared coordinator + bounded buffers
│   │   ├── ws_hub.py            # Per-client queues + single sender tasks
│   │   └── ai/                  # LLMClient, PulseSummaryService, VandalismAssessmentService
│   └── tests/                   # 57 offline unit & integration tests
└── frontend/
    ├── .env.example             # VITE_WS_URL template
    ├── package.json
    └── src/
        ├── App.tsx
        ├── types/events.ts      # Strict TS types & runtime WS payload validation
        ├── hooks/useWikiPulse.ts
        ├── utils/format.ts
        ├── styles/dashboard.css
        ├── components/          # Header, MetricsPanel, PulseSummaryCard, TopPagesCard, LiveFeed
        └── __tests__/           # 17 Vitest + React Testing Library tests
```

---

## Prerequisites

- **Python** 3.11+
- **Node.js** 18+ and **npm**
- *(Optional)* A Google Gemini API key for live AI summaries and vandalism triage

---

## Setup & Running (Fresh Clone)

### 1. Backend Setup
```bash
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
cp .env.example .env
```

### 2. Frontend Setup
```bash
cd frontend
npm install
cp .env.example .env
cd ..
```

### 3. Run in Live Mode (Wikimedia SSE)
Start the backend in terminal 1 (`STREAM_SOURCE=live` is the default in `.env.example`):
```bash
PYTHONPATH=backend backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```
Start the frontend in terminal 2:
```bash
cd frontend && npm run dev
```
Open `http://localhost:5173`.

### 4. Run Without an AI Key
Leave `GEMINI_API_KEY=` empty in `.env` (or set `LLM_PROVIDER=none`):
```bash
LLM_PROVIDER=none PYTHONPATH=backend backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```
The dashboard operates normally, `/health` reports `"ai_status": "unavailable"`, the Pulse Summary card explains that AI is not configured, and Stage-2 LLM vandalism triage is skipped.

### 5. Run in Offline JSONL Replay Mode
Replay uses [`sample_events.jsonl`](sample_events.jsonl) at the repository root (the default `REPLAY_FILE` path resolved relative to the repo root):
```bash
STREAM_SOURCE=replay REPLAY_SPEED=10.0 REPLAY_LOOP=true LLM_PROVIDER=none \
  PYTHONPATH=backend backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```
- `REPLAY_SPEED=1.0` replays in real time; `10.0` runs at 10× speed; `0` runs unthrottled.
- `REPLAY_LOOP=true` restarts from the beginning of `sample_events.jsonl` on EOF.
- `REPLAY_FILE` can point to another `.jsonl` path (absolute or relative to the repository root).

### 6. Tests, Linting & Production Build
```bash
# Backend test suite (57 tests, offline)
PYTHONPATH=backend backend/.venv/bin/pytest backend/tests -v

# Frontend tests, ESLint, TypeScript check & production build (17 tests)
cd frontend && npm test -- --run && npm run lint && npm run build
```

---

## API & WebSocket Contracts

### REST Endpoints
- **`GET /health`** — Preserves `status` and `clients` from `starter/stream_client.py`, plus `service`, `stream_source`, `stream_state`, `events_received`, `events_processed`, `late_events_dropped`, `ai_status`, `ai_provider`, and `normalizer` counters.
- **`GET /api/snapshot?wiki=<optional>`** — Returns `stats`, `recent_edits`, `active_wikis`, `stream_source`, `stream_state`, `summary`, and `vandalism_assessments`.

### WebSocket Endpoint (`WS /ws`, optional `?wiki=<filter>`)
**Server → Client JSON Envelopes (`{"type": "...", "data": ...}`):**
- `snapshot`: Full `SnapshotPayload` sent on connect, slow-client resync, and `set_filter`.
- `edit`: Single `NormalizedEdit` (filtered to the client's `wiki_filter` if set).
- `stats`: Periodic `StatsSnapshot` (every `STATS_BROADCAST_INTERVAL_SECONDS=1.0`, scoped to `wiki_filter`).
- `status`: `{ "stream_source", "stream_state" }` updates.
- `summary`: Global `PulseSummary` (`scope: "global"`, `status: ready | unavailable | empty | error`).
- `vandalism_update`: `VandalismAssessment` (`event_id`, `wiki`, `classification`, `confidence`, `reason`, `signals`, `metadata_limitation`, `assessed_at`, `source`).

**Client → Server Message:**
- `{"type": "set_filter", "wiki": "enwiki"}` (or `null` to clear) — Updates the client's wiki filter and triggers a fresh scoped `snapshot`.

---

## Key Design Decisions & Assumptions

- **Dual-clock window semantics:** `RollingStatsEngine` uses event-time watermarks in `replay` mode (so historical timestamps in `sample_events.jsonl` produce deterministic results) and wall-clock reference + `max_lateness_seconds` in `live` mode (so metrics decay smoothly to zero during inactivity).
- **Timestamp fallback chain:** Numeric `timestamp` (converting values `>= 100_000_000_000` from ms to s) → ISO-8601 `meta.dt` → in `live` mode only, ingest wall-clock (`ingest_time`). In `replay` mode, events missing both `timestamp` and `meta.dt` are dropped rather than inheriting an earlier event's timestamp.
- **Validation before deduplication:** `EventNormalizer` validates the Pydantic model *before* inserting `event_id` into the bounded LRU cache so a malformed event never poisons deduplication for a later valid event with the same ID.
- **Client reconnect stability:** `useWikiPulse` resets exponential backoff (`1s` → `2s` → `4s` → `8s` → `15s`) only after a WebSocket stays open for 30 seconds, avoiding tight retry loops on short-lived connections.
- **Single-writer WebSocket queues:** Background workers only push to per-client bounded `asyncio.Queue`s; one sender coroutine per client owns `ws.send_json()`, eliminating concurrent write races.

---

## Known Limitations & Future Improvements

- **In-memory state only:** Rolling windows, recent edits (`500` backend / `200` frontend), and AI assessments reset when the backend restarts.
- **No article diffs:** Metadata-only vandalism triage cannot inspect actual text changes; a production version could fetch MediaWiki revision diffs asynchronously for Stage-2 candidates.
- **Single-process scaling:** Designed as a single FastAPI process with one upstream Wikimedia SSE stream; multi-worker deployment would require a shared pub/sub layer (e.g., Redis Streams) for fan-out.
- **Optional extras deferred:** Containerization (`docker-compose`), Go stream ingestion, and end-to-end Playwright/Selenium UI tests were intentionally left out to focus on core correctness and reliability within the assessment timebox.
