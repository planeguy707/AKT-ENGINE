"""Opt-in checks against the real public Binance endpoints. Run with AKT_ENGINE_TEST_NETWORK=1.

Public, unauthenticated, read-only. Skipped by default so CI and offline runs stay deterministic.
"""

import asyncio
import json
import os

import httpx
import pytest
import websockets

from akt_engine.core.clock import SystemClock, to_epoch_ms
from akt_engine.core.config import MarketDataConfig
from akt_engine.market_data.binance import BinancePublic
from akt_engine.market_data.http import RateLimitedClient
from akt_engine.market_data.normalize import parse_ws_kline, validate_candle

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("AKT_ENGINE_TEST_NETWORK") != "1",
        reason="set AKT_ENGINE_TEST_NETWORK=1",
    ),
]


async def test_live_rest_and_websocket_against_binance() -> None:
    cfg = MarketDataConfig(enabled=True)
    clock = SystemClock()
    async with httpx.AsyncClient(timeout=30) as client:
        api = BinancePublic(
            RateLimitedClient(client, clock, max_weight_per_minute=cfg.max_weight_per_minute), cfg
        )
        skew = abs(await api.server_time_ms() - to_epoch_ms(clock.now()))
        assert skew < 5_000

        instruments = await api.instruments(cfg.symbols)
        assert {i.symbol for i in instruments} == set(cfg.symbols)  # EURUSDT included

        now = to_epoch_ms(clock.now())
        hour = 3_600_000
        start = now // hour * hour - 6 * hour
        bars = []
        async for candles, invalid in api.klines_range("EURUSDT", start, now // hour * hour - hour):
            assert invalid == []
            bars.extend(candles)
        assert len(bars) >= 4
        assert all(validate_candle(b) == [] for b in bars)

    async with websockets.connect(
        f"{cfg.stream_base_url}/stream?streams=btcusdt@kline_1h", open_timeout=30
    ) as ws:
        raw = await asyncio.wait_for(ws.recv(), timeout=30)
        candle, _closed = parse_ws_kline(json.loads(raw), cfg.exchange)
        assert candle.symbol == "BTCUSDT" and candle.timeframe == "1h"
        assert validate_candle(candle) == [] or candle.close_ms > now  # open bar may be partial
