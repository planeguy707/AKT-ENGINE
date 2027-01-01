"""Response contracts of the local backend API. Shared with the desktop GUI."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class MarketDataHealth(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool
    stream_connected: bool
    clock_skew_ms: int | None
    skew_ok: bool
    stale_symbols: list[str] = Field(default_factory=list)


class HealthReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["ok", "degraded"]
    version: str
    execution_mode: Literal["paper"]
    started_at: AwareDatetime
    uptime_s: float
    database: Literal["ok", "error"]
    last_heartbeat_at: AwareDatetime | None
    market_data: MarketDataHealth | None = None
