from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from akt_engine.contracts.events import EventEnvelope
from akt_engine.storage.database import Database
from akt_engine.storage.models import AuditLogRow, EventLogRow, IdempotencyKeyRow, SystemStateRow


def _to_envelope(row: EventLogRow) -> EventEnvelope:
    return EventEnvelope(
        event_id=row.event_id,
        event_type=row.event_type,
        schema_version=row.schema_version,
        occurred_at=row.occurred_at,
        observed_at=row.observed_at,
        correlation_id=row.correlation_id,
        causation_id=row.causation_id,
        source_module=row.source_module,
        payload=row.payload,
    )


class EventStore:
    """Implements akt_engine.bus.EventSink. Append-only; only dispatch flags are updated."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def append(self, envelope: EventEnvelope) -> None:
        row = EventLogRow(
            event_id=envelope.event_id,
            event_type=envelope.event_type,
            schema_version=envelope.schema_version,
            occurred_at=envelope.occurred_at,
            observed_at=envelope.observed_at,
            correlation_id=envelope.correlation_id,
            causation_id=envelope.causation_id,
            source_module=envelope.source_module,
            payload=envelope.payload,
        )
        await self._db.write(lambda s: s.add(row))

    async def mark_dispatched(self, event_id: UUID) -> None:
        await self._db.write(
            lambda s: s.execute(
                update(EventLogRow).where(EventLogRow.event_id == event_id).values(dispatched=True)
            )
        )

    async def record_attempt(self, event_id: UUID, *, max_attempts: int) -> tuple[int, bool]:
        """Increment dispatch_attempts. Returns (attempts, dead_lettered). Parks the event when
        attempts reach max_attempts so an always-failing handler stops being retried forever."""

        def write(s: Session) -> tuple[int, bool]:
            row = s.execute(
                select(EventLogRow).where(EventLogRow.event_id == event_id)
            ).scalar_one()
            row.dispatch_attempts += 1
            if row.dispatch_attempts >= max_attempts:
                row.dead_lettered = True
                row.dispatched = True
            return row.dispatch_attempts, row.dead_lettered

        return await self._db.write(write)

    async def pending(self) -> list[EventEnvelope]:
        def query(s: Session) -> list[EventEnvelope]:
            stmt = select(EventLogRow).where(
                EventLogRow.dispatched.is_(False), EventLogRow.dead_lettered.is_(False)
            )
            return [_to_envelope(row) for row in s.scalars(stmt.order_by(EventLogRow.seq))]

        return await self._db.read(query)

    async def count(self) -> int:
        return await self._db.read(
            lambda s: s.execute(select(func.count()).select_from(EventLogRow)).scalar_one()
        )

    async def list(
        self, *, correlation_id: UUID | None = None, limit: int = 1000
    ) -> list[EventEnvelope]:
        def query(s: Session) -> list[EventEnvelope]:
            stmt = select(EventLogRow).order_by(EventLogRow.seq).limit(limit)
            if correlation_id is not None:
                stmt = stmt.where(EventLogRow.correlation_id == correlation_id)
            return [_to_envelope(row) for row in s.scalars(stmt)]

        return await self._db.read(query)


class AuditLog:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def record(
        self,
        *,
        at: datetime,
        actor: str,
        action: str,
        details: dict[str, Any],
        correlation_id: UUID | None = None,
    ) -> None:
        row = AuditLogRow(
            recorded_at=at,
            actor=actor,
            action=action,
            details=details,
            correlation_id=correlation_id,
        )
        await self._db.write(lambda s: s.add(row))


class SystemState:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def get(self, key: str) -> Any | None:
        def query(s: Session) -> Any | None:
            row = s.get(SystemStateRow, key)
            return None if row is None else row.value

        return await self._db.read(query)

    async def set(self, key: str, value: Any, *, at: datetime) -> None:
        def upsert(s: Session) -> None:
            row = s.get(SystemStateRow, key)
            if row is None:
                s.add(SystemStateRow(key=key, value=value, updated_at=at))
            else:
                row.value = value
                row.updated_at = at

        await self._db.write(upsert)


def claim_key(session: Session, key: str, *, scope: str, at: datetime) -> bool:
    """True exactly once per key. Call inside the same Database.write as the effect it guards,
    so the claim and the effect commit or roll back together. Check-then-insert is safe because
    of the single writer; the primary key still rejects duplicates if that is ever broken."""
    if session.get(IdempotencyKeyRow, key) is not None:
        return False
    session.add(IdempotencyKeyRow(key=key, scope=scope, created_at=at))
    session.flush()
    return True


class IdempotencyKeys:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def claim(self, key: str, *, scope: str, at: datetime) -> bool:
        return await self._db.write(lambda s: claim_key(s, key, scope=scope, at=at))
