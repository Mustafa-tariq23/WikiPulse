"""Unit tests for PulseSummaryService and GeminiLLMClient (offline, mocked)."""

from __future__ import annotations

import asyncio
import json

import httpx

from app.ai.client import (
    GeminiLLMClient,
    LLMInvalidResponseError,
    LLMRateLimitError,
    LLMTimeoutError,
    UnavailableLLMClient,
)
from app.ai.summary import PulseSummaryService
from app.config import Settings
from app.models import NormalizedEdit, PulseSummary, StatsSnapshot, TopPage


def _make_stats(epm: int = 12, edits_5m: int = 45) -> StatsSnapshot:
    return StatsSnapshot(
        edits_per_minute=epm,
        edits_last_5m=edits_5m,
        epm_history=[],
        top_pages=[
            TopPage(wiki="enwiki", title="Artificial intelligence", count=14, last_edited=1_794_996_000)
        ],
        active_wikis=["enwiki", "frwiki"],
        as_of=1_794_996_000,
    )


def _make_edit(idx: int = 1, comment: str = "Updated citations") -> NormalizedEdit:
    return NormalizedEdit(
        event_id=f"sum-ev-{idx}",
        type="edit",
        wiki="enwiki" if idx % 2 else "frwiki",
        title="Artificial intelligence",
        user="Editor1",
        comment=comment,
        timestamp=1_794_996_000 + idx,
        length_old=1000,
        length_new=1050,
        length_delta=50,
    )


def test_pulse_summary_valid_response_and_bounded_input() -> None:
    async def run_test() -> None:
        captured_payloads: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["x-goog-api-key"] == "secret-test-key"
            assert "secret-test-key" not in str(request.url)
            body = json.loads(request.content.decode("utf-8"))
            captured_payloads.append(body["contents"][0]["parts"][0]["text"])
            assert "tools" not in body
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "summary": "English Wikipedia leads activity with 12 edits in the last minute and 45 over 5 minutes, centered on Artificial intelligence."
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            )

        settings = Settings(
            stream_source="none",
            llm_provider="gemini",
            gemini_api_key="secret-test-key",
            summary_recent_sample_limit=2,
            ai_max_comment_chars=25,
        )
        client = GeminiLLMClient(
            settings,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            clock=lambda: 1000.0,
        )
        published: list[PulseSummary] = []
        service = PulseSummaryService(
            settings,
            client,
            stats_provider=lambda: _make_stats(12, 45),
            recent_edits_provider=lambda: [
                _make_edit(1, comment="A" * 100),
                _make_edit(2, comment="Normal comment"),
                _make_edit(3, comment="Should be excluded by sample cap"),
            ],
            on_summary=published.append,
            clock=lambda: 1000.0,
        )

        summary = await service.refresh_once()
        await client.aclose()

        assert summary is not None
        assert summary.status == "ready"
        assert "Artificial intelligence" in summary.text
        assert len(published) == 1
        assert "<UNTRUSTED_ACTIVITY_DATA>" in captured_payloads[0]
        assert "Should be excluded by sample cap" not in captured_payloads[0]
        assert "A" * 30 not in captured_payloads[0]  # truncated to 25 chars

    asyncio.run(run_test())


def test_pulse_summary_empty_data_skips_llm() -> None:
    async def run_test() -> None:
        calls = 0

        class CountingClient(UnavailableLLMClient):
            @property
            def is_available(self) -> bool:
                return True

            async def generate_json(self, **kwargs: object) -> object:
                nonlocal calls
                calls += 1
                raise AssertionError("Should not call LLM on empty data")

        published: list[PulseSummary] = []
        service = PulseSummaryService(
            Settings(stream_source="none"),
            CountingClient(),  # type: ignore[arg-type]
            stats_provider=lambda: _make_stats(0, 0),
            recent_edits_provider=list,
            on_summary=published.append,
            clock=lambda: 500.0,
        )

        summary = await service.refresh_once()
        assert summary is not None
        assert summary.status == "empty"
        assert calls == 0
        assert len(published) == 1

    asyncio.run(run_test())


