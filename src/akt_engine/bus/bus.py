"""In-process asynchronous event bus with at-least-once delivery.

publish() validates the envelope, persists it to the sink, dispatches it to handlers, and marks
it dispatched only if every handler succeeded. Events left undispatched (crash mid-delivery or
a failed handler) are re-delivered by replay_pending() at the next startup, in publication order.
Handlers must therefore be idempotent: guard effects with akt_engine.storage.repositories.claim_key
in the same transaction. One failing handler never prevents delivery to the others, and each
handler receives its own copy so it cannot alter what the others see.

After max_attempts failed deliveries the event is dead-lettered (parked) and no longer replayed.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from akt_engine.contracts.events import EventEnvelope, EventRegistry

log = logging.getLogger(__name__)

Handler = Callable[[EventEnvelope], Awaitable[None]]
DEFAULT_MAX_ATTEMPTS = 5


class EventSink(Protocol):
    async def append(self, envelope: EventEnvelope) -> None: ...
    async def mark_dispatched(self, event_id: UUID) -> None: ...
    async def pending(self) -> list[EventEnvelope]: ...
    async def record_attempt(self, event_id: UUID, *, max_attempts: int) -> tuple[int, bool]: ...


@dataclass(frozen=True)
class PublishResult:
    event_id: str
    delivered: int
    failed_handlers: list[str] = field(default_factory=list)
    dead_lettered: bool = False
    attempts: int = 0


class EventBus:
    def __init__(
        self,
        registry: EventRegistry,
        sink: EventSink | None,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    ) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self._registry = registry
        self._sink = sink
        self._max_attempts = max_attempts
        self._handlers: dict[str, list[Handler]] = defaultdict(list)

    def subscribe(self, event_type: str, handler: Handler) -> None:
        if event_type not in {name for name, _ in self._registry.known()}:
            raise ValueError(f"cannot subscribe to unknown event type: {event_type}")
        self._handlers[event_type].append(handler)

    async def publish(self, envelope: EventEnvelope) -> PublishResult:
        self._registry.validate(envelope)
        if self._sink is not None:
            await self._sink.append(envelope)
        return await self._dispatch(envelope)

    async def replay_pending(self) -> list[PublishResult]:
        """Re-deliver persisted but undispatched events. Call once at startup, before new
        events are published.
        """
        if self._sink is None:
            return []
        results = []
        for envelope in await self._sink.pending():
            self._registry.validate(envelope)
            results.append(await self._dispatch(envelope))
        return results

    async def _dispatch(self, envelope: EventEnvelope) -> PublishResult:
        handlers = list(self._handlers.get(envelope.event_type, []))
        results = await asyncio.gather(
            *(h(envelope.model_copy(deep=True)) for h in handlers), return_exceptions=True
        )
        failed: list[str] = []
        for handler, result in zip(handlers, results, strict=True):
            if isinstance(result, BaseException):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                name = getattr(handler, "__qualname__", repr(handler))
                failed.append(name)
                log.error(
                    "event handler failed",
                    exc_info=result,
                    extra={"fields": {"event_id": str(envelope.event_id), "handler": name}},
                )
        attempts = 0
        dead = False
        if not failed:
            if self._sink is not None:
                await self._sink.mark_dispatched(envelope.event_id)
        elif self._sink is not None:
            attempts, dead = await self._sink.record_attempt(
                envelope.event_id, max_attempts=self._max_attempts
            )
            if dead:
                log.error(
                    "event dead-lettered after repeated handler failures",
                    extra={
                        "fields": {
                            "event_id": str(envelope.event_id),
                            "attempts": attempts,
                            "handlers": failed,
                        }
                    },
                )
        return PublishResult(
            str(envelope.event_id),
            len(handlers) - len(failed),
            failed,
            dead_lettered=dead,
            attempts=attempts,
        )
