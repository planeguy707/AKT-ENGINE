from typing import Literal

from pydantic import Field

from akt_engine.contracts.events import EventPayload


class SystemStarted(EventPayload):
    EVENT_TYPE = "SystemStarted"

    version: str
    config_fingerprint: str = Field(min_length=64, max_length=64)
    execution_mode: Literal["paper"]


class SystemStopped(EventPayload):
    EVENT_TYPE = "SystemStopped"

    reason: str = Field(max_length=200)
    uptime_s: float = Field(ge=0)
