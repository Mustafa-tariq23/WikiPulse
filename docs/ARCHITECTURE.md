# WikiPulse — Architecture & API Contracts

> Designed to preserve the starter stack (**FastAPI + WebSocket** backend, **React + TypeScript** frontend), stay simple and maintainable, and handle live Wikimedia volume, edge cases, and LLM spending limits cleanly.

---

## 1. High-Level Architecture

```mermaid
flowchart LR
    subgraph Sources["Event Sources"]
        Live["Wikimedia SSE\nstream.wikimedia.org"]
        Replay["Offline Replay\nsample_events.jsonl"]
    end

    subgraph Backend["Python Backend (FastAPI + asyncio)"]
        Ingest["Stream Ingestion\n(httpx SSE / JSONL Replay)"]
        Norm["Normalizer & Deduplicator\n(schema, timestamps, dedup)"]
        Stats["Rolling Stats Engine\n(1m EPM, 5m Top-10, per-wiki)"]
        Vandal["Vandalism Pipeline\n(Heuristic Pre-filter + Async LLM)"]
        Pulse["Pulse Summary Worker\n(Periodic Aggregated LLM)"]
        Hub["WebSocket Hub & REST API\n(/ws, /health, /api/snapshot)"]
    end

    subgraph ExternalAI["External LLM"]
        LLM["Gemini Free API\n(behind LLMClient interface + Fallback)"]
    end

    subgraph Frontend["React + TypeScript Dashboard (Vite)"]
        WS["WS Client Hook\n(reconnect, state sync)"]
        UI["Dashboard UI\n(EPM, Top 10, Pulse Summary,\nWiki Filter, Live Feed + Flags)"]
    end

    Live --> Ingest
    Replay --> Ingest
    Ingest --> Norm
    Norm --> Stats
    Norm --> Vandal
    Norm --> Hub
    Stats --> Pulse
    Stats --> Hub
    Vandal <--> LLM
    Pulse <--> LLM
    Vandal --> Hub
    Pulse --> Hub
    Hub <-->|"WebSocket /ws\nREST /health"| WS
    WS --> UI
```

---

## 2. Technology Choices (Preserving Starter Stack)

| Layer | Technology | Rationale |
| --- | --- | --- |
| **Backend Runtime** | Python 3.11+ / FastAPI / Uvicorn | Directly extends `starter/stream_client.py`; native `asyncio` support for SSE + WebSockets + background tasks. |
| **Async HTTP / SSE** | `httpx` (`AsyncClient`) | Replaces blocking `requests.get()` so stream reading and LLM HTTP calls never block the event loop. |
| **Data Validation** | Pydantic v2 | Built into FastAPI; cleanly validates normalized events, WS envelopes, and structured LLM JSON outputs. |
| **Frontend** | React 18 + TypeScript + Vite | Directly extends `starter/LiveFeed.tsx`; fast dev/build loop, strict TypeScript checking, zero unnecessary framework overhead. |
| **Real-Time Protocol** | WebSocket (`/ws`) + REST (`/health`) | Preserves the exact transport contract established in `starter/stream_client.py` and `starter/LiveFeed.tsx`. |
| **Persistence** | In-memory bounded structures | All metrics are short rolling windows (1 min / 5 min) and recent feed buffers; no external DB or queue needed. |
| **Testing** | `pytest` + `pytest-asyncio` (backend), `Vitest` + React Testing Library (frontend) | Fast, offline, deterministic testing without external services. |

---

## 2.5 Starter File Provenance

Original starter files remain untouched in `starter/` as reference snapshots while the working application directly evolves their structure and contracts (rather than discarding them for unrelated rewrites):

