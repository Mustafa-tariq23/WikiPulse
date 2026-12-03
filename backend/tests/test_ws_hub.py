"""Unit tests for EventManager and WebSocketHub concurrency, isolation, and overflow."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import WebSocketDisconnect

from app.config import Settings
from app.event_manager import EventManager
from app.models import NormalizedEdit


class MockWebSocket:
    """In-memory mock WebSocket tracking non-overlapping writes and disconnect state."""

    def __init__(
        self,
        *,
        send_delay: float = 0.0,
        fail_on_send: bool = False,
        gate: asyncio.Event | None = None,
    ) -> None:
        self.accepted = False
        self.closed = False
        self.sent: list[dict[str, Any]] = []
        self.send_delay = send_delay
        self.fail_on_send = fail_on_send
        self.gate = gate
        self._in_send = False
        self.concurrent_write_detected = False

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, data: dict[str, Any]) -> None:
        if self._in_send:
            self.concurrent_write_detected = True
            raise RuntimeError("Concurrent write detected on same WebSocket")
        self._in_send = True
        try:
            if self.gate is not None:
                await self.gate.wait()
            if self.send_delay > 0:
                await asyncio.sleep(self.send_delay)
            if self.fail_on_send:
                raise WebSocketDisconnect(code=1006)
            self.sent.append(data)
        finally:
            self._in_send = False

    async def close(self) -> None:
        self.closed = True


def _make_edit(idx: int, *, wiki: str = "enwiki", ts: int = 1_700_000_000) -> NormalizedEdit:
    return NormalizedEdit(
        event_id=f"ev-{idx}",
        type="edit",
        wiki=wiki,
        title=f"Page_{idx}",
        user="Tester",
        timestamp=ts + idx,
    )


def test_event_manager_bounded_history_and_stats_update() -> None:
    settings = Settings(stream_source="none", recent_events_limit=5)
    manager = EventManager(settings, clock=lambda: 1_700_000_010.0)

    for i in range(12):
        manager.process_edit(_make_edit(i, ts=1_700_000_000))

    assert len(manager.recent_edits) == 5
    assert [e.event_id for e in manager.recent_edits] == ["ev-11", "ev-10", "ev-9", "ev-8", "ev-7"]
    snap = manager.get_snapshot(now=1_700_000_015)
    assert snap.stats.edits_per_minute == 12
    assert snap.stats.edits_last_5m == 12


def test_ws_hub_multiple_clients_disconnection_and_concurrent_broadcasts() -> None:
    async def run_test() -> None:
        settings = Settings(stream_source="none", ws_client_queue_size=64)
        manager = EventManager(settings, clock=lambda: 1_700_000_100.0)
        hub = manager.hub

        ws1 = MockWebSocket(send_delay=0.002)
        ws2 = MockWebSocket(send_delay=0.002)
        ws_dead = MockWebSocket(fail_on_send=True)

        conn1 = await hub.connect(ws1)  # type: ignore[arg-type]
        conn2 = await hub.connect(ws2)  # type: ignore[arg-type]
        await hub.connect(ws_dead)  # type: ignore[arg-type]
        assert hub.client_count == 3

        # Trigger concurrent broadcasts from multiple tasks simultaneously
        async def edit_worker() -> None:
            for i in range(15):
                manager.process_edit(_make_edit(i, ts=1_700_000_090))
                await asyncio.sleep(0)

        async def stats_worker() -> None:
            for _ in range(10):
                manager.broadcast_stats_tick(now=1_700_000_105)
                await asyncio.sleep(0)

        async def status_worker() -> None:
            for _ in range(5):
                manager.set_stream_state("connected")
                await asyncio.sleep(0)

        await asyncio.gather(edit_worker(), stats_worker(), status_worker())
        # Allow sender tasks to drain all queued messages deterministically
        while not conn1.queue.empty() or not conn2.queue.empty():
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.01)

        # Dead client must be cleaned up automatically while healthy clients received all messages
        assert hub.client_count == 2
        assert ws_dead.closed is True
        assert ws1.concurrent_write_detected is False
        assert ws2.concurrent_write_detected is False
        assert sum(1 for m in ws1.sent if m["type"] == "edit") == 15
        assert sum(1 for m in ws1.sent if m["type"] == "stats") == 10
        assert sum(1 for m in ws1.sent if m["type"] == "status") == 5
        assert len(ws1.sent) == len(ws2.sent) == 30

        await hub.disconnect(conn1)
        await hub.disconnect(conn2)
        assert hub.client_count == 0
        assert conn1.sender_task is not None and conn1.sender_task.done()
        assert conn2.sender_task is not None and conn2.sender_task.done()

    asyncio.run(run_test())


def test_ws_hub_slow_client_overflow_recovers_with_snapshot_without_blocking_fast_client() -> None:
    async def run_test() -> None:
        settings = Settings(stream_source="none", ws_client_queue_size=3, recent_events_limit=20)
        manager = EventManager(settings, clock=lambda: 1_700_000_100.0)
        hub = manager.hub

        slow_gate = asyncio.Event()
        fast_ws = MockWebSocket()
        slow_ws = MockWebSocket(gate=slow_gate)

        fast_conn = await hub.connect(fast_ws)  # type: ignore[arg-type]
        slow_conn = await hub.connect(slow_ws)  # type: ignore[arg-type]

        # Push 10 edits yielding after each so fast_ws drains every edit while slow_ws blocks on edit 0
        for i in range(10):
            manager.process_edit(_make_edit(i, ts=1_700_000_090))
            await asyncio.sleep(0)

        # Fast client received all 10 edits immediately without waiting on slow_ws;
        # slow_ws overflowed its bounded queue (size 3)
        assert sum(1 for m in fast_ws.sent if m["type"] == "edit") == 10
        assert fast_conn.dropped_messages == 0
        assert slow_conn.dropped_messages > 0

        # Unblock slow_ws and let it drain; it must emit a fresh recovery snapshot
        slow_gate.set()
        while not slow_conn.queue.empty():
            await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert any(m["type"] == "snapshot" for m in slow_ws.sent)

        await hub.close_all()
        assert fast_conn.closed is True
        assert slow_conn.closed is True

    asyncio.run(run_test())
