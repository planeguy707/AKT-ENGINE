import asyncio
import contextlib
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from akt_engine import __version__
from akt_engine.bus import EventBus
from akt_engine.contracts.api import HealthReport
from akt_engine.contracts.catalog import default_registry
from akt_engine.contracts.events import EventRegistry
from akt_engine.contracts.system import SystemStarted, SystemStopped
from akt_engine.core.clock import Clock, SystemClock
from akt_engine.core.config import AktEngineConfig
from akt_engine.market_data.service import MarketDataService
from akt_engine.storage.database import Database
from akt_engine.storage.repositories import EventStore, SystemState

log = logging.getLogger(__name__)

SOURCE = "backend"
HEARTBEAT_KEY = "backend.heartbeat_at"


@dataclass
class _Running:
    db: Database
    registry: EventRegistry
    bus: EventBus
    events: EventStore
    state: SystemState
    started_at: datetime
    market_data: MarketDataService | None = None
    heartbeat: asyncio.Task[None] | None = None
    last_heartbeat_at: datetime | None = None


class Backend:
    def __init__(self, config: AktEngineConfig, clock: Clock | None = None) -> None:
        self.config = config
        self.clock = clock or SystemClock()
        self._run: _Running | None = None

    @property
    def running(self) -> _Running:
        if self._run is None:
            raise RuntimeError("backend is not running")
        return self._run

    async def start(self) -> None:
        if self._run is not None:
            raise RuntimeError("backend already started")
        db = Database.sqlite(self.config.db_path)
        await asyncio.to_thread(db.migrate)
        registry = default_registry()
        events = EventStore(db)
        bus = EventBus(registry, events)
        run = _Running(
            db=db,
            registry=registry,
            bus=bus,
            events=events,
            state=SystemState(db),
            started_at=self.clock.now(),
        )
        self._run = run
        replayed = await run.bus.replay_pending()
        if replayed:
            log.warning(
                "re-delivered events left undispatched by the previous run",
                extra={"fields": {"count": len(replayed)}},
            )
        md = MarketDataService(self.config.market_data, db, bus, self.clock)
        await md.start()
        run.market_data = md
        started = SystemStarted(
            version=__version__,
            config_fingerprint=self.config.fingerprint(),
            execution_mode=self.config.execution_mode,
        )
        await run.bus.publish(registry.create(started, source_module=SOURCE, clock=self.clock))
        await self._beat()
        run.heartbeat = asyncio.create_task(self._heartbeat_loop(), name="akt-engine-heartbeat")
        log.info("backend started", extra={"fields": {"db": str(self.config.db_path)}})

    async def stop(self, reason: str = "shutdown") -> None:
        run = self._run
        if run is None:
            return
        if run.heartbeat is not None:
            run.heartbeat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await run.heartbeat
        if run.market_data is not None:
            await run.market_data.stop()
        uptime = (self.clock.now() - run.started_at).total_seconds()
        stopped = SystemStopped(reason=reason, uptime_s=max(uptime, 0.0))
        try:
            await run.bus.publish(
                run.registry.create(stopped, source_module=SOURCE, clock=self.clock)
            )
        finally:
            run.db.close()
            self._run = None
        log.info("backend stopped", extra={"fields": {"reason": reason}})

    async def _beat(self) -> None:
        run = self.running
        now = self.clock.now()
        await run.state.set(HEARTBEAT_KEY, now.isoformat(), at=now)
        run.last_heartbeat_at = now

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(self.config.backend.heartbeat_interval_s)
            try:
                await self._beat()
            except Exception:
                log.exception("heartbeat failed")

    async def health(self) -> HealthReport:
        run = self.running
        now = self.clock.now()
        db_ok = await run.db.ping()
        max_age = timedelta(seconds=3 * self.config.backend.heartbeat_interval_s)
        fresh = run.last_heartbeat_at is not None and now - run.last_heartbeat_at <= max_age
        md_health = run.market_data.health_snapshot() if run.market_data else None
        md_ok = md_health is None or (
            md_health.skew_ok
            and not md_health.stale_symbols
            and (not md_health.enabled or md_health.stream_connected)
        )
        return HealthReport(
            status="ok" if db_ok and fresh and md_ok else "degraded",
            version=__version__,
            execution_mode=self.config.execution_mode,
            started_at=run.started_at,
            uptime_s=max((now - run.started_at).total_seconds(), 0.0),
            database="ok" if db_ok else "error",
            last_heartbeat_at=run.last_heartbeat_at,
            market_data=md_health,
        )