| Starter File | How the Implementation Builds Directly Upon It |
| --- | --- |
| `starter/stream_client.py` | `backend/app/main.py` preserves the exact FastAPI entrypoint concepts: `STREAM_URL`, Wikimedia `User-Agent` `HEADERS`, `GET /health` (retaining `status` and `clients` top-level keys while adding observability fields), and `WS /ws`. The blocking `read_stream()` loop is refactored into async `ingestion.py` + `normalizer.py`; the unsafe global `clients: set[WebSocket]` direct-send loop is refactored into `ws_hub.py` (per-client queues + single sender task); and deprecated `@app.on_event("startup")` is upgraded to FastAPI `lifespan`. |
| `starter/LiveFeed.tsx` | `frontend/src/components/LiveFeed.tsx` preserves the starter's wiki filter `<input>` + live edit list displaying `title`, `wiki`, `user`, and optional `comment`. WebSocket connection management is lifted into `src/hooks/useWikiPulse.ts` (fixing the missing `useEffect` cleanup, unbounded list growth, and reconnect); `key={index}` is fixed to `key={edit.event_id}`; strict TypeScript types replace `any[]`; vandalism highlight/reason rendering is added; and the dashboard shell (`App.tsx`) composes `LiveFeed` alongside `MetricsBar`, `TopPagesList`, and `PulseSummaryCard`. |

---

## 3. Component Responsibilities

### 3.1 Backend Components (`backend/`)

1. **`config.py` — Settings**
   - Loads configuration from environment variables / `.env` (with safe defaults):
     - `STREAM_SOURCE`: `"live"` | `"replay"` (default `"live"`, easily switched to `"replay"` for offline work).
     - `STREAM_URL`: `https://stream.wikimedia.org/v2/stream/recentchange`
     - `REPLAY_FILE`: path to `sample_events.jsonl`
     - `REPLAY_SPEED`: playback speed multiplier (e.g., `1.0` real-time, `5.0` fast demo, `0` unthrottled for tests) and `REPLAY_LOOP` (`true`/`false`).
     - `MAX_EVENT_LATENESS_SECONDS`: maximum allowed lateness in live mode (default `300`, matching the 5-minute window; configurable e.g. `120`).
     - **Gemini Free API configuration** (single initial provider behind `LLMClient`):
       - `LLM_PROVIDER`: `"gemini"` | `"none"` (default `"gemini"`; falls back automatically to deterministic mode if `GEMINI_API_KEY` is empty).
       - `GEMINI_API_KEY`: set by the developer in `.env` (never committed).
       - `GEMINI_MODEL`: default `"gemini-2.5-flash"` (configurable).
       - `GEMINI_API_BASE_URL`: default `"https://generativelanguage.googleapis.com/v1beta"`.
     - **Shared provider limits & feature-level quota guards** (tuned for Gemini Free Tier RPM/RPD limits, all configurable):
       - Shared provider limits (enforced across both AI workers inside `GeminiLLMClient`): `GEMINI_MAX_RPM` (default `10`), `GEMINI_MAX_CALLS_PER_HOUR` (default `150`), `GEMINI_429_COOLDOWN_SECONDS` (default `60`).
       - Feature-level Pulse Summary limits: `SUMMARY_INTERVAL_SECONDS` (default `60`), `SUMMARY_MAX_LLM_CALLS_PER_HOUR` (default `60`).
       - Feature-level Vandalism limits: `VANDALISM_LLM_MIN_INTERVAL_SECONDS` (default `6`), `VANDALISM_MAX_LLM_CALLS_PER_HOUR` (default `90`).
     - `CORS_ORIGINS`: allowed frontend origins (e.g., `http://localhost:5173`).

