"""Market data contracts. One Candle format for archive, REST and WebSocket sources."""

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from akt_engine.contracts.events import EventPayload

SourceKind = Literal["archive_monthly", "archive_daily", "rest", "ws"]
IssueKind = Literal["gap", "invalid", "conflict", "correction"]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Candle(_Frozen):
    """A closed bar. Times are epoch milliseconds; open_ms identifies the bar.

    Decimals are canonical (no trailing zeros, no exponent) so identical market data from
    different sources is byte-identical when stored.
    """

    exchange: str
    symbol: str
    timeframe: str
    open_ms: int = Field(ge=0)
    close_ms: int = Field(ge=0)
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    quote_volume: Decimal
    trades: int = Field(ge=0)
    taker_buy_base: Decimal
    taker_buy_quote: Decimal


class Instrument(_Frozen):
    exchange: str
    symbol: str
    base_asset: str
    quote_asset: str
    status: str
    tick_size: Decimal
    step_size: Decimal
    min_notional: Decimal


class SourceRecord(_Frozen):
    """Provenance of one ingested batch (an archive file, a REST page or a WS message)."""

    exchange: str
    symbol: str
    timeframe: str
    kind: SourceKind
    ref: str  # archive URL, or "rest:<start_ms>-<end_ms>", or "ws"
    sha256: str | None = None
    period_start_ms: int
    period_end_ms: int


class UpsertResult(_Frozen):
    inserted: int = 0
    identical: int = 0
    conflicts: int = 0
    invalid: int = 0
    inserted_candles: tuple[Candle, ...] = ()


class Correction(_Frozen):
    """One verified change to stored history. The original is kept in data_quality_issues."""

    action: Literal["replaced", "restored"]
    candle: Candle
    flags: tuple[str, ...]
    source_ref: str
    evidence: dict[str, Any]


class MarketBarClosed(EventPayload):
    EVENT_TYPE = "MarketBarClosed"

    candle: Candle
    source: SourceKind


class MarketDataStale(EventPayload):
    EVENT_TYPE = "MarketDataStale"

    exchange: str
    symbol: str
    timeframe: str
    last_open_ms: int | None
    expected_open_ms: int
