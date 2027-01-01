"""Identifier helpers. Deterministic IDs make duplicate signals impossible by construction.

Deterministic IDs are UUIDv5 over a canonical JSON encoding of (kind, fields). JSON with sorted
keys is injective, so two different field sets can never encode to the same name. Fields are
validated to one canonical form, so a retry of the same logical signal always yields the same ID.
"""

import json
import re
import uuid

# Fixed namespace for all AKT Engine deterministic IDs. Changing it changes every derived ID.
AKT_ENGINE_NAMESPACE = uuid.UUID("6f1c2a52-3c1e-4b8e-9d0a-5e0b7c4d2f11")

ID_PATTERN = r"^[a-z0-9][a-z0-9_]*$"
SEMVER_PATTERN = r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$"
_EXCHANGE = re.compile(r"^[a-z][a-z0-9_]*$")
_SYMBOL = re.compile(r"^[A-Z0-9]{2,30}$")
# Binance-style intervals. Case matters: 1m is one minute, 1M is one month.
_TIMEFRAME = re.compile(r"^([1-9][0-9]*)([smhdwM])$")
_FIXED_UNIT_MS = {"s": 1_000, "m": 60_000, "h": 3_600_000, "d": 86_400_000}


def new_id() -> uuid.UUID:
    return uuid.uuid4()


def deterministic_id(kind: str, /, **fields: str | int) -> uuid.UUID:
    if not kind:
        raise ValueError("kind is required")
    for key, value in fields.items():
        if isinstance(value, bool) or not isinstance(value, str | int):
            raise TypeError(f"id field {key!r} must be str or int, got {type(value).__name__}")
        if value == "":
            raise ValueError(f"id field {key!r} is empty")
    name = json.dumps([kind, fields], sort_keys=True, separators=(",", ":"))
    return uuid.uuid5(AKT_ENGINE_NAMESPACE, name)


def _require(pattern: re.Pattern[str] | str, value: str, what: str) -> str:
    if not re.fullmatch(pattern, value):
        raise ValueError(f"invalid {what}: {value!r}")
    return value


def timeframe_ms(timeframe: str) -> int | None:
    """Length of a fixed-length timeframe in ms; None for calendar-aligned weeks and months."""
    match = _TIMEFRAME.fullmatch(timeframe)
    if match is None:
        raise ValueError(f"invalid timeframe: {timeframe!r}")
    unit_ms = _FIXED_UNIT_MS.get(match.group(2))
    return None if unit_ms is None else int(match.group(1)) * unit_ms


def signal_id(
    *,
    exchange: str,
    symbol: str,
    timeframe: str,
    strategy_id: str,
    strategy_version: str,
    bar_open_ms: int,
) -> uuid.UUID:
    """Identity of one logical signal: one strategy version on one bar of one market.

    Portfolio-independent: several simulated portfolios may act on the same signal; each gets
    its own opportunity_id. The bar is identified by its open time (Binance close times end in
    ...999 ms and are easy to confuse).
    """
    exchange = _require(_EXCHANGE, exchange.lower(), "exchange")
    symbol = _require(_SYMBOL, symbol.upper(), "symbol")
    step = timeframe_ms(timeframe)
    _require(ID_PATTERN, strategy_id, "strategy_id")
    _require(SEMVER_PATTERN, strategy_version, "strategy_version")
    if isinstance(bar_open_ms, bool) or not isinstance(bar_open_ms, int) or bar_open_ms < 0:
        raise ValueError(f"invalid bar_open_ms: {bar_open_ms!r}")
    if step is not None and bar_open_ms % step:
        raise ValueError(f"bar_open_ms {bar_open_ms} is not aligned to timeframe {timeframe}")
    return deterministic_id(
        "signal",
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        bar_open_ms=bar_open_ms,
    )


def opportunity_id(signal: uuid.UUID, portfolio_id: str) -> uuid.UUID:
    """One portfolio's handling of one signal (e.g. 'main' and 'math_only' differ)."""
    _require(ID_PATTERN, portfolio_id, "portfolio_id")
    return deterministic_id("opportunity", signal=str(signal), portfolio=portfolio_id)
