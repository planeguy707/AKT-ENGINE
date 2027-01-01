from uuid import UUID

import pytest

from akt_engine.bus import EventBus
from akt_engine.contracts.catalog import default_registry
from akt_engine.contracts.events import EventEnvelope, EventPayload, EventRegistry
from akt_engine.contracts.system import SystemStarted, SystemStopped
from akt_engine.core.clock import SimulatedClock
from akt_engine.core.errors import SchemaError

FINGERPRINT = "a" * 64


def _started(registry: EventRegistry, clock: SimulatedClock) -> EventEnvelope:
    payload = SystemStarted(version="0.1.0", config_fingerprint=FINGERPRINT, execution_mode="paper")
    return registry.create(payload, source_module="test", clock=clock)


class ListSink:
    def __init__(self) -> None:
        self.events: list[EventEnvelope] = []
        self.dispatched: set[UUID] = set()
        self.attempts: dict[UUID, int] = {}
        self.dead: set[UUID] = set()

    async def append(self, envelope: EventEnvelope) -> None:
        self.events.append(envelope)

    async def mark_dispatched(self, event_id: UUID) -> None:
        self.dispatched.add(event_id)

    async def record_attempt(self, event_id: UUID, *, max_attempts: int) -> tuple[int, bool]:
        self.attempts[event_id] = self.attempts.get(event_id, 0) + 1
        dead = self.attempts[event_id] >= max_attempts
        if dead:
            self.dead.add(event_id)
            self.dispatched.add(event_id)
        return self.attempts[event_id], dead

    async def pending(self) -> list[EventEnvelope]:
        return [
            e
            for e in self.events
            if e.event_id not in self.dispatched and e.event_id not in self.dead
        ]


def test_envelope_fields(clock: SimulatedClock) -> None:
    env = _started(default_registry(), clock)
    assert env.event_type == "SystemStarted"
    assert env.schema_version == 1
    assert env.observed_at == clock.now()
    assert env.correlation_id == env.event_id  # roots its own correlation chain


def test_registry_rejects_duplicates_and_unregistered(clock: SimulatedClock) -> None:
    registry = EventRegistry()
    registry.register(SystemStarted)
    with pytest.raises(SchemaError, match="already registered"):
        registry.register(SystemStarted)

    class Rogue(EventPayload):
        EVENT_TYPE = "Rogue"

    with pytest.raises(SchemaError, match="not registered"):
        registry.create(Rogue(), source_module="test", clock=clock)


def test_registry_rejects_tampered_payload(clock: SimulatedClock) -> None:
    registry = default_registry()
    env = _started(registry, clock)
    tampered = env.model_copy(update={"payload": {**env.payload, "execution_mode": "live"}})
    with pytest.raises(SchemaError, match="invalid payload"):
        registry.validate(tampered)
    unknown = env.model_copy(update={"event_type": "OrderPlaced"})
    with pytest.raises(SchemaError, match="unknown event type"):
        registry.validate(unknown)


def test_envelope_rejects_extra_fields_and_naive_times(clock: SimulatedClock) -> None:
    data = _started(default_registry(), clock).model_dump()
    with pytest.raises(ValueError):
        EventEnvelope.model_validate({**data, "approved": True})
    with pytest.raises(ValueError):
        EventEnvelope.model_validate({**data, "observed_at": "2026-01-01T00:00:00"})


async def test_bus_persists_before_dispatch_and_isolates_failures(clock: SimulatedClock) -> None:
    registry = default_registry()
    sink = ListSink()
    bus = EventBus(registry, sink)
    seen: list[str] = []

    async def good(env: EventEnvelope) -> None:
        assert env in sink.events  # already persisted when handlers run
        seen.append("good")

    async def bad(env: EventEnvelope) -> None:
        raise RuntimeError("boom")

    bus.subscribe("SystemStarted", bad)
    bus.subscribe("SystemStarted", good)
    result = await bus.publish(_started(registry, clock))

    assert seen == ["good"]
    assert result.delivered == 1
    assert len(result.failed_handlers) == 1 and "bad" in result.failed_handlers[0]
    assert len(sink.events) == 1


async def test_bus_rejects_invalid_events_without_persisting(clock: SimulatedClock) -> None:
    registry = default_registry()
    sink = ListSink()
    bus = EventBus(registry, sink)
    env = registry.create(SystemStopped(reason="x", uptime_s=1), source_module="t", clock=clock)
    with pytest.raises(SchemaError):
        await bus.publish(env.model_copy(update={"payload": {"reason": "x", "uptime_s": -1}}))
    assert sink.events == []


async def test_event_marked_dispatched_only_when_all_handlers_succeed(
    clock: SimulatedClock,
) -> None:
    registry = default_registry()
    sink = ListSink()
    bus = EventBus(registry, sink)
    fail = True

    async def flaky(env: EventEnvelope) -> None:
        if fail:
            raise RuntimeError("transient")

    bus.subscribe("SystemStarted", flaky)
    env = _started(registry, clock)
    await bus.publish(env)
    assert await sink.pending() == [env]  # stays pending for replay

    fail = False
    [result] = await bus.replay_pending()
    assert result.failed_handlers == []
    assert await sink.pending() == []
    assert await bus.replay_pending() == []  # nothing delivered twice after success


async def test_replay_preserves_publication_order(clock: SimulatedClock) -> None:
    registry = default_registry()
    sink = ListSink()
    first, second = _started(registry, clock), _started(registry, clock)
    sink.events = [first, second]  # persisted by a run that crashed before dispatch
    bus = EventBus(registry, sink)
    seen: list[UUID] = []

    async def record(env: EventEnvelope) -> None:
        seen.append(env.event_id)

    bus.subscribe("SystemStarted", record)
    await bus.replay_pending()
    assert seen == [first.event_id, second.event_id]


async def test_dead_letter_after_max_attempts(clock: SimulatedClock) -> None:
    registry = default_registry()
    sink = ListSink()
    bus = EventBus(registry, sink, max_attempts=3)

    async def always_fail(env: EventEnvelope) -> None:
        raise RuntimeError("permanent")

    bus.subscribe("SystemStarted", always_fail)
    env = _started(registry, clock)
    first = await bus.publish(env)
    assert first.attempts == 1 and not first.dead_lettered
    second = (await bus.replay_pending())[0]
    assert second.attempts == 2 and not second.dead_lettered
    third = (await bus.replay_pending())[0]
    assert third.attempts == 3 and third.dead_lettered
    assert await sink.pending() == []
    assert env.event_id in sink.dead
    assert await bus.replay_pending() == []


async def test_handlers_get_isolated_copies(clock: SimulatedClock) -> None:
    registry = default_registry()
    bus = EventBus(registry, None)
    seen: list[str] = []

    async def vandal(env: EventEnvelope) -> None:
        env.payload["version"] = "tampered"

    async def reader(env: EventEnvelope) -> None:
        seen.append(env.payload["version"])

    bus.subscribe("SystemStarted", vandal)
    bus.subscribe("SystemStarted", reader)
    env = _started(registry, clock)
    await bus.publish(env)
    assert seen == ["0.1.0"]
    assert env.payload["version"] == "0.1.0"


def test_subscribe_to_unknown_type_fails() -> None:
    with pytest.raises(ValueError):
        EventBus(default_registry(), None).subscribe("NotAnEvent", lambda e: None)  # type: ignore[arg-type,return-value]
