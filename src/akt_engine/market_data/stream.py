"""Live WebSocket kline stream. Only closed bars (`k.x=true`) are stored and published."""

import asyncio
import contextlib
import json
import logging
import random
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import websockets

from akt_engine.bus import EventBus
from akt_engine.contracts.catalog import default_registry
from akt_engine.contracts.market import MarketBarClosed, SourceKind, SourceRecord
from akt_engine.core.clock import Clock, from_epoch_ms, to_epoch_ms
from akt_engine.core.config import MarketDataConfig
from akt_engine.core.ids import timeframe_ms
from akt_engine.market_data.binance import BinancePublic
from akt_engine.market_data.normalize import parse_ws_kline, validate_candle
from akt_engine.market_data.store import MarketStore

log = logging.getLogger(__name__)

Sleep = Callable[[float], Awaitable[None]]
MAX_BACKOFF_S = 60.0
# Binance drops connections after 24h; reconnect before that.
PROACTIVE_RECONNECT_S = 23 * 3600


class LiveCollector:
    def __init__(
        self,
        api: BinancePublic,
        store: MarketStore,
        bus: EventBus,
        config: MarketDataConfig,
        clock: Clock,
        *,
        connect: Any = websockets.connect,
        sleep: Sleep = asyncio.sleep,
        rng: Callable[[], float] = random.random,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._api = api
        self._store = store
        self._bus = bus
        self._cfg = config
        self._clock = clock
        self._connect = connect
        self._sleep = sleep
        self._rng = rng
        self._monotonic = monotonic
        self._registry = default_registry()
        step = timeframe_ms(config.timeframe)
        assert step is not None
        self._step = step
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self.last_message_at: datetime | None = None
        self.connected = False
        self.reconnects = 0

    @property
    def stream_url(self) -> str:
        streams = "/".join(f"{s.lower()}@kline_{self._cfg.timeframe}" for s in self._cfg.symbols)
        return f"{self._cfg.stream_base_url}/stream?streams={streams}"

    def start(self) -> None:
        if self._task is not None:
            raise RuntimeError("live collector already started")
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="akt-engine-market-stream")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self.connected = False

    async def catchup(self) -> int:
        """REST-fill any gap between the last stored bar and the last closed bar."""
        inserted = 0
        now = self._clock.now()
        # Just after a boundary our clock may be ahead of Binance's, and REST would return a
        # bar that is still forming. Wait out the tolerated skew before reading it.
        since_close = to_epoch_ms(now) % self._step
        if since_close < self._cfg.max_clock_skew_ms:
            await self._sleep((self._cfg.max_clock_skew_ms - since_close) / 1000)
        current_hour = now.replace(minute=0, second=0, microsecond=0)
        end_open = to_epoch_ms(current_hour) - self._step
        max_lookback = to_epoch_ms(now) - self._cfg.live_catchup_max_days * 86_400_000
        for symbol in self._cfg.symbols:
            last = await self._store.last_open_ms(self._cfg.exchange, symbol, self._cfg.timeframe)
            start = max_lookback if last is None else last + self._step
            if start > end_open:
                continue
            async for candles, invalid in self._api.klines_range(symbol, start, end_open):
                if not candles and not invalid:
                    continue
                source = SourceRecord(
                    exchange=self._cfg.exchange,
                    symbol=symbol,
                    timeframe=self._cfg.timeframe,
                    kind="rest",
                    ref=f"rest-catchup:{start}-{end_open}",
                    period_start_ms=candles[0].open_ms if candles else start,
                    period_end_ms=candles[-1].open_ms if candles else end_open,
                )
                result = await self._store.upsert_candles(
                    candles, source=source, invalid=invalid, at=self._clock.now()
                )
                inserted += result.inserted
                for candle in result.inserted_candles:
                    await self._publish(candle, source_kind="rest")
        return inserted

    async def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            try:
                await self._session()
                attempt = 0
            except asyncio.CancelledError:
                raise
            except Exception:
                attempt += 1
                self.reconnects += 1
                self.connected = False
                delay = min(2 ** (attempt - 1), MAX_BACKOFF_S) * (0.5 + self._rng() / 2)
                log.exception(
                    "market stream disconnected; reconnecting",
                    extra={"fields": {"attempt": attempt, "delay_s": delay}},
                )
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=delay)
                    return
                except TimeoutError:
                    continue

    async def _session(self) -> None:
        url = self.stream_url
        async with self._connect(url, open_timeout=30, ping_interval=20) as ws:
            self.connected = True
            log.info("market stream connected", extra={"fields": {"url": url}})
            deadline = self._monotonic() + PROACTIVE_RECONNECT_S
            # Catch up only once subscribed: a bar closing in between is then buffered by the
            # socket instead of lost. Overlap is harmless because inserts are idempotent.
            await self.catchup()
            while not self._stop.is_set():
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    log.info("proactive reconnect before Binance 24h limit")
                    return
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=min(remaining, 60.0))
                except TimeoutError:
                    continue
                self.last_message_at = self._clock.now()
                text = raw if isinstance(raw, str) else raw.decode()
                await self._on_message(json.loads(text))

    async def _on_message(self, message: dict[str, Any]) -> None:
        candle, closed = parse_ws_kline(message, self._cfg.exchange)
        if not closed:
            return
        if candle.symbol not in self._cfg.symbols or candle.timeframe != self._cfg.timeframe:
            return
        source = SourceRecord(
            exchange=self._cfg.exchange,
            symbol=candle.symbol,
            timeframe=candle.timeframe,
            kind="ws",
            ref="ws",
            period_start_ms=candle.open_ms,
            period_end_ms=candle.open_ms,
        )
        problems = validate_candle(candle)
        if problems:
            log.warning(
                "invalid live bar rejected",
                extra={"fields": {"symbol": candle.symbol, "problems": problems}},
            )
        result = await self._store.upsert_candles(
            [] if problems else [candle],
            source=source,
            invalid=[(candle.model_dump(mode="json"), problems)] if problems else [],
            at=self._clock.now(),
        )
        if result.inserted:
            await self._publish(candle, source_kind="ws")

    async def _publish(self, candle: Any, *, source_kind: SourceKind) -> None:
        payload = MarketBarClosed(candle=candle, source=source_kind)
        envelope = self._registry.create(
            payload,
            source_module="market_data",
            clock=self._clock,
            occurred_at=from_epoch_ms(candle.close_ms),
        )
        await self._bus.publish(envelope)
