from datetime import UTC, datetime, timedelta

import httpx
import pytest

from akt_engine.core.clock import SimulatedClock
from akt_engine.market_data.http import ExchangeBlockedError, RateLimitedClient


def _transport(handler):
    return httpx.MockTransport(handler)


@pytest.fixture
def clock() -> SimulatedClock:
    return SimulatedClock(datetime(2026, 1, 1, tzinfo=UTC))


async def test_respects_weight_budget_and_server_header(clock: SimulatedClock) -> None:
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)
        clock.advance(timedelta(seconds=s))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"X-MBX-USED-WEIGHT-1M": "50"}, content=b"{}")

    client = httpx.AsyncClient(transport=_transport(handler))
    limited = RateLimitedClient(client, clock, max_weight_per_minute=100, sleep=sleep)
    await limited.get("https://data-api.binance.vision/api/v3/time", weight=60)
    assert limited.used_weight == 60  # reserved 60; header 50 does not lower local count
    await limited.get("https://data-api.binance.vision/api/v3/time", weight=50)
    assert sleeps  # 60+50 would exceed budget 100 → wait for next minute
    await client.aclose()


async def test_429_retries_then_succeeds(clock: SimulatedClock) -> None:
    calls = {"n": 0}
    sleeps: list[float] = []

    async def sleep(s: float) -> None:
        sleeps.append(s)
        clock.advance(timedelta(seconds=s))

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "2"})
        return httpx.Response(200, content=b"ok")

    client = httpx.AsyncClient(transport=_transport(handler))
    limited = RateLimitedClient(client, clock, max_weight_per_minute=1000, sleep=sleep)
    resp = await limited.get("https://data-api.binance.vision/x", weight=1)
    assert resp is not None and resp.status_code == 200
    assert sleeps == [2.0]
    await client.aclose()


async def test_418_stops_without_retry(clock: SimulatedClock) -> None:
    async def sleep(s: float) -> None:
        clock.advance(timedelta(seconds=s))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(418, headers={"Retry-After": "120"})

    client = httpx.AsyncClient(transport=_transport(handler))
    limited = RateLimitedClient(client, clock, max_weight_per_minute=1000, sleep=sleep)
    with pytest.raises(ExchangeBlockedError, match="IP ban"):
        await limited.get("https://data-api.binance.vision/x", weight=1)
    await client.aclose()


async def test_404_missing_ok(clock: SimulatedClock) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    client = httpx.AsyncClient(transport=_transport(handler))
    limited = RateLimitedClient(client, clock, max_weight_per_minute=1000)
    assert await limited.get("https://data.binance.vision/missing.zip", missing_ok=True) is None
    await client.aclose()
