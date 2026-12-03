"""Environment-driven settings for WikiPulse backend."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Literal, cast

StreamSource = Literal["live", "replay", "none"]

# Preserved from starter/stream_client.py
STREAM_URL = "https://stream.wikimedia.org/v2/stream/recentchange"
DEFAULT_USER_AGENT = "WikiPulse/0.1 (take-home starter)"

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_REPLAY_FILE = str(_REPO_ROOT / "sample_events.jsonl")


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(raw: str | None, default: int, *, minimum: int = 1) -> int:
    if raw is None:
        return default
    try:
        val = int(raw.strip())
    except ValueError:
        return default
    return max(minimum, val)


def _parse_float(raw: str | None, default: float, *, minimum: float = 0.0) -> float:
    if raw is None:
        return default
    try:
        val = float(raw.strip())
    except ValueError:
        return default
    return max(minimum, val)


@dataclass(frozen=True)
class Settings:
    """Runtime configuration loaded from environment variables."""

    stream_source: StreamSource = "live"
    stream_url: str = STREAM_URL
    user_agent: str = DEFAULT_USER_AGENT
    replay_file: str = _DEFAULT_REPLAY_FILE
    replay_speed: float = 1.0
    replay_loop: bool = False
    recent_events_limit: int = 500
    stats_broadcast_interval_seconds: float = 1.0
    ws_client_queue_size: int = 128
    ws_send_timeout_seconds: float = 5.0
    sse_initial_backoff_seconds: float = 1.0
    sse_max_backoff_seconds: float = 30.0
    sse_read_timeout_seconds: float = 60.0
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

    @property
    def headers(self) -> dict[str, str]:
        """HTTP headers for upstream Wikimedia SSE requests."""
        return {
            "User-Agent": self.user_agent,
            "Accept": "text/event-stream",
        }

    @classmethod
    def from_env(cls) -> Settings:
        """Build Settings from process environment variables."""
        raw_source = (os.getenv("STREAM_SOURCE") or "live").strip().lower()
        if raw_source not in {"live", "replay", "none"}:
            raw_source = "live"

        raw_replay_file = (os.getenv("REPLAY_FILE") or "").strip()
        replay_file = raw_replay_file or _DEFAULT_REPLAY_FILE
        if not Path(replay_file).is_absolute():
            replay_file = str((_REPO_ROOT / replay_file).resolve())

        raw_cors = os.getenv("CORS_ORIGINS")
        if raw_cors is not None:
            cors_origins = tuple(o.strip() for o in raw_cors.split(",") if o.strip())
        else:
            cors_origins = ("http://localhost:5173", "http://127.0.0.1:5173")

        return cls(
            stream_source=cast(StreamSource, raw_source),
            stream_url=(os.getenv("STREAM_URL") or STREAM_URL).strip() or STREAM_URL,
            user_agent=(os.getenv("WIKIPULSE_USER_AGENT") or DEFAULT_USER_AGENT).strip()
            or DEFAULT_USER_AGENT,
            replay_file=replay_file,
            replay_speed=_parse_float(os.getenv("REPLAY_SPEED"), 1.0, minimum=0.0),
            replay_loop=_parse_bool(os.getenv("REPLAY_LOOP"), False),
            recent_events_limit=_parse_int(os.getenv("RECENT_EVENTS_LIMIT"), 500, minimum=1),
            stats_broadcast_interval_seconds=_parse_float(
                os.getenv("STATS_BROADCAST_INTERVAL_SECONDS"), 1.0, minimum=0.05
            ),
            ws_client_queue_size=_parse_int(os.getenv("WS_CLIENT_QUEUE_SIZE"), 128, minimum=1),
            ws_send_timeout_seconds=_parse_float(
                os.getenv("WS_SEND_TIMEOUT_SECONDS"), 5.0, minimum=0.1
            ),
            sse_initial_backoff_seconds=_parse_float(
                os.getenv("SSE_INITIAL_BACKOFF_SECONDS"), 1.0, minimum=0.0
            ),
            sse_max_backoff_seconds=_parse_float(
                os.getenv("SSE_MAX_BACKOFF_SECONDS"), 30.0, minimum=0.1
            ),
            sse_read_timeout_seconds=_parse_float(
                os.getenv("SSE_READ_TIMEOUT_SECONDS"), 60.0, minimum=1.0
            ),
            cors_origins=cors_origins,
        )