def test_pulse_summary_missing_api_key() -> None:
    async def run_test() -> None:
        published: list[PulseSummary] = []
        service = PulseSummaryService(
            Settings(stream_source="none", llm_provider="gemini", gemini_api_key=""),
            UnavailableLLMClient(),
            stats_provider=lambda: _make_stats(5, 20),
            recent_edits_provider=lambda: [_make_edit(1)],
            on_summary=published.append,
            clock=lambda: 500.0,
        )

        summary = await service.refresh_once()
        assert summary is not None
        assert summary.status == "unavailable"
        assert len(published) == 1

    asyncio.run(run_test())


def test_pulse_summary_timeout_failure_and_invalid_response_preserve_last_valid() -> None:
    async def run_test() -> None:
        mode = ["ok"]

        class FlakyClient(UnavailableLLMClient):
            @property
            def is_available(self) -> bool:
                return True

            async def generate_json(self, *, system_prompt: str, user_payload: str, schema: type) -> object:
                if mode[0] == "ok":
                    return schema.model_validate({"summary": "First valid summary."})
                if mode[0] == "timeout":
                    raise LLMTimeoutError("timed out")
                if mode[0] == "invalid":
                    raise LLMInvalidResponseError("bad json")
                raise LLMRateLimitError("429")

        published: list[PulseSummary] = []
        service = PulseSummaryService(
            Settings(stream_source="none"),
            FlakyClient(),  # type: ignore[arg-type]
            stats_provider=lambda: _make_stats(10, 30),
            recent_edits_provider=lambda: [_make_edit(1)],
            on_summary=published.append,
            clock=lambda: 100.0,
        )

        first = await service.refresh_once()
        assert first is not None and first.status == "ready"
        assert first.text == "First valid summary."

        for failing_mode in ("timeout", "invalid", "rate_limit"):
            mode[0] = failing_mode
            res = await service.refresh_once()
            assert res is not None
            assert res.status == "ready"
            assert res.text == "First valid summary."

        # No error payloads overwrote the valid summary
        assert len(published) == 1

    asyncio.run(run_test())


def test_pulse_summary_no_overlapping_calls() -> None:
    async def run_test() -> None:
        entered = asyncio.Event()
        release = asyncio.Event()
        call_count = 0

        class SlowClient(UnavailableLLMClient):
            @property
            def is_available(self) -> bool:
                return True

            async def generate_json(self, *, system_prompt: str, user_payload: str, schema: type) -> object:
                nonlocal call_count
                call_count += 1
                entered.set()
                await release.wait()
                return schema.model_validate({"summary": "Done."})

        service = PulseSummaryService(
            Settings(stream_source="none"),
            SlowClient(),  # type: ignore[arg-type]
            stats_provider=lambda: _make_stats(10, 30),
            recent_edits_provider=lambda: [_make_edit(1)],
            on_summary=lambda _: None,
        )

        first_task = asyncio.create_task(service.refresh_once())
        await entered.wait()

        # Overlapping call while first is in flight must return None immediately without invoking LLM
        overlap = await service.refresh_once()
        assert overlap is None
        assert call_count == 1

        release.set()
        first_res = await first_task
        assert first_res is not None and first_res.status == "ready"
        assert call_count == 1

    asyncio.run(run_test())


def test_gemini_client_handles_http_errors_429_and_never_leaks_key() -> None:
    async def run_test() -> None:
        now = [100.0]

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, json={"error": "rate limited"})

        settings = Settings(
            stream_source="none",
            llm_provider="gemini",
            gemini_api_key="SUPER_SECRET_API_KEY_12345",
            gemini_429_cooldown_seconds=60.0,
        )
        client = GeminiLLMClient(
            settings,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
            clock=lambda: now[0],
        )

        try:
            try:
                await client.generate_json(
                    system_prompt="sys",
                    user_payload="usr",
                    schema=PulseSummary,
                )
                raise AssertionError("Expected LLMRateLimitError")
            except LLMRateLimitError as exc:
                assert "SUPER_SECRET_API_KEY_12345" not in str(exc)

            # Subsequent call during cooldown fails locally before hitting HTTP
            try:
                await client.generate_json(
                    system_prompt="sys",
                    user_payload="usr",
                    schema=PulseSummary,
                )
                raise AssertionError("Expected LLMRateLimitError during cooldown")
            except LLMRateLimitError as exc:
                assert "cooldown" in str(exc).lower()
        finally:
            await client.aclose()

    asyncio.run(run_test())
