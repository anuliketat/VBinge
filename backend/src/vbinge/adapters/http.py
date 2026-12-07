"""Shared outbound HTTP client: token bucket, bounded retries with jittered backoff, Retry-After,
401/403 stop, per-source circuit breaker, timeouts, usage counters (spec 6.4, 15.3)."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from vbinge.adapters.errors import (
    CircuitOpen,
    CredentialInvalid,
    NotFound,
    RateLimited,
    SourceError,
    UpstreamUnavailable,
)

log = logging.getLogger(__name__)
MAX_RETRY_AFTER_S = 60.0


@dataclass
class Usage:
    requests: int = 0
    errors: int = 0
    rate_limited: int = 0


@dataclass
class CircuitBreaker:
    threshold: int = 5
    cooldown_s: float = 60.0
    clock: Callable[[], float] = time.monotonic
    failures: int = 0
    opened_at: float | None = None

    def check(self, source: str) -> None:
        if self.opened_at is None:
            return
        if self.clock() - self.opened_at >= self.cooldown_s:
            return  # half-open: let one call through
        raise CircuitOpen("circuit open", source=source)

    def success(self) -> None:
        self.failures = 0
        self.opened_at = None

    def failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = self.clock()


class TokenBucket:
    def __init__(self, rate_per_s: float, burst: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.rate, self.capacity, self.clock = rate_per_s, float(burst), clock
        self.tokens, self.stamp = float(burst), clock()
        self._lock = asyncio.Lock()

    async def acquire(self, sleep: Callable[[float], Awaitable[None]]) -> None:
        async with self._lock:
            while True:
                now = self.clock()
                self.tokens = min(self.capacity, self.tokens + (now - self.stamp) * self.rate)
                self.stamp = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    return
                await sleep((1 - self.tokens) / self.rate)


@dataclass
class SourceClient:
    source_key: str
    base_url: str
    headers: dict[str, str] = field(default_factory=dict)
    rate_per_s: float = 5.0
    burst: int = 5
    max_retries: int = 4
    timeout_s: float = 15.0
    backoff_base_s: float = 0.5
    breaker: CircuitBreaker = field(default_factory=CircuitBreaker)
    transport: httpx.AsyncBaseTransport | None = None
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    on_credential_invalid: Callable[[str], None] | None = None
    usage: Usage = field(default_factory=Usage)

    def __post_init__(self) -> None:
        self._bucket = TokenBucket(self.rate_per_s, self.burst)
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=self.headers,
            timeout=self.timeout_s,
            transport=self.transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    def _delay(self, attempt: int, retry_after: float | None) -> float:
        if retry_after is not None:
            return min(retry_after, MAX_RETRY_AFTER_S)
        return float(self.backoff_base_s * (2.0**attempt) * (0.5 + random.random() / 2))  # noqa: S311

    async def get(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        self.breaker.check(self.source_key)
        last: SourceError | None = None
        for attempt in range(self.max_retries + 1):
            await self._bucket.acquire(self.sleep)
            self.usage.requests += 1
            retry_after: float | None = None
            try:
                resp = await self._client.get(path, params=params)
            except httpx.TransportError as exc:
                self.usage.errors += 1
                last = UpstreamUnavailable(f"transport error: {type(exc).__name__}", source=self.source_key)
            else:
                code = resp.status_code
                if code < 400:
                    self.breaker.success()
                    return resp
                self.usage.errors += 1
                if code in (401, 403):
                    log.warning("credential rejected", extra={"source": self.source_key, "status": code})
                    if self.on_credential_invalid:
                        self.on_credential_invalid(self.source_key)
                    raise CredentialInvalid(f"{self.source_key} rejected credentials", source=self.source_key)
                if code == 404:
                    raise NotFound(f"{path} not found", source=self.source_key)
                if code == 429:
                    self.usage.rate_limited += 1
                    ra = resp.headers.get("Retry-After")
                    retry_after = float(ra) if ra and ra.replace(".", "", 1).isdigit() else None
                    last = RateLimited("rate limited", source=self.source_key)
                elif code >= 500:
                    last = UpstreamUnavailable(f"upstream {code}", source=self.source_key)
                else:
                    raise SourceError(f"unexpected status {code}", source=self.source_key)
            if attempt < self.max_retries:
                await self.sleep(self._delay(attempt, retry_after))
        self.breaker.failure()
        assert last is not None
        raise last

    async def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        resp = await self.get(path, params)
        try:
            return resp.json()
        except ValueError as exc:
            raise UpstreamUnavailable("non-JSON response", source=self.source_key) from exc
