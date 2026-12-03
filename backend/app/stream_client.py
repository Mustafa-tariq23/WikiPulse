"""Async Wikimedia SSE stream ingestion and offline JSONL replay runner.

Evolves `starter/stream_client.py`'s synchronous `requests.get(..., stream=True)` loop
into a non-blocking `httpx.AsyncClient` SSE consumer with W3C SSE framing, `Last-Event-ID`
resumption, exponential backoff reconnection, and deterministic JSONL replay support.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import inspect
import json
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

from app.config import Settings
from app.models import StreamState

logger = logging.getLogger(__name__)

_MAX_REPLAY_STEP_DELAY_SECONDS = 2.0
_MS_THRESHOLD = 100_000_000_000


@dataclass(frozen=True)
class SSEEvent:
    """Single dispatched Server-Sent Event."""

    data: str
    event_id: str | None = None
    event_type: str = "message"


class SSEParser:
    """Incremental W3C Server-Sent Events parser."""

    def __init__(self) -> None:
        self._data_lines: list[str] = []
        self._event_type: str = "message"
        self._last_event_id: str | None = None

    @property
    def last_event_id(self) -> str | None:
        """Most recent non-null SSE event ID seen on the stream."""
        return self._last_event_id

    def feed_line(self, raw_line: str) -> SSEEvent | None:
        """Consume one text line and return an SSEEvent when a blank boundary completes one."""
        line = raw_line.rstrip("\r\n")
        if line == "":
            if not self._data_lines:
                self._event_type = "message"
                return None
            payload = "\n".join(self._data_lines)
            event = SSEEvent(
                data=payload,
                event_id=self._last_event_id,
                event_type=self._event_type or "message",
            )
            self._data_lines.clear()
            self._event_type = "message"
            return event

        if line.startswith(":"):
            return None

        if ":" in line:
            field, value = line.split(":", 1)
            if value.startswith(" "):
                value = value[1:]
        else:
            field, value = line, ""

        if field == "data":
            self._data_lines.append(value)
        elif field == "event":
            self._event_type = value
        elif field == "id":
            if "\x00" not in value:
                self._last_event_id = value

        return None

    def reset_buffer(self) -> None:
        """Clear any partial event buffer when an upstream connection drops."""
        self._data_lines.clear()
        self._event_type = "message"


async def _invoke_callback(callback: Callable[[Any], Any], arg: Any) -> None:
    result = callback(arg)
    if inspect.isawaitable(result):
        await result


async def _sleep_or_stop(
    delay: float,
    stop_event: asyncio.Event,
    sleep: Callable[[float], Awaitable[None]],
) -> None:
    """Sleep up to `delay` seconds while exiting early if `stop_event` is set."""
    if delay <= 0:
        await sleep(0)
        return
    if sleep is asyncio.sleep:
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
    else:
        await sleep(delay)


class WikimediaStreamClient:
    """Single-connection async SSE client for Wikimedia EventStreams."""

    def __init__(
        self,
        settings: Settings,
        *,
        on_event: Callable[[str], Any],
        on_state_change: Callable[[StreamState], Any] | None = None,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._on_event = on_event
        self._on_state_change = on_state_change
        self._client_factory = client_factory or self._default_client_factory
        self._sleep = sleep
        self._parser = SSEParser()
        self._client: httpx.AsyncClient | None = None
        self._reconnect_attempts = 0

    def _default_client_factory(self) -> httpx.AsyncClient:
        timeout = httpx.Timeout(
            connect=10.0,
            read=self._settings.sse_read_timeout_seconds,
            write=10.0,
            pool=10.0,
        )
        return httpx.AsyncClient(timeout=timeout, follow_redirects=True)

    @property
    def last_event_id(self) -> str | None:
        """Last SSE event ID received from Wikimedia."""
        return self._parser.last_event_id

    @property
    def reconnect_attempts(self) -> int:
        """Total number of upstream reconnect attempts made."""
        return self._reconnect_attempts

    async def _emit_state(self, state: StreamState) -> None:
        if self._on_state_change is not None:
            await _invoke_callback(self._on_state_change, state)

    async def aclose(self) -> None:
        """Close the underlying httpx.AsyncClient if open."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def run(self, stop_event: asyncio.Event) -> None:
        """Stream events continuously until `stop_event` is set, reconnecting on errors."""
        self._client = self._client_factory()
        attempt = 0

        try:
            while not stop_event.is_set():
                await self._emit_state("connecting" if attempt == 0 else "reconnecting")
                headers = dict(self._settings.headers)
                if self._parser.last_event_id:
                    headers["Last-Event-ID"] = self._parser.last_event_id

                try:
                    logger.info("Connecting to Wikimedia SSE stream: %s", self._settings.stream_url)
                    async with self._client.stream(
                        "GET", self._settings.stream_url, headers=headers
                    ) as response:
                        response.raise_for_status()
                        await self._emit_state("connected")
                        logger.info("Connected to Wikimedia SSE stream")
                        attempt = 0
                        self._parser.reset_buffer()

                        async for line in response.aiter_lines():
                            if stop_event.is_set():
                                break
                            event = self._parser.feed_line(line)
                            if event is not None and event.data.strip():
                                try:
                                    await _invoke_callback(self._on_event, event.data)
                                except Exception as exc:  # pragma: no cover - defensive isolate
                                    logger.exception("Error processing SSE event payload: %s", exc)

                    if not stop_event.is_set():
                        logger.warning("Wikimedia SSE stream ended unexpectedly; reconnecting")
                except asyncio.CancelledError:
                    raise
                except (httpx.HTTPError, OSError) as exc:
                    if stop_event.is_set():
                        break
                    logger.warning("Wikimedia SSE connection error (%s): %s", type(exc).__name__, exc)

                if stop_event.is_set():
                    break

                self._parser.reset_buffer()
                self._reconnect_attempts += 1
                delay = min(
                    self._settings.sse_initial_backoff_seconds * (2**attempt),
                    self._settings.sse_max_backoff_seconds,
                )
                attempt += 1
                await self._emit_state("reconnecting")
                logger.info("Reconnecting to Wikimedia SSE in %.2fs (attempt %d)", delay, attempt)
                await _sleep_or_stop(delay, stop_event, self._sleep)
        finally:
            await self._emit_state("disconnected")
            await self.aclose()


