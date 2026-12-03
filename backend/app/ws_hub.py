"""Concurrency-safe WebSocket hub with per-client queues and single sender tasks.

Each connected WebSocket client owns a bounded outgoing asyncio.Queue drained by one
dedicated sender coroutine. Multiple background tasks (ingestion, periodic stats, status)
enqueue messages without ever writing directly to a WebSocket concurrently.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
from typing import Any, Callable

from fastapi import WebSocket, WebSocketDisconnect

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class ClientConnection:
    """State for a single connected WebSocket client."""

    websocket: WebSocket
    queue: asyncio.Queue[dict[str, Any]]
    wiki_filter: str | None = None
    sender_task: asyncio.Task[None] | None = field(default=None, repr=False)
    dropped_messages: int = 0
    needs_resync: bool = False
    closed: bool = False


class WebSocketHub:
    """Manages WebSocket clients, isolated per-client queues, and slow-client resync."""

    def __init__(
        self,
        *,
        max_queue_size: int = 128,
        send_timeout_seconds: float = 5.0,
        snapshot_provider: Callable[[str | None], dict[str, Any]] | None = None,
    ) -> None:
        if max_queue_size < 1:
            raise ValueError("max_queue_size must be >= 1")
        self._max_queue_size = max_queue_size
        self._send_timeout_seconds = send_timeout_seconds
        self._snapshot_provider = snapshot_provider
        self._clients: set[ClientConnection] = set()

    @property
    def client_count(self) -> int:
        """Return number of currently registered clients."""
        return len(self._clients)

    @property
    def clients(self) -> list[ClientConnection]:
        """Return a shallow snapshot of registered client connections."""
        return list(self._clients)

    def set_snapshot_provider(self, provider: Callable[[str | None], dict[str, Any]]) -> None:
        """Attach callback returning a fresh snapshot dict for slow-client recovery."""
        self._snapshot_provider = provider

    async def connect(
        self,
        websocket: WebSocket,
        *,
        wiki_filter: str | None = None,
        accept: bool = True,
    ) -> ClientConnection:
        """Accept (optional) and register a WebSocket client with its single sender task."""
        if accept:
            await websocket.accept()
        clean_filter = wiki_filter.strip() if isinstance(wiki_filter, str) and wiki_filter.strip() else None
        conn = ClientConnection(
            websocket=websocket,
            queue=asyncio.Queue(maxsize=self._max_queue_size),
            wiki_filter=clean_filter,
        )
        self._clients.add(conn)
        conn.sender_task = asyncio.create_task(self._sender_loop(conn), name="ws-client-sender")
        return conn

    async def disconnect(self, conn: ClientConnection) -> None:
        """Idempotently unregister a client, cancel its sender task, and close its socket."""
        if conn.closed and conn not in self._clients:
            return
        conn.closed = True
        self._clients.discard(conn)

        current_task = asyncio.current_task()
        task = conn.sender_task
        if task is not None and task is not current_task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # pragma: no cover - defensive cleanup guard
                logger.debug("Sender task exited during disconnect cleanup: %s", exc)

        try:
            await conn.websocket.close()
        except (WebSocketDisconnect, RuntimeError, OSError):
            pass

    async def close_all(self) -> None:
        """Disconnect and clean up every active WebSocket client during shutdown."""
        for conn in list(self._clients):
            await self.disconnect(conn)

    def set_filter(self, conn: ClientConnection, wiki: str | None) -> None:
        """Update a client's active wiki filter."""
        conn.wiki_filter = wiki.strip() if isinstance(wiki, str) and wiki.strip() else None

    def enqueue(self, conn: ClientConnection, message: dict[str, Any]) -> None:
        """Enqueue a message to a single client without blocking producers.

        On queue overflow, drops the oldest queued item and marks `needs_resync`
        so the sender loop recovers with a fresh snapshot when caught up.
        """
        if conn.closed:
            return
        if conn.queue.full():
            try:
                conn.queue.get_nowait()
                conn.dropped_messages += 1
                conn.needs_resync = True
            except asyncio.QueueEmpty:
                pass
        try:
            conn.queue.put_nowait(message)
        except asyncio.QueueFull:  # pragma: no cover - single-thread asyncio race safety
            conn.dropped_messages += 1
            conn.needs_resync = True

    def broadcast_edit(self, edit_payload: dict[str, Any], *, wiki: str) -> None:
        """Enqueue a normalized edit to all clients whose wiki_filter matches."""
        envelope = {"type": "edit", "data": edit_payload}
        for conn in list(self._clients):
            if conn.wiki_filter is not None and conn.wiki_filter != wiki:
                continue
            self.enqueue(conn, envelope)

    def broadcast_stats(self, snapshot_fn: Callable[[str | None], dict[str, Any]]) -> None:
        """Enqueue periodic stats updates, caching snapshot computations per distinct wiki filter."""
        cached: dict[str | None, dict[str, Any]] = {}
        for conn in list(self._clients):
            key = conn.wiki_filter
            if key not in cached:
                cached[key] = {"type": "stats", "data": snapshot_fn(key)}
            self.enqueue(conn, cached[key])

    def broadcast_status(self, status_payload: dict[str, Any]) -> None:
        """Enqueue a stream status update to all connected clients."""
        envelope = {"type": "status", "data": status_payload}
        for conn in list(self._clients):
            self.enqueue(conn, envelope)

    def broadcast_summary(self, summary_payload: dict[str, Any]) -> None:
        """Enqueue a global PulseSummary update to all connected clients."""
        envelope = {"type": "summary", "data": summary_payload}
        for conn in list(self._clients):
            self.enqueue(conn, envelope)

    def broadcast_vandalism_update(self, assessment_payload: dict[str, Any], *, wiki: str) -> None:
        """Enqueue a vandalism assessment update to clients matching `wiki`."""
        envelope = {"type": "vandalism_update", "data": assessment_payload}
        for conn in list(self._clients):
            if conn.wiki_filter is not None and conn.wiki_filter != wiki:
                continue
            self.enqueue(conn, envelope)

    async def _sender_loop(self, conn: ClientConnection) -> None:
        """Sole coroutine permitted to write to `conn.websocket`."""
        try:
            while not conn.closed:
                message = await conn.queue.get()
                if conn.needs_resync and self._snapshot_provider is not None:
                    # Drain stale queued edits before sending a fresh snapshot.
                    while not conn.queue.empty():
                        try:
                            conn.queue.get_nowait()
                        except asyncio.QueueEmpty:
                            break
                    conn.needs_resync = False
                    message = {
                        "type": "snapshot",
                        "data": self._snapshot_provider(conn.wiki_filter),
                    }
                await asyncio.wait_for(
                    conn.websocket.send_json(message),
                    timeout=self._send_timeout_seconds,
                )
        except asyncio.CancelledError:
            raise
        except (WebSocketDisconnect, asyncio.TimeoutError, RuntimeError, OSError) as exc:
            logger.info("Closing WebSocket client after send error/disconnect: %s", type(exc).__name__)
        finally:
            conn.closed = True
            self._clients.discard(conn)
            try:
                await conn.websocket.close()
            except (WebSocketDisconnect, RuntimeError, OSError):
                pass
