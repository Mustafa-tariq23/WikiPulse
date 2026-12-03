# WikiPulse — Phased Implementation Plan

> Divided into small, independently testable phases prioritizing all **mandatory** requirements within a ~6-hour engineering budget. Optional extras are isolated at the end and excluded unless explicitly requested.

---

## Guiding Principles

1. **Preserve starter technology choices:** FastAPI + WebSocket backend (`starter/stream_client.py`), React + TypeScript frontend (`starter/LiveFeed.tsx`).
2. **Offline-first testability:** Every phase must be verifiable deterministically against `sample_events.jsonl` with zero network or paid LLM dependencies, while also working seamlessly against the live Wikimedia SSE stream.
3. **No speculative abstractions:** Build only what the requirements demand; keep every module readable and easy to explain during an interview demo/pairing session.
4. **Incremental, clean commits:** Each phase maps cleanly to 1–2 focused Git commits.

---

## Target Project Layout & Starter Provenance

Original starter files in `starter/` remain untouched as reference snapshots. Both `backend/app/main.py` and `frontend/src/components/LiveFeed.tsx` explicitly start from and evolve their corresponding starter files (preserving `/health`, `/ws`, `STREAM_URL`/`HEADERS`, and `LiveFeed`'s filter + feed structure while fixing every identified defect—see `docs/ARCHITECTURE.md` §2.5).

```text
000-WikiPulse/
├── starter/                   # Preserved untouched as reference snapshots
│   ├── stream_client.py
│   └── LiveFeed.tsx
├── docs/
│   ├── REQUIREMENTS.md
│   ├── ARCHITECTURE.md
│   ├── IMPLEMENTATION_PLAN.md
│   └── TEST_PLAN.md
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py            # FastAPI app, lifespan, /health, /api/snapshot, /ws (evolved from starter/stream_client.py)
│   │   ├── config.py          # Env-driven settings (incl. Gemini Free API config)
│   │   ├── models.py          # Pydantic schemas (NormalizedEdit, VandalismAssessment, StatsPayload, PulseSummary, WS messages)
│   │   ├── normalizer.py      # Safe parsing, timestamp fallback chain, bounded deduplication
│   │   ├── ingestion.py       # Async LiveSSEStream (httpx) & JsonlReplayStream
│   │   ├── stats.py           # Rolling 1m EPM & 5m Top-10 engine (event-time replay vs. wall-clock live + lateness policy)
│   │   ├── ws_hub.py          # Concurrency-safe WS hub (per-client bounded queue + single sender task + ring buffer)
│   │   └── ai/
│   │       ├── __init__.py
│   │       ├── client.py      # Reusable LLMClient interface + GeminiLLMClient (single initial provider) + NoOp fallback
│   │       ├── vandalism.py   # Stage 1 suspicious-signal pre-filter + Stage 2 async Gemini classifier (supports insufficient_evidence)
│   │       └── summary.py     # Periodic global Pulse Summary generator
│   ├── tests/
│   │   ├── test_normalizer.py
│   │   ├── test_stats.py
│   │   ├── test_ws_hub.py
│   │   ├── test_vandalism.py
│   │   ├── test_security_prompt_injection.py
│   │   ├── test_summary.py
│   │   └── test_api_ws.py
│   └── requirements.txt
├── frontend/
│   ├── index.html
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts
│   └── src/
│       ├── main.tsx
│       ├── App.tsx
│       ├── App.css
│       ├── types/events.ts
│       ├── hooks/useWikiPulse.ts
│       └── components/
│           ├── MetricsBar.tsx
│           ├── PulseSummaryCard.tsx
│           ├── TopPagesList.tsx
│           └── LiveFeed.tsx   # Directly evolved from starter/LiveFeed.tsx
├── .env.example               # Includes GEMINI_API_KEY / GEMINI_MODEL placeholders
├── .gitignore
├── README.md
└── AI_LOG.md
```

---

## Development Phases

### Phase 1: Backend Core — Event Normalization, Deduplication & Dual-Clock Rolling Statistics
**Maps to:** FR-03, FR-04, FR-05, NFR-02, NFR-06
**Goal:** Build and unit-test the deterministic core data pipeline against `sample_events.jsonl` and synthetic time-window edge cases before wiring networking or UI.

- Create `backend/requirements.txt` (`fastapi`, `uvicorn[standard]`, `httpx`, `pydantic`, `pydantic-settings`, `pytest`, `pytest-asyncio`).
- Implement `models.py` (`NormalizedEdit`, `VandalismAssessment`, `TopPage`, `StatsPayload`, `PulseSummary`, WS message envelopes).
- Implement `normalizer.py`:
  - Graceful malformed JSON handling.
  - Strict mode-aware timestamp fallback chain: numeric `timestamp` (ms → s if `> 1e11`) → ISO-8601 `meta.dt` → **live mode** `clock()` (`now`) or **replay mode** last known event-time watermark (drop if no watermark exists yet; never host wall-clock).
  - Missing field fallbacks (`title`, `user`, `wiki`, `comment`, `meta`, `bot`, `length`, `revision`).
  - Bounded LRU deduplication by `event_id`.
- Implement `stats.py`:
  - Counts **only `type in {"edit", "new"}`** (excluding `log` and `categorize`), **including bot edits by default**.
  - Min-heap sliding windows (60s EPM and 5m Top-10) with injectable `clock` supporting **both** clock modes:
    - **Replay mode:** event-time watermark (`max(event_ts)`) for deterministic replay & tests.
    - **Live mode:** wall-clock `clock()` reference, future-skew clamping, configurable `MAX_EVENT_LATENESS_SECONDS` policy, and explicit `evict(now)` so events expire during idle periods.
  - **Separate 10-minute EPM history storage:** ten 1-minute rolling buckets (`epm_history`, keyed by `ts // 60`, keeping latest 10 per active wiki and globally) maintained separately from the 60s and 5m min-heap windows.
  - Consistent global & per-wiki `get_snapshot(wiki=None)` returning EPM, 10m EPM history, Top 10 (5m), and global `active_wikis`.
- **Verification:**
  - `pytest backend/tests/test_normalizer.py backend/tests/test_stats.py`
  - Programmatically verify invariants against `sample_events.jsonl` (1 malformed line, 30 extra duplicate lines across 29 groups → 1,969 unique events, 14 ms timestamps, 3 `meta.dt` fallbacks, 13 genuine out-of-order events up to 48s lag) plus synthetic tests for late events, exact expiration boundaries, and idle-period expiration (see `docs/TEST_PLAN.md`).

---

### Phase 2: Async Stream Ingestion, Replay Mode & Concurrency-Safe WebSocket Hub
**Maps to:** FR-01, FR-02, FR-06, FR-08, NFR-01, NFR-03, NFR-07
**Goal:** Evolve `starter/stream_client.py` into a non-blocking, concurrency-safe real-time backend with consistent wiki filtering.

- Implement `config.py`, `.env.example` (including Gemini Free API & shared/feature limit placeholders: `LLM_PROVIDER=gemini`, `GEMINI_API_KEY=`, `GEMINI_MODEL=gemini-2.5-flash`, `GEMINI_MAX_RPM=10`, `GEMINI_MAX_CALLS_PER_HOUR=150`, `SUMMARY_INTERVAL_SECONDS=60`, `SUMMARY_MAX_LLM_CALLS_PER_HOUR=60`, `VANDALISM_LLM_MIN_INTERVAL_SECONDS=6`, `VANDALISM_MAX_LLM_CALLS_PER_HOUR=90`), and `.gitignore`.
- Implement `ingestion.py`:
  - `LiveSSEStream` using `httpx.AsyncClient` with descriptive `User-Agent`, SSE parsing, timeouts, `Last-Event-ID`, and exponential backoff reconnection.
  - `JsonlReplayStream` reading `sample_events.jsonl` with configurable playback speed and looping.
- Implement `ws_hub.py`:
  - Per-client `ClientConnection` with bounded `asyncio.Queue` and a **single dedicated sender task** so multiple background workers never write concurrently to the same WebSocket.
  - Slow-client backpressure policy + reliable cleanup of dead/disconnected clients in `finally`.
  - Per-client `wiki_filter` support (`set_filter`) scoping `recent_edits`, live `edit` pushes, and periodic `stats` (EPM + Top 10), while broadcasting `summary` globally.
- Implement `main.py` (directly evolved from `starter/stream_client.py`):
  - FastAPI `lifespan` managing startup/shutdown of background tasks cleanly.
  - `CORSMiddleware`, `GET /health` (preserving `status` + `clients`, adding ingestion/lateness counters & stream state), `GET /api/snapshot?wiki=...`, `WS /ws`.
- **Verification:**
  - `pytest backend/tests/test_ws_hub.py backend/tests/test_api_ws.py` covering simultaneous broadcasts from concurrent tasks, disconnected/slow client cleanup, wiki-scoped snapshots, and `/health`.
  - Manual smoke test in both `STREAM_SOURCE=replay` and `STREAM_SOURCE=live`.

---

### Phase 3: AI Features — Gemini Free API Client, Metadata-Aware Vandalism Detection & Global Pulse Summary
**Maps to:** FR-09, FR-10, NFR-04, NFR-05
**Goal:** Add rate-limited, prompt-injection-resistant AI features using Gemini Free API behind a reusable interface, with graceful zero-key fallbacks.

- Implement `ai/client.py`:
  - Small reusable `LLMClient` protocol + **single** provider implementation (`GeminiLLMClient` via `httpx.AsyncClient` against Gemini `generateContent` JSON mode), strict timeout, Pydantic output validation, **shared provider-level rate limiter (`GEMINI_MAX_RPM`), hourly call budget (`GEMINI_MAX_CALLS_PER_HOUR`), and shared HTTP 429 cooldown** used by both AI workers, plus `NoOpLLMClient` fallback.
- Implement `ai/vandalism.py`:
  - Stage 1 suspicious-signal pre-filter (page blanking, large deletions, unusual edit bursts — treated as suspicious signals, **not** proof). Explicitly does **not** auto-flag `"revert"`/`"vandal"`/`"undo"` comments and does **not** treat XSS/prompt-injection payloads as vandalism indicators. Heuristic-only mode may only emit `verdict="suspicious"` (never `"likely_vandalism"`).
  - Stage 2 bounded async queue + feature-level rate/budget guards + Gemini classifier with prompt-injection-hardened prompt, structured verdict schema supporting `likely_vandalism`, `suspicious`, `benign`, and `insufficient_evidence` (`flagged` denotes UI highlighting for `likely_vandalism`/`suspicious`), and explicit acknowledgement of metadata-only (no article diff) limits.
  - Updates cached edit in ring buffer and enqueues `vandalism_update` through `ws_hub`.
- Implement `ai/summary.py`:
  - Periodic global background worker (every ~60s when new edits arrived, with feature-level hourly cap) summarizing **aggregated metadata only** (global trending pages, edit counts, wiki distribution, EPM, flagged/suspicious counts—no raw edit comments) via shared `LLMClient`, with deterministic fallback.
- **Verification:**
  - `pytest backend/tests/test_vandalism.py backend/tests/test_security_prompt_injection.py backend/tests/test_summary.py`
  - Tests explicitly separate vandalism classification (suspicious signals, revert non-vandalism false-positive avoidance, `insufficient_evidence` output) from security handling (prompt-injection resistance, secret non-leakage, malformed LLM JSON rejection).
  - Optional manual verification once `GEMINI_API_KEY` is placed in `.env`.

---

### Phase 4: React + TypeScript Dashboard
**Maps to:** FR-07, FR-08, NFR-02, NFR-03, NFR-05
**Goal:** Scaffold a clean Vite + React + TypeScript app directly evolving `starter/LiveFeed.tsx` into the complete WikiPulse dashboard.

- Initialize `frontend/` with Vite (`react-ts`), strict TypeScript, and Vitest + React Testing Library.
- Create `src/types/events.ts` and `src/hooks/useWikiPulse.ts`:
  - Configurable WS URL (`VITE_WS_URL` / Vite dev proxy), `useEffect` cleanup (StrictMode-safe), exponential backoff reconnect, connection status.
  - Sends `{"type": "set_filter", "wiki": ...}` when wiki filter changes so Live Feed, EPM, and Top 10 stay synchronized; caps feed at 200 items; merges `vandalism_update` in place by `event_id`.
- Build dashboard components:
  - `MetricsBar.tsx`: Wiki-scoped Edits/min headline metric, lightweight inline SVG/bar sparkline, 5m total, connection status.
  - `PulseSummaryCard.tsx`: Plain-English **global** trending summary (explicitly badged as Global), last-updated time, AI/fallback indicator.
  - `TopPagesList.tsx`: Wiki-scoped Top 10 most-edited pages (last 5m) with wiki tag, validated `http:`/`https:` link, count, and relative bar.
  - `LiveFeed.tsx` (directly evolved from `starter/LiveFeed.tsx`): Stable `key={edit.event_id}`, wiki filter input + active-wiki quick selector, visible `bot` indicator badge, optional "Flagged only" toggle, distinct uncertainty-communicating labels for `likely_vandalism` (`"Likely Vandalism (AI · Metadata only)"`) vs. `suspicious` (`"Suspicious Signal — Unverified"`) with short reason, XSS-safe plain JSX rendering.
- **Verification:**
  - `npm run build` (strict `tsc` + Vite bundle) and `npm test` (Vitest + RTL covering filtering consistency, WS cleanup, `vandalism_update`, and separate XSS rendering security tests).
  - Manual browser verification running backend (`replay` and `live`) + frontend side-by-side.

---

### Phase 5: Integration Polish, Documentation & Final Verification
**Maps to:** FR-11, FR-12, FR-13, NFR-06
**Goal:** Verify full end-to-end flows and write thorough submission documentation.

- Run full backend (`pytest`) + frontend (`npm test && npm run build`) suites and live + replay end-to-end smoke checks.
- Write `README.md`:
  - Quickstart (replay mode & live mode), `.env` setup for Gemini Free API, how to run tests, starter-file provenance, design decisions/assumptions (dual clock semantics, metadata-only vandalism limitations, WebSocket sender-queue concurrency, global Pulse Summary rationale), and "What I would do with more time" (e.g., fetching MediaWiki revision diffs for higher-accuracy vandalism detection).
- Write `AI_LOG.md`:
  - 3–5 concrete examples from this build (prompt asked, what was kept, what was changed/rejected and why, at least one AI mistake caught, and parts intentionally done without AI).
- Final `git status` / `git diff` review ensuring `.env` / secrets are ignored and `starter/` remains intact.

---

## Optional Extras (Deferred Until Mandatory Scope Complete)

Deferred strictly until Phases 1–5 (full application, automated tests, `README.md`, `AI_LOG.md`) are complete and verified:
- **Docker Compose (`OPT-02`):** Lightweight `Dockerfile` for backend and frontend + `docker-compose.yml` for one-command demo startup.
- **E2E UI Test (`OPT-03`):** Single Playwright (or C# Selenium) test running against replay mode verifying EPM, Top 10, wiki filter, and vandalism highlight render end-to-end.
