"""WikiPulse FastAPI backend entrypoint (Milestone 1.1).

Provenance: Evolves `starter/stream_client.py` (which remains untouched in `starter/` as a
reference snapshot), preserving `STREAM_URL`, `HEADERS`, and the `GET /health` top-level
contract (`status`, `clients`) while separating normalization into `app.normalizer`.
Live streaming, WebSockets, rolling statistics, and AI workers are deferred to later milestones.
"""

from __future__ import annotations

from fastapi import FastAPI

from app.models import HealthResponse
from app.normalizer import EventNormalizer

# Preserved from starter/stream_client.py for Milestone 1.2 ingestion reuse.
STREAM_URL = "https://stream.wikimedia.org/v2/stream/recentchange"
HEADERS = {"User-Agent": "WikiPulse/0.1 (take-home starter)"}


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    application = FastAPI(title="WikiPulse Backend", version="0.1.0")
    normalizer = EventNormalizer()
    application.state.normalizer = normalizer

    @application.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            clients=0,
            normalizer=application.state.normalizer.stats,
        )

    return application


app = create_app()