def _extract_replay_timestamp(raw_line: str) -> int | None:
    """Best-effort timestamp extraction solely for pacing replay playback speed."""
    try:
        obj = json.loads(raw_line)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    ts = obj.get("timestamp")
    if isinstance(ts, (int, float)) and not isinstance(ts, bool) and ts >= 0:
        return int(ts // 1000) if ts > _MS_THRESHOLD else int(ts)
    return None


class JsonlReplayRunner:
    """Replays a JSONL recording through the shared EventManager pipeline."""

    def __init__(
        self,
        settings: Settings,
        *,
        on_event: Callable[[str], Any],
        on_state_change: Callable[[StreamState], Any] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._on_event = on_event
        self._on_state_change = on_state_change
        self._sleep = sleep

    async def _emit_state(self, state: StreamState) -> None:
        if self._on_state_change is not None:
            await _invoke_callback(self._on_state_change, state)

    async def run(self, stop_event: asyncio.Event) -> None:
        """Stream lines from `settings.replay_file` into `on_event` until EOF or stopped."""
        replay_path = Path(self._settings.replay_file)
        if not replay_path.exists():
            logger.error("Replay file does not exist: %s", replay_path)
            await self._emit_state("disconnected")
            return

        completed_normally = False
        try:
            await self._emit_state("replaying")
            logger.info(
                "Starting JSONL replay from %s (speed=%s, loop=%s)",
                replay_path,
                self._settings.replay_speed,
                self._settings.replay_loop,
            )
            while not stop_event.is_set():
                prev_ts: int | None = None
                with replay_path.open("r", encoding="utf-8") as fh:
                    for raw_line in fh:
                        if stop_event.is_set():
                            break
                        if self._settings.replay_speed > 0:
                            cur_ts = _extract_replay_timestamp(raw_line)
                            if prev_ts is not None and cur_ts is not None and cur_ts > prev_ts:
                                delta = min(
                                    (cur_ts - prev_ts) / self._settings.replay_speed,
                                    _MAX_REPLAY_STEP_DELAY_SECONDS,
                                )
                                await _sleep_or_stop(delta, stop_event, self._sleep)
                            if cur_ts is not None:
                                prev_ts = max(prev_ts, cur_ts) if prev_ts is not None else cur_ts
                        else:
                            await self._sleep(0)

                        if stop_event.is_set():
                            break
                        await _invoke_callback(self._on_event, raw_line)

                if not self._settings.replay_loop or stop_event.is_set():
                    completed_normally = not stop_event.is_set()
                    break
        except asyncio.CancelledError:
            raise
        finally:
            await self._emit_state("completed" if completed_normally else "disconnected")
            logger.info("JSONL replay finished (completed=%s)", completed_normally)
