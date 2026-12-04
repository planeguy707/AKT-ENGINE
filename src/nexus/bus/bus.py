"""In-process asynchronous event bus with at-least-once delivery.

publish() validates the envelope, persists it to the sink, dispatches it to handlers, and marks
it dispatched only if every handler succeeded. Events left undispatched (crash mid-delivery or
a failed handler) are re-delivered by replay_pending() at the next startup, in publication order.
Handlers must therefore be idempotent: guard effects with nexus.storage.repositories.claim_key
in the same transaction. One failing handler never prevents delivery to the others, and each
handler receives its own copy so it cannot alter what the others see.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from nexus.contracts.events import EventEnvelope, EventRegistry

log = logging.getLogger(__name__)

Handler = Callable[[EventEnvelope], Awaitable[None]]


class EventSink(Protocol):
    async def append(self, envelope: EventEnvelope) -> None: ...
    async def mark_dispatched(self, event_id: UUID) -> None: ...
    async def pending(self) -> list[EventEnvelope]: ...


@dataclass(frozen=True)
class PublishResult:
    event_id: str
    delivered: int
    failed_handlers: list[str] = field(default_factory=list)


class EventBus:
    def __init__(self, registry: EventRegistry, sink: EventSink | None) -> None:
        self._registry = registry
        self._sink = sink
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

        shortcut: no attempt counter or dead-letter state; an always-failing handler is retried
        on every restart. Add both when the first business handler exists (Phase 2).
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
        if not failed and self._sink is not None:
            await self._sink.mark_dispatched(envelope.event_id)
        return PublishResult(str(envelope.event_id), len(handlers) - len(failed), failed)
