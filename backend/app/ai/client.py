"""Reusable async LLM client interface and Google Gemini Free API integration."""

from __future__ import annotations

import asyncio
from collections import deque
import json
import logging
import time
from typing import Any, Callable, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config import Settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """Base sanitized exception for LLM failures."""


class LLMUnavailableError(LLMError):
    """Raised when no LLM provider or API key is configured."""


class LLMRateLimitError(LLMError):
    """Raised when provider-level rate limits, hourly budget, or HTTP 429 cooldown block a call."""


class LLMTimeoutError(LLMError):
    """Raised when the upstream LLM request exceeds the configured timeout."""


class LLMInvalidResponseError(LLMError):
    """Raised when the LLM returns malformed JSON or fails Pydantic validation."""


class LLMClient(Protocol):
    """Minimal provider-agnostic interface for structured JSON generation."""

    @property
    def is_available(self) -> bool:
        """Whether this client can currently serve LLM requests."""
        ...

    @property
    def provider_name(self) -> str:
        """Short identifier for observability/health reporting."""
        ...

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        schema: type[T],
    ) -> T:
        """Send a prompt without tools and return a schema-validated Pydantic model."""
        ...

    async def aclose(self) -> None:
        """Release underlying HTTP resources."""
        ...


class UnavailableLLMClient:
    """Graceful no-op client used when no API key is configured or provider is disabled."""

    @property
    def is_available(self) -> bool:
        return False

    @property
    def provider_name(self) -> str:
        return "none"

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        schema: type[T],
    ) -> T:
        raise LLMUnavailableError("LLM provider is not configured")

    async def aclose(self) -> None:
        return None


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return stripped


class GeminiLLMClient:
    """Google Gemini generateContent client with shared rate limits and strict JSON validation."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._api_key = settings.gemini_api_key.strip()
        self._model = settings.gemini_model
        self._base_url = settings.gemini_api_base_url.rstrip("/")
        self._timeout_seconds = settings.gemini_timeout_seconds
        self._max_rpm = settings.gemini_max_rpm
        self._max_calls_per_hour = settings.gemini_max_calls_per_hour
        self._cooldown_seconds = settings.gemini_429_cooldown_seconds
        self._clock = clock

        self._owns_client = http_client is None
        self._http_client = http_client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=self._timeout_seconds, write=10.0, pool=10.0)
        )
        self._lock = asyncio.Lock()
        self._minute_calls: deque[float] = deque()
        self._hour_calls: deque[float] = deque()
        self._cooldown_until: float = 0.0

    @property
    def is_available(self) -> bool:
        return bool(self._api_key)

    @property
    def provider_name(self) -> str:
        return "gemini" if self.is_available else "none"

    def _redact(self, message: str) -> str:
        if self._api_key and self._api_key in message:
            return message.replace(self._api_key, "[REDACTED]")
        return message

    async def _acquire_budget(self) -> None:
        async with self._lock:
            now = self._clock()
            if now < self._cooldown_until:
                raise LLMRateLimitError("Gemini provider is in 429 cooldown")

            while self._minute_calls and now - self._minute_calls[0] >= 60.0:
                self._minute_calls.popleft()
            while self._hour_calls and now - self._hour_calls[0] >= 3600.0:
                self._hour_calls.popleft()

            if len(self._minute_calls) >= self._max_rpm:
                raise LLMRateLimitError("Shared Gemini per-minute rate limit reached")
            if len(self._hour_calls) >= self._max_calls_per_hour:
                raise LLMRateLimitError("Shared Gemini hourly call budget reached")

            self._minute_calls.append(now)
            self._hour_calls.append(now)

    async def _trigger_429_cooldown(self) -> None:
        async with self._lock:
            self._cooldown_until = max(self._cooldown_until, self._clock() + self._cooldown_seconds)

    async def generate_json(
        self,
        *,
        system_prompt: str,
        user_payload: str,
        schema: type[T],
    ) -> T:
        if not self.is_available:
            raise LLMUnavailableError("Gemini API key is not configured")

        await self._acquire_budget()

        url = f"{self._base_url}/models/{self._model}:generateContent"
        # Pass API key via header so it never appears in request URLs or HTTP error strings.
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_payload}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
            },
        }

        try:
            response = await asyncio.wait_for(
                self._http_client.post(url, headers=headers, json=body),
                timeout=self._timeout_seconds,
            )
        except (asyncio.TimeoutError, httpx.TimeoutException) as exc:
            raise LLMTimeoutError("Gemini request timed out") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"Gemini transport error: {self._redact(type(exc).__name__)}") from exc

        if response.status_code == 429:
            await self._trigger_429_cooldown()
            raise LLMRateLimitError("Gemini API returned HTTP 429 rate limit")
        if response.status_code >= 400:
            raise LLMError(f"Gemini API returned HTTP {response.status_code}")

        try:
            raw_body = response.json()
            candidates = raw_body["candidates"]
            parts = candidates[0]["content"]["parts"]
            text_out = "".join(
                part["text"] for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
            cleaned = _strip_code_fences(text_out)
            parsed = json.loads(cleaned)
            return schema.model_validate(parsed)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError, ValidationError) as exc:
            raise LLMInvalidResponseError(
                f"Gemini returned invalid structured JSON: {type(exc).__name__}"
            ) from exc

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http_client.aclose()


def create_llm_client(
    settings: Settings,
    *,
    http_client: httpx.AsyncClient | None = None,
    clock: Callable[[], float] = time.time,
) -> LLMClient:
    """Create the configured LLM client or UnavailableLLMClient when unconfigured."""
    if settings.llm_provider == "gemini" and settings.gemini_api_key.strip():
        return GeminiLLMClient(settings, http_client=http_client, clock=clock)
    return UnavailableLLMClient()
