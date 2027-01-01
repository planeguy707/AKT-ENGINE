"""Market data service: instruments, clock skew, staleness, live collector lifecycle."""

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field

import httpx

from akt_engine.bus import EventBus
from akt_engine.contracts.api import MarketDataHealth
from akt_engine.contracts.catalog import default_registry
from akt_engine.contracts.market import MarketDataStale
from akt_engine.core.clock import Clock, to_epoch_ms
from akt_engine.core.config import MarketDataConfig
from akt_engine.core.ids import timeframe_ms
from akt_engine.market_data.binance import BinancePublic
from akt_engine.market_data.http import RateLimitedClient
from akt_engine.market_data.store import MarketStore
from akt_engine.market_data.stream import LiveCollector
from akt_engine.storage.database import Database

log = logging.getLogger(__name__)


@dataclass
class MarketDataRuntime:
    store: MarketStore
    api: BinancePublic
    http: RateLimitedClient
    client: httpx.AsyncClient
    collector: LiveCollector | None = None
    clock_skew_ms: int | None = None
    stale_symbols: list[str] = field(default_factory=list)
    watch_task: asyncio.Task[None] | None = None


class MarketDataService:
    def __init__(
        self,
        config: MarketDataConfig,
        db: Database,
        bus: EventBus,
        clock: Clock,
    ) -> None:
        self._cfg = config
        self._db = db
        self._bus = bus
        self._clock = clock
        self._registry = default_registry()
        self._runtime: MarketDataRuntime | None = None
        step = timeframe_ms(config.timeframe)
        assert step is not None
        self._step = step

    @property
    def runtime(self) -> MarketDataRuntime:
        if self._runtime is None:
            raise RuntimeError("market data service is not running")
        return self._runtime

    async def start(self) -> None:
        if self._runtime is not None:
            raise RuntimeError("market data service already started")
        store = MarketStore(self._db)
        if not self._cfg.enabled:
            # Tests and offline runs: no network client, no stream.
            self._runtime = MarketDataRuntime(
                store=store,
                api=None,  # type: ignore[arg-type]
                http=None,  # type: ignore[arg-type]
                client=None,  # type: ignore[arg-type]
                clock_skew_ms=0,
            )
            log.info("market data service started (disabled)")
            return
        client = httpx.AsyncClient(timeout=30.0, headers={"User-Agent": "akt-engine/0.2"})
        http = RateLimitedClient(
            client, self._clock, max_weight_per_minute=self._cfg.max_weight_per_minute
        )
        api = BinancePublic(http, self._cfg)
        runtime = MarketDataRuntime(store=store, api=api, http=http, client=client)
        self._runtime = runtime
        await self.refresh_clock_skew()
        collector = LiveCollector(api, store, self._bus, self._cfg, self._clock)
        runtime.collector = collector
        collector.start()
        runtime.watch_task = asyncio.create_task(self._watch_loop(), name="akt-engine-md-watch")
        log.info(
            "market data service started",
            extra={"fields": {"enabled": True, "symbols": list(self._cfg.symbols)}},
        )

    async def stop(self) -> None:
        runtime = self._runtime
        if runtime is None:
            return
        if runtime.watch_task is not None:
            runtime.watch_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await runtime.watch_task
        if runtime.collector is not None:
            await runtime.collector.stop()
        if runtime.client is not None:
            await runtime.client.aclose()
        self._runtime = None

    async def refresh_clock_skew(self) -> int:
        server_ms = await self.runtime.api.server_time_ms()
        local_ms = to_epoch_ms(self._clock.now())
        skew = abs(server_ms - local_ms)
        self.runtime.clock_skew_ms = skew
        return skew

    async def check_staleness(self) -> list[str]:
        now_ms = to_epoch_ms(self._clock.now())
        grace_ms = self._cfg.stale_grace_s * 1000
        # Newest bar that closed at least `grace` ago. The bar still forming is never due.
        expected_open = ((now_ms - grace_ms) // self._step) * self._step - self._step
        already_stale = set(self.runtime.stale_symbols)
        stale: list[str] = []
        for symbol in self._cfg.symbols:
            last = await self.runtime.store.last_open_ms(
                self._cfg.exchange, symbol, self._cfg.timeframe
            )
            if last is None or last < expected_open:
                stale.append(symbol)
                if symbol in already_stale:
                    continue  # one event per outage, not one per check
                payload = MarketDataStale(
                    exchange=self._cfg.exchange,
                    symbol=symbol,
                    timeframe=self._cfg.timeframe,
                    last_open_ms=last,
                    expected_open_ms=expected_open,
                )
                await self._bus.publish(
                    self._registry.create(payload, source_module="market_data", clock=self._clock)
                )
        self.runtime.stale_symbols = stale
        return stale

    async def _watch_loop(self) -> None:
        while True:
            await asyncio.sleep(60)
            try:
                await self.refresh_clock_skew()
                await self.check_staleness()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("market data watch failed")

    def health_snapshot(self) -> MarketDataHealth:
        runtime = self._runtime
        if runtime is None:
            return MarketDataHealth(
                enabled=self._cfg.enabled,
                stream_connected=False,
                clock_skew_ms=None,
                skew_ok=False,
                stale_symbols=list(self._cfg.symbols),
            )
        skew = runtime.clock_skew_ms
        skew_ok = skew is not None and skew <= self._cfg.max_clock_skew_ms
        connected = runtime.collector.connected if runtime.collector else False
        return MarketDataHealth(
            enabled=self._cfg.enabled,
            stream_connected=connected,
            clock_skew_ms=skew,
            skew_ok=skew_ok,
            stale_symbols=list(runtime.stale_symbols),
        )