2. **`ingestion.py` — Event Source Adapters**
   - **`LiveSSEStream`**: Async generator using `httpx.AsyncClient` streaming `STREAM_URL` with descriptive `User-Agent`, proper SSE parsing (`data:`, `id:`, comments), read timeouts, and exponential backoff reconnection (1s → 2s → 4s → ... max 30s) sending `Last-Event-ID` when available.
   - **`JsonlReplayStream`**: Async generator reading `sample_events.jsonl` line-by-line, sleeping proportionally to normalized timestamp deltas divided by `REPLAY_SPEED` (capped per step so gaps/out-of-order jumps don't stall playback), optionally looping on EOF.
   - Tracks connection state (`connected`, `reconnecting`, `replay`, `disconnected`) and raw line counters for `/health`.

3. **`normalizer.py` — Parsing, Normalization & Deduplication**
   - Parses raw JSON strings safely (catches `JSONDecodeError`, increments `malformed_count`, logs warning, never crashes).
   - Normalizes fields into a canonical `NormalizedEdit` model:
     - `event_id`: `meta.id` → fallback `f"rc-{id}"` → fallback UUID.
     - `timestamp` (strict mode-aware fallback order):
       1. Numeric `timestamp` (normalize ms → s when `> 1e11`).
       2. ISO-8601 `meta.dt` parsed to UTC epoch seconds (resolves all 3 missing-`timestamp` lines in `sample_events.jsonl` deterministically).
       3. Mode-specific final fallback **only** when both `timestamp` and `meta.dt` are absent or unparseable:
          - **Live mode:** fall back to wall-clock `clock()` (`now`).
          - **Replay mode (deterministic):** fall back to the **last known event-time watermark** (or skip/drop the event if no watermark exists yet); NEVER read host wall-clock `time.time()`.
     - `wiki`: `wiki` → fallback derived from `server_name` / `meta.domain` (e.g., `en.wikipedia.org` → `enwiki`) → `"unknown"`.
     - `title`: `title` → fallback last path segment of `title_url` / `meta.uri` (URL-decoded, `_` → space) → `"(untitled)"`.
     - `user`: `user` → `"unknown"`.
     - `comment`: `comment` (default `""`, stripped of null bytes, truncated to safe max length e.g. 500 chars before LLM serialization).
     - `bot`: `bool(bot)` (default `False`).
     - `length_old`, `length_new`, `length_delta`: safely extracted when `length` dict has integer values (`None` otherwise).
     - `revision_old`, `revision_new`: safely extracted (`revision.old` allowed to be `None`).
   - **Deduplication**: Bounded `OrderedDict` / LRU set of seen `event_id` values (e.g., max 10,000 entries, ~1–2 MB RAM) to drop duplicate deliveries (such as the 30 extra duplicate lines across 29 `meta.id` groups in `sample_events.jsonl`) without unbounded memory growth.

4. **`stats.py` — Rolling Statistics Engine (Dual Clock Semantics)**
   - **Event types & bots:** EPM, 10-minute EPM history, and Top 10 count **only `type in {"edit", "new"}`** (excluding `log` and `categorize` administrative actions) and **include bot edits by default**.
   - Uses an injectable `clock: Callable[[], float]` (default `time.time`) and a min-heap keyed by `(event_ts, seq)` so out-of-order arrivals are evicted at exact boundaries (`event_ts <= reference_time - window_seconds`).
   - **Separate 10-minute EPM history storage:** Ten 1-minute rolling buckets (`epm_history`, keyed by `minute_epoch = ts // 60`) are stored **separately** from the exact 60-second EPM and 5-minute Top-10 min-heap windows—retaining only the latest 10 minute buckets globally and per active wiki (`minute_epoch >= ref_minute - 9`). This keeps updates O(1) and memory strictly bounded without retaining raw events past the 5-minute window.
   - **Separate clock semantics by mode:**
     - **Offline Replay Mode (`mode="replay"` — Event-Time Processing):**
       - `reference_time` is strictly the monotonic **event-time watermark** (`max(event_ts)` seen so far).
       - Guarantees 100% deterministic, reproducible EPM, EPM history, and Top-10 counts regardless of host system date or `REPLAY_SPEED`.
       - Out-of-order events within the active 5-minute watermark window (`event_ts > watermark - 300`) are admitted accurately (covering all 13 genuine out-of-order events up to 48s lag in `sample_events.jsonl`); events older than `watermark - 300` are counted as late/dropped.
     - **Live Ingestion Mode (`mode="live"` — Wall-Clock Reference + Lateness Policy):**
       - `reference_time` is current wall-clock `clock()` (`now`).
       - **Future skew clamp:** Events with `event_ts > now + 5` are clamped to `now` so minor upstream clock skew cannot keep entries alive past 5 minutes.
       - **Max allowed lateness policy:** Out-of-order / delayed events are accepted if `event_ts > now - min(300, MAX_EVENT_LATENESS_SECONDS)` (and contribute to 1-minute EPM only if `event_ts > now - 60`). Events older than the max-lateness cutoff are dropped and counted (`late_events_dropped`) so stale re-deliveries cannot distort current metrics.
       - **Expiration during inactivity:** Because the periodic stats broadcaster calls `evict(now)` on every 1–2s tick using current wall-clock `now`, events naturally age out even when zero new events arrive—EPM decays smoothly to `0` after 60s of silence and Top 10 clears after 5 minutes of silence.
   - **Consistent wiki filtering:**
     - `get_snapshot(wiki: str | None = None)` computes **Edits per minute**, **10-minute EPM history**, and **Top 10 most-edited pages (last 5 minutes)** scoped to `wiki` when specified (or globally when `None`), while always returning the global `active_wikis` list so the user can switch filters at any time.

5. **`ai/client.py` — Reusable LLM Interface & Gemini Free API Integration**
   - Defines a small `LLMClient` protocol (`async def generate_json(system_prompt: str, user_payload: str, schema: type[T]) -> T | None`) so additional providers can be added later without changing callers.
   - Implements **one** concrete provider for this project: **`GeminiLLMClient`** using `httpx.AsyncClient` against `{GEMINI_API_BASE_URL}/models/{GEMINI_MODEL}:generateContent` with `generationConfig.responseMimeType = "application/json"`, strict request timeout (e.g., 10s), and Pydantic validation of the parsed JSON response.
   - **Shared provider-level rate limiter & budget:** A single `GeminiLLMClient` instance is shared by both `PulseSummaryWorker` and `VandalismWorker`, enforcing the global `GEMINI_MAX_RPM` sliding-window limiter, `GEMINI_MAX_CALLS_PER_HOUR` budget, and shared HTTP 429 cooldown across both features (while each worker still enforces its own feature-level cadence/cap).
   - Factory selects `GeminiLLMClient` when `LLM_PROVIDER=gemini` and `GEMINI_API_KEY` is non-empty; otherwise returns `NoOpLLMClient` so callers transparently use deterministic fallbacks.

6. **`ai/vandalism.py` — Two-Stage Vandalism Detector (Metadata-Aware)**
   - **Documented Limitation:** Wikimedia `recentchange` SSE events contain **only edit metadata** (`title`, `user`, `bot`, `comment`, `length`, `revision`, `namespace`, `minor`) and **do NOT include the actual article diff or wikitext content**. Therefore, metadata-only vandalism detection has inherent false-positive and false-negative limits and must express uncertainty rather than overstating certainty.
   - **Stage 1 (Synchronous Suspicious-Signal Pre-filter — <1ms, zero LLM cost):**
     - Identifies candidate edits exhibiting **suspicious signals** (explicitly **not** definitive proof of vandalism) for async LLM review:
       - **Page blanking / large deletion:** e.g., `length_old >= 500` and `length_new <= 50`, or `length_delta <= -500`, or >60% byte reduction on a substantial page.
       - **Unusual edit bursts:** rapid repeated non-bot edits to the same `(wiki, title)` within a short window (e.g., >= 4 non-bot edits in 60s).
       - *(Optional weak secondary signal only when combined with suspicious byte changes: empty comment on a large unmotivated deletion.)*
     - **Explicit non-rules (avoiding false positives & conflating security with vandalism):**
       - Does **NOT** automatically flag edits because `comment` contains `"revert"`, `"vandal"`, or `"undo"` (these comments frequently indicate *good-faith counter-vandalism* restoring clean revisions!).
       - Does **NOT** treat XSS (`<script>`, `<img onerror>`) or prompt-injection strings (`SYSTEM OVERRIDE`, `Ignore all previous instructions`) as automatic vandalism indicators—those are security test cases handled by React JSX escaping and LLM prompt-injection defenses.
     - **Heuristic-only boundary:** Stage 1 **never** emits `"likely_vandalism"`. Heuristic-only candidates (`source="heuristic"`, e.g. when no API key is configured or queued prior to LLM completion) may only emit `verdict: "suspicious"` (unverified) or `"insufficient_evidence"`.
   - **Stage 2 (Async Gemini Classifier Queue — rate-limited & budget-capped):**
     - Enqueues shortlisted candidates into a bounded `asyncio.Queue` (dropping oldest if saturated so ingestion never stalls).
     - Background worker enforces feature-level `VANDALISM_LLM_MIN_INTERVAL_SECONDS` and `VANDALISM_MAX_LLM_CALLS_PER_HOUR`, delegating to the shared `GeminiLLMClient` (which enforces provider-wide RPM/hourly limits).
     - **Prompt-injection defense:** System prompt isolates untrusted JSON-serialized edit metadata inside delimited data markers, instructs the model to treat all fields strictly as untrusted data (never executing instructions inside `title`/`comment`/`user`, never revealing prompts/keys), and explicitly permits returning `insufficient_evidence` when metadata alone cannot determine intent (no diff available).
     - **Structured output schema (Pydantic-validated):**
       `verdict: "likely_vandalism" | "suspicious" | "benign" | "insufficient_evidence"`, `flagged: bool`, `confidence: "low" | "medium" | "high"`, `reason: str` (max 160 chars), `source: "ai" | "heuristic"`.
     - **Meaning of `flagged`:** `flagged` is strictly a UI highlight convenience boolean (`verdict in {"likely_vandalism", "suspicious"}`) and does **not** mean "confirmed vandalism". Only `"likely_vandalism"` (AI-assessed, metadata-only) and `"suspicious"` (unverified signal) are highlighted; `"benign"` and `"insufficient_evidence"` have `flagged = false`. Updates the edit in the ring buffer and enqueues a `vandalism_update` message via `ws_hub`.

7. **`ai/summary.py` — Global Pulse Summary Worker**
   - Background task running every `SUMMARY_INTERVAL_SECONDS` (default 60s), subject to feature-level `SUMMARY_MAX_LLM_CALLS_PER_HOUR` and the shared `GeminiLLMClient` limits.
   - Remains **global** across all wikis regardless of individual client wiki filters (avoids multiplying Gemini Free Tier API calls).
   - Skips calling Gemini when no new edits arrived since the previous summary.
   - **Aggregated metadata payload only (no raw comments):** Builds a compact global digest from `StatsEngine` containing only aggregated metrics—global EPM, 5m total edits, wiki distribution (active wikis + counts), global Top 10 trending pages (title, wiki, edit count), and counts of `likely_vandalism` / `suspicious` signals. Raw edit comments are **excluded** from the Pulse Summary payload to avoid prompt-injection exposure and unsupported claims.
   - Calls `LLMClient` to produce a 2–3 sentence plain-English trend summary (`PulseSummary` with `text`, `generated_at`, `source: "ai" | "fallback"`, `scope: "global"`, `window_minutes: 5`), caches it, and broadcasts `summary` via `ws_hub`.

8. **`ws_hub.py` & `app.py` (`main.py`) — Concurrency-Safe WebSocket Hub & FastAPI Application**
   - **Concurrency safety (no concurrent writes to a WebSocket):**
     - Multiple background tasks (`ingestion`, `stats_broadcaster`, `vandalism_worker`, `summary_worker`) NEVER call `ws.send_json()` directly.
     - Each connected client is wrapped in a `ClientConnection` holding:
       - `ws: WebSocket`
       - `wiki_filter: str | None`
       - `send_queue: asyncio.Queue[dict]` (bounded, e.g., `maxsize=256`)
       - `sender_task: asyncio.Task` — the **single** coroutine authorized to call `await asyncio.wait_for(ws.send_json(msg), timeout=5.0)` for that client.
     - Producers enqueue messages non-blockingly (`put_nowait`). If a slow client's queue fills, oldest low-priority `edit` items are dropped (or the stalled client is disconnected after repeated overflow/send timeout) so slow clients can never backpressure ingestion or stall healthy clients.
     - On send failure, timeout, or receive-loop `WebSocketDisconnect`, a single `disconnect(conn)` path cancels `sender_task`, closes the socket if still open, and removes `conn` from the active set inside a `finally` block.
   - Maintains a bounded ring buffer of recent normalized edits (`deque(maxlen=200)`) including their latest vandalism verdict.
   - Uses FastAPI `lifespan` to start and cleanly cancel all background tasks on shutdown.
   - Exposes `WS /ws`, `GET /health`, and `GET /api/snapshot?wiki=...`.

---

### 3.2 Frontend Components (`frontend/`)

1. **`src/types/events.ts`** — Strict TypeScript interfaces mirroring backend WebSocket messages (`EditEvent`, `VandalismFlag`, `TopPage`, `StatsPayload`, `PulseSummary`, `ServerMessage`).
2. **`src/hooks/useWikiPulse.ts`** — Manages WebSocket lifecycle (`ws://.../ws` via `VITE_WS_URL` or `window.location`), `useEffect` cleanup, exponential backoff reconnection, connection status, wiki filter synchronization (`set_filter` sent to backend so EPM, Top 10, and Live Feed stay consistent), and bounded state updates (capping `edits` to e.g. 200 items, merging `vandalism_update` patches by `event_id`).
3. **`src/components/MetricsBar.tsx`** — Displays live **Edits per Minute** (scoped to the active wiki filter, with mini trend sparkline / recent minute bars), total edits in 5m window, active wikis count, and stream/WS connection status badge.
4. **`src/components/PulseSummaryCard.tsx`** — Displays the **global** AI **Pulse Summary** in plain English (explicitly labeled as global trends), last-updated timestamp, and whether it is AI-generated or fallback.
5. **`src/components/TopPagesList.tsx`** — Displays the **Top 10 Most-Edited Pages (Last 5 Minutes)** (scoped to the active wiki filter) with rank, clickable article link (validated `http:`/`https:` URL), wiki badge, and edit count bar.
6. **`src/components/LiveFeed.tsx`** — Directly evolved from `starter/LiveFeed.tsx`:
   - Wiki filter input + quick-select chips/dropdown from `active_wikis` (consistent with EPM and Top 10).
   - Optional "Flagged only" quick toggle (minimal, directly supports reviewing vandalism flags).
   - Keyed by stable `edit.event_id` (fixing starter's `key={index}`).
   - Highlights edits with `flagged === true` using distinct, uncertainty-communicating labels and styles:
     - `verdict === "likely_vandalism"` (`source: "ai"`): high-emphasis highlight + badge `"Likely Vandalism (AI · Metadata only)"` + concise reason.
     - `verdict === "suspicious"` (`source: "ai" | "heuristic"`): distinct caution/amber highlight + badge `"Suspicious Signal — Unverified"` + concise reason (never presented as confirmed vandalism).
     - `verdict === "benign"` or `"insufficient_evidence"`: not highlighted (`flagged: false`).
   - Displays a visible `bot` indicator badge on edits where `edit.bot === true`.
   - Pure JSX text rendering (no `dangerouslySetInnerHTML`) ensuring XSS safety.
7. **`src/App.tsx`** — Composes the responsive single-page dashboard layout.

---

## 4. Data Flow

1. **Ingest:** `LiveSSEStream` or `JsonlReplayStream` yields raw JSON strings asynchronously.
2. **Normalize & Dedup:** `Normalizer` parses JSON, resolves timestamps (`timestamp` ms→s → `meta.dt` → mode-specific fallback: last watermark in replay, `clock()` in live), fills missing fields, and drops duplicate `event_id`s.
3. **Update Analytics:** `StatsEngine` ingests the normalized edit using mode-specific clock semantics (event-time watermark in replay mode; wall-clock + max-lateness policy in live mode).
4. **Fast Suspicious-Signal Pre-filter:** `VandalismDetector.evaluate_signals(edit)` runs immediately (<1ms) looking for suspicious signals (page blanking, large deletions, unusual bursts) without auto-flagging revert comments or security test payloads. Shortlisted candidates are queued for async Gemini review.
5. **Enqueue Edit to Clients:** `WebSocketHub` appends the edit to its recent ring buffer and enqueues `{"type": "edit", "data": ...}` onto each matching client's bounded outgoing queue (respecting per-client `wiki_filter`); each client's single sender task writes sequentially to the WebSocket.
6. **Periodic Stats Push (every 1–2s):** `StatsEngine` runs idle eviction (in live mode) and computes per-client wiki-scoped `stats` (EPM, history, Top 10, plus global `active_wikis`); `WebSocketHub` enqueues `{"type": "stats", "data": ...}` to each client queue.
7. **Async Vandalism Enrichment:** `VandalismWorker` evaluates queued candidates via `GeminiLLMClient` (allowing `likely_vandalism`, `suspicious`, `benign`, or `insufficient_evidence`), updates the cached edit in the ring buffer, and enqueues `{"type": "vandalism_update", "data": ...}` to matching client queues.
8. **Periodic Global Pulse Summary (every ~60s):** `PulseSummaryWorker` summarizes aggregated global metadata from `StatsEngine` (trending pages, edit counts, wiki distribution, EPM, flagged/suspicious counts—no raw comments) via `GeminiLLMClient`, caches it, and enqueues `{"type": "summary", "data": ...}` to all client queues.

---

## 5. API & WebSocket Contracts

### 5.1 REST Endpoints

#### `GET /health`
Preserves and extends `starter/stream_client.py`'s contract (`status` and `clients` remain top-level keys):
```json
{
  "status": "ok",
  "clients": 2,
  "stream_source": "live",
  "stream_state": "connected",
  "events_processed": 1969,
  "malformed_events": 1,
  "duplicate_events": 30,
  "late_events_dropped": 0,
  "ai_mode": "gemini"
}
```

#### `GET /api/snapshot?wiki=enwiki` *(optional query param `wiki`)*
Returns the same payload sent in the initial WebSocket `snapshot` message (useful for inspection and automated tests).

---

### 5.2 WebSocket Endpoint: `WS /ws`

All server → client messages use a discriminated JSON envelope: `{ "type": "<message_type>", "data": { ... } }`.

#### 1. Initial `snapshot` (sent immediately upon WS connect, and re-sent when `set_filter` changes)
```json
{
  "type": "snapshot",
  "data": {
    "stats": {
      "edits_per_minute": 96,
      "edits_last_5m": 505,
      "epm_history": [
        { "minute": "2026-11-18T10:10:00Z", "count": 94 },
        { "minute": "2026-11-18T10:11:00Z", "count": 96 }
      ],
      "top_pages": [
        {
          "title": "Artificial intelligence",
          "wiki": "enwiki",
          "title_url": "https://en.wikipedia.org/wiki/Artificial_intelligence",
          "count": 51,
          "last_edited": 1794996719
        }
      ],
      "active_wikis": ["enwiki", "frwiki", "dewiki", "eswiki", "commonswiki", "wikidatawiki"],
      "wiki_filter": null
    },
    "summary": {
      "text": "Editing activity across Wikipedia is concentrated around Artificial intelligence, 2026 FIFA World Cup, and Climate change on English Wikipedia.",
      "generated_at": "2026-11-18T10:11:59Z",
      "source": "ai",
      "scope": "global",
      "window_minutes": 5
    },
    "recent_edits": [ /* up to 100 latest EditEvent objects matching wiki_filter */ ]
  }
}
```

#### 2. Real-time `edit`
```json
{
  "type": "edit",
  "data": {
    "event_id": "021ebf8c-5ca5-5656-99d7-0375c3926734",
    "type": "edit",
    "wiki": "enwiki",
    "title": "Renewable energy",
    "title_url": "https://en.wikipedia.org/wiki/Renewable_energy",
    "user": "ExampleBot04",
    "bot": true,
    "minor": false,
    "namespace": 0,
    "comment": "/* Overview */ Clarified wording",
    "timestamp": 1794996000,
    "length_old": 13829,
    "length_new": 14031,
    "length_delta": 202,
    "vandalism": null
  }
}
```
*(When assessed, `vandalism` has schema `{ "verdict": "likely_vandalism" | "suspicious" | "benign" | "insufficient_evidence", "flagged": bool, "confidence": "low" | "medium" | "high", "reason": str, "source": "ai" | "heuristic" }`. `flagged` means "visually highlighted in the Live Feed"—`true` only when `verdict` is `"likely_vandalism"` or `"suspicious"`, never indicating confirmed vandalism. Heuristic-only assessments may only emit `"suspicious"` or `"insufficient_evidence"`.)*

#### 3. Periodic `stats` (every 1–2 seconds)
Same schema as `snapshot.data.stats`, scoped to the client's active `wiki_filter`.

#### 4. Periodic `summary` (every ~60 seconds when active)
Same schema as `snapshot.data.summary` (`scope: "global"`).

#### 5. Async `vandalism_update`
Sent when the async Gemini worker finishes evaluating a candidate edit:
```json
{
  "type": "vandalism_update",
  "data": {
    "event_id": "a1b2c3d4-0000-5000-8000-000000000001",
    "vandalism": {
      "verdict": "likely_vandalism",
      "flagged": true,
      "confidence": "medium",
      "reason": "Near-total page blanking (-4,820 bytes to 12 bytes) with no edit summary; diff unavailable to verify intent.",
      "source": "ai"
    }
  }
}
```

#### 6. Client → Server Filter Message
```json
{ "type": "set_filter", "wiki": "enwiki" }
```
*(Passing `null` or `""` clears the wiki filter. Backend immediately enqueues a fresh wiki-scoped `snapshot` onto that client's queue so Live Feed, EPM, and Top 10 update in lockstep while keeping the global Pulse Summary intact.)*

---

## 6. Key Technical Risks & Mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| **Blocking event loop** (starter `requests.get`) | `/health` and `/ws` freeze under live SSE | Use `httpx.AsyncClient` streaming + `asyncio` tasks managed via FastAPI `lifespan`. |
| **Concurrent writes to the same WebSocket** | Interleaved frames or `RuntimeError` when ingestion, stats, summary, and vandalism workers broadcast simultaneously | Per-client bounded `asyncio.Queue` drained sequentially by a single dedicated sender task per connection; reliable cleanup in `finally`. |
| **Gemini Free API rate/quota limits (429)** | AI features fail mid-demo or hit RPM/RPD caps | Shared provider-level rate limiter (`GEMINI_MAX_RPM`) and hourly call budget in `GeminiLLMClient` across both workers + shared 429 cooldown; single global Pulse Summary (60s cooldown, skip if idle); two-stage pre-filter + feature-level caps; graceful deterministic fallback. |
| **Metadata-only vandalism false positives** | Good-faith reverts (`"revert"`, `"vandal"`, `"undo"`) or legitimate large edits mislabeled as vandalism because RecentChanges lacks diffs | Never auto-flag revert/vandal/undo keywords; treat large deletions/blanking/bursts as suspicious signals (not proof); allow `insufficient_evidence` verdict; document limitation clearly. |
| **Prompt injection in Wikipedia comments** (`sample_events.jsonl` L171, L1064/L1173) | Classifier tricked into ignoring rules or leaking system prompt / `GEMINI_API_KEY` | Strict system/data separation, explicit anti-injection instructions, structured JSON validation via Pydantic, never include secrets in prompts; tested separately as security cases (not vandalism indicators). |
| **XSS via edit comments/titles** (`sample_events.jsonl` L1209, L1730) | Script execution in dashboard browser | Rely exclusively on React JSX text interpolation; validate `title_url` protocol (`http:`/`https:` only); tested separately as frontend security cases. |
| **Out-of-order / millisecond / missing timestamps & idle periods** | Wrong EPM/Top-10 counts, stale stats during silence, or crashes | Resolve `timestamp` (ms→s) → `meta.dt` → clock; separate replay (event-time watermark) vs. live (wall-clock + max-lateness + idle sweep) semantics with min-heap eviction. |
| **High live stream throughput** (50–100+ edits/sec) | Browser lag / memory leak / slow WS clients | Cap backend ring buffer & frontend edit list (200 items), bounded per-client WS queues with slow-client drop/disconnect policy. |
