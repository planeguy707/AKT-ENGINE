"""Event envelope and versioned payload registry.

Every event crossing a module boundary is an EventEnvelope whose payload validates against a
registered (event_type, schema_version) payload model. Unknown types are rejected.
"""

from datetime import datetime
from typing import Any, ClassVar
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, field_validator

from akt_engine.core.clock import Clock, ensure_utc
from akt_engine.core.errors import SchemaError
from akt_engine.core.ids import new_id

_TYPE_PATTERN = r"^[A-Z][A-Za-z0-9]+$"
_MODULE_PATTERN = r"^[a-z][a-z0-9_]*$"


class EventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    EVENT_TYPE: ClassVar[str]
    SCHEMA_VERSION: ClassVar[int] = 1


class EventEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    event_id: UUID
    event_type: str = Field(pattern=_TYPE_PATTERN)
    schema_version: int = Field(ge=1)
    occurred_at: AwareDatetime  # when it happened at the source (market/news time)
    observed_at: AwareDatetime  # when AKT Engine received or produced it
    correlation_id: UUID
    causation_id: UUID | None = None
    source_module: str = Field(pattern=_MODULE_PATTERN)
    payload: dict[str, Any]

    @field_validator("occurred_at", "observed_at")
    @classmethod
    def _to_utc(cls, value: datetime) -> datetime:
        return ensure_utc(value)


class EventRegistry:
    def __init__(self) -> None:
        self._types: dict[tuple[str, int], type[EventPayload]] = {}

    def register(self, payload_type: type[EventPayload]) -> type[EventPayload]:
        key = (payload_type.EVENT_TYPE, payload_type.SCHEMA_VERSION)
        if key in self._types:
            raise SchemaError(f"event type already registered: {key}")
        self._types[key] = payload_type
        return payload_type

    def known(self) -> list[tuple[str, int]]:
        return sorted(self._types)

    def validate(self, envelope: EventEnvelope) -> EventPayload:
        key = (envelope.event_type, envelope.schema_version)
        payload_type = self._types.get(key)
        if payload_type is None:
            raise SchemaError(f"unknown event type: {key}")
        try:
            return payload_type.model_validate(envelope.payload)
        except ValidationError as exc:
            raise SchemaError(f"invalid payload for {key}: {exc}") from exc

    def create(
        self,
        payload: EventPayload,
        *,
        source_module: str,
        clock: Clock,
        correlation_id: UUID | None = None,
        causation_id: UUID | None = None,
        occurred_at: datetime | None = None,
    ) -> EventEnvelope:
        key = (payload.EVENT_TYPE, payload.SCHEMA_VERSION)
        if self._types.get(key) is not type(payload):
            raise SchemaError(f"payload type not registered: {key}")
        observed = clock.now()
        event_id = new_id()
        return EventEnvelope(
            event_id=event_id,
            event_type=payload.EVENT_TYPE,
            schema_version=payload.SCHEMA_VERSION,
            occurred_at=occurred_at or observed,
            observed_at=observed,
            correlation_id=correlation_id or event_id,
            causation_id=causation_id,
            source_module=source_module,
            payload=payload.model_dump(mode="json"),
        )
