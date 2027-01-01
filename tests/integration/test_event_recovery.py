"""Crash-recovery semantics of the event bus on the real SQLite event store."""

from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from akt_engine.app.backend import Backend
from akt_engine.bus import EventBus
from akt_engine.contracts.catalog import default_registry
from akt_engine.contracts.events import EventEnvelope
from akt_engine.contracts.system import SystemStarted, SystemStopped
from akt_engine.core.clock import SimulatedClock
from akt_engine.core.config import AktEngineConfig
from akt_engine.storage.database import Database
from akt_engine.storage.models import SystemStateRow
from akt_engine.storage.repositories import EventStore, SystemState, claim_key

pytestmark = pytest.mark.integration


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database.sqlite(tmp_path / "test.db")
    database.migrate()
    yield database  # type: ignore[misc]
    database.close()


def _event(clock: SimulatedClock) -> EventEnvelope:
    payload = SystemStarted(version="0.1.0", config_fingerprint="c" * 64, execution_mode="paper")
    return default_registry().create(payload, source_module="test", clock=clock)


async def test_crash_after_persist_before_dispatch_is_redelivered(
    db: Database, clock: SimulatedClock
) -> None:
    store = EventStore(db)
    env = _event(clock)
    await store.append(env)  # the "previous run" died here, before any handler ran

    bus = EventBus(default_registry(), store)
    received: list[EventEnvelope] = []

    async def handler(e: EventEnvelope) -> None:
        received.append(e)

    bus.subscribe("SystemStarted", handler)
    await bus.replay_pending()

    assert received == [env]
    assert await store.pending() == []
    assert await store.count() == 1  # replay never re-appends


async def test_idempotent_handler_applies_effect_once_under_redelivery(
    db: Database, clock: SimulatedClock
) -> None:
    store = EventStore(db)
    bus = EventBus(default_registry(), store)
    fail_other = True

    async def counting_handler(e: EventEnvelope) -> None:
        def apply(s: Session) -> None:
            if not claim_key(s, f"counter:{e.event_id}", scope="test_handler", at=clock.now()):
                return  # duplicate delivery: effect already committed
            row = s.get(SystemStateRow, "counter")
            if row is None:
                s.add(SystemStateRow(key="counter", value=1, updated_at=clock.now()))
            else:
                row.value = row.value + 1

        await db.write(apply)

    async def other_handler(e: EventEnvelope) -> None:
        if fail_other:
            raise RuntimeError("transient failure keeps the event pending")

    bus.subscribe("SystemStarted", counting_handler)
    bus.subscribe("SystemStarted", other_handler)

    await bus.publish(_event(clock))
    assert len(await store.pending()) == 1
    fail_other = False
    await bus.replay_pending()  # counting_handler sees the event a second time

    assert await SystemState(db).get("counter") == 1
    assert await store.pending() == []


async def test_claim_rolls_back_with_failed_effect(db: Database, clock: SimulatedClock) -> None:
    def failing(s: Session) -> None:
        claim_key(s, "k", scope="test", at=clock.now())
        raise RuntimeError("effect failed")

    with pytest.raises(RuntimeError):
        await db.write(failing)
    assert await db.write(lambda s: claim_key(s, "k", scope="test", at=clock.now())) is True


async def test_backend_start_replays_undispatched_events(
    config: AktEngineConfig, clock: SimulatedClock
) -> None:
    db = Database.sqlite(config.db_path)
    db.migrate()
    orphan = default_registry().create(
        SystemStopped(reason="crashed run", uptime_s=1), source_module="test", clock=clock
    )
    await EventStore(db).append(orphan)
    db.close()

    backend = Backend(config, clock)
    await backend.start()
    try:
        assert await backend.running.events.pending() == []
    finally:
        await backend.stop()
