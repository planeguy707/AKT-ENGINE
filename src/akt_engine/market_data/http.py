"""HTTP access within Binance's documented limits.

- REQUEST_WEIGHT: 6000/min per IP (verified 2026-12-04). We budget max_weight_per_minute (default
  3000) per UTC minute and also trust the server's X-MBX-USED-WEIGHT-1M header, which counts
  every client on this IP.
- 429: wait Retry-After, then retry. 418 (IP ban) and 403 (WAF block): stop and raise; continuing
  would extend the ban.
- Timeouts, connection errors and 5xx: bounded retries with exponential backoff and jitter.
"""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

import httpx

from akt_engine.core.clock import Clock
from akt_engine.core.errors import AktEngineError

log = logging.getLogger(__name__)

Sleep = Callable[[float], Awaitable[None]]


class ExchangeBlockedError(AktEngineError):
    """Binance refused service (418 IP ban or 403 WAF). Do not retry before blocked_until."""

    def __init__(self, message: str, blocked_until: datetime | None) -> None:
        super().__init__(message)
        self.blocked_until = blocked_until


class RateLimitedClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        clock: Clock,
        *,
        max_weight_per_minute: int,
        sleep: Sleep = asyncio.sleep,
        max_attempts: int = 5,
        base_delay_s: float = 1.0,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self._client = client
        self._clock = clock
        self._budget = max_weight_per_minute
        self._sleep = sleep
        self._max_attempts = max_attempts
        self._base_delay = base_delay_s
        self._rng = rng
        self._minute: datetime | None = None
        self._used = 0
        self._blocked_until: datetime | None = None
        self._lock = asyncio.Lock()

    @property
    def used_weight(self) -> int:
        return self._used

    def _backoff(self, attempt: int) -> float:
        delay = min(self._base_delay * 2 ** (attempt - 1), 60.0)
        return float(delay * (0.5 + self._rng() / 2))

    async def _reserve(self, weight: int) -> None:
        async with self._lock:
            now = self._clock.now()
            if self._blocked_until is not None and now < self._blocked_until:
                raise ExchangeBlockedError("Binance access blocked", self._blocked_until)
            minute = now.replace(second=0, microsecond=0)
            if minute != self._minute:
                self._minute, self._used = minute, 0
            if self._used + weight > self._budget:
                wait = (minute + timedelta(minutes=1) - now).total_seconds() + 0.5
                log.info("weight budget reached; waiting", extra={"fields": {"wait_s": wait}})
                await self._sleep(wait)
                self._minute, self._used = self._clock.now().replace(second=0, microsecond=0), 0
            self._used += weight

    def _observe(self, response: httpx.Response) -> None:
        header = response.headers.get("x-mbx-used-weight-1m")
        if header and header.isdigit():
            self._used = max(self._used, int(header))

    def _retry_after(self, response: httpx.Response, default: float) -> float:
        value = response.headers.get("retry-after", "")
        return float(value) if value.replace(".", "", 1).isdigit() else default

    async def get(
        self,
        url: str,
        *,
        params: dict[str, str | int] | None = None,
        weight: int = 0,
        missing_ok: bool = False,
    ) -> httpx.Response | None:
        """GET with limits and retries. Returns None for 404 when missing_ok."""
        last_error: Exception | None = None
        for attempt in range(1, self._max_attempts + 1):
            await self._reserve(weight)
            try:
                response = await self._client.get(url, params=params)
            except httpx.TransportError as exc:
                last_error = exc
                log.warning("request failed", extra={"fields": {"url": url, "error": repr(exc)}})
                await self._sleep(self._backoff(attempt))
                continue
            self._observe(response)
            status = response.status_code
            if status == 200:
                return response
            if status == 404 and missing_ok:
                return None
            if status == 429:
                wait = self._retry_after(response, 60.0)
                log.warning("HTTP 429 rate limited", extra={"fields": {"wait_s": wait}})
                await self._sleep(wait)
                last_error = httpx.HTTPStatusError(
                    "429", request=response.request, response=response
                )
                continue
            if status in (418, 403):
                wait = self._retry_after(response, 120.0)
                self._blocked_until = self._clock.now() + timedelta(seconds=wait)
                raise ExchangeBlockedError(
                    f"HTTP {status} from Binance ({'IP ban' if status == 418 else 'WAF block'})",
                    self._blocked_until,
                )
            if status >= 500:
                last_error = httpx.HTTPStatusError(
                    str(status), request=response.request, response=response
                )
                await self._sleep(self._backoff(attempt))
                continue
            response.raise_for_status()
        assert last_error is not None
        raise last_error
