"""Response contracts of the local backend API. Shared with the desktop GUI."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict


class HealthReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["ok", "degraded"]
    version: str
    execution_mode: Literal["paper"]
    started_at: AwareDatetime
    uptime_s: float
    database: Literal["ok", "error"]
    last_heartbeat_at: AwareDatetime | None
