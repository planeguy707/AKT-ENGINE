"""Parse every source into the one Candle format, validate it, and find gaps.

Archive CSV rows and REST kline arrays share a 12-column layout; WebSocket kline messages use
named fields. All three end up as identical Candle objects for the same bar.
"""

import csv
import io
import itertools
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from akt_engine.contracts.market import Candle
from akt_engine.core.ids import timeframe_ms
from akt_engine.core.money import canonical_decimal

# Spot archive files switched to microseconds on 2025-01-01. Millisecond timestamps stay below
# 1e14 until the year 5138; microsecond timestamps since 1973 are above it.
_MICROS_THRESHOLD = 10**14

CLOSE_TIME_PROBLEM = "close time != open time + interval - 1 ms"

Invalid = tuple[object, list[str]]


def to_ms(timestamp: int) -> int:
    return timestamp // 1000 if timestamp >= _MICROS_THRESHOLD else timestamp


def _candle(
    exchange: str, symbol: str, timeframe: str, open_ts: Any, close_ts: Any, **values: Any
) -> Candle:
    decimals = {k: canonical_decimal(str(v)) for k, v in values.items() if k != "trades"}
    return Candle(
        exchange=exchange,
        symbol=symbol,
        timeframe=timeframe,
        open_ms=to_ms(int(open_ts)),
        close_ms=to_ms(int(close_ts)),
        trades=int(values["trades"]),
        **decimals,
    )


def parse_kline_row(row: Sequence[Any], exchange: str, symbol: str, timeframe: str) -> Candle:
    """Archive CSV row or REST /api/v3/klines array."""
    if len(row) < 11:
        raise ValueError(f"kline row has {len(row)} fields, expected 12")
    return _candle(
        exchange,
        symbol,
        timeframe,
        row[0],
        row[6],
        open=row[1],
        high=row[2],
        low=row[3],
        close=row[4],
        volume=row[5],
        quote_volume=row[7],
        trades=row[8],
        taker_buy_base=row[9],
        taker_buy_quote=row[10],
    )


def parse_ws_kline(message: dict[str, Any], exchange: str) -> tuple[Candle, bool]:
    """Combined-stream kline message. Returns (candle, is_closed)."""
    data = message.get("data", message)
    k = data["k"]
    candle = _candle(
        exchange,
        k["s"],
        k["i"],
        k["t"],
        k["T"],
        open=k["o"],
        high=k["h"],
        low=k["l"],
        close=k["c"],
        volume=k["v"],
        quote_volume=k["q"],
        trades=k["n"],
        taker_buy_base=k["V"],
        taker_buy_quote=k["Q"],
    )
    return candle, bool(k["x"])


def validate_candle(c: Candle) -> list[str]:
    problems: list[str] = []
    step = timeframe_ms(c.timeframe)
    if step is not None:
        if c.open_ms % step:
            problems.append("open time not aligned to timeframe")
        if c.close_ms != c.open_ms + step - 1:
            problems.append(CLOSE_TIME_PROBLEM)
    if min(c.open, c.high, c.low, c.close) <= 0:
        problems.append("non-positive price")
    if c.high < max(c.open, c.close, c.low) or c.low > min(c.open, c.close, c.high):
        problems.append("OHLC inconsistent")
    if min(c.volume, c.quote_volume, c.taker_buy_base, c.taker_buy_quote) < 0:
        problems.append("negative volume")
    if c.taker_buy_base > c.volume or c.taker_buy_quote > c.quote_volume:
        problems.append("taker volume exceeds total volume")
    return problems


def parse_rows(
    rows: Iterable[Sequence[Any]], exchange: str, symbol: str, timeframe: str
) -> tuple[list[Candle], list[Invalid]]:
    candles: list[Candle] = []
    invalid: list[Invalid] = []
    for row in rows:
        if not row or not str(row[0]).strip().isdigit():
            continue  # header or blank line
        try:
            candle = parse_kline_row(row, exchange, symbol, timeframe)
        except (ValueError, InvalidOperation, ValidationError, TypeError) as exc:
            invalid.append((list(row), [f"unparseable: {exc}"]))
            continue
        problems = validate_candle(candle)
        if problems:
            invalid.append((candle.model_dump(mode="json"), problems))
        else:
            candles.append(candle)
    return candles, invalid


def archive_rows(data: bytes) -> Iterator[list[str]]:
    """Raw CSV rows of a single-file archive, streamed because trade files are large."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = [n for n in archive.namelist() if n.endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"expected exactly one CSV in archive, found {names}")
        with archive.open(names[0]) as raw:
            yield from csv.reader(io.TextIOWrapper(raw, encoding="utf-8", newline=""))


def parse_archive_zip(
    data: bytes, exchange: str, symbol: str, timeframe: str
) -> tuple[list[Candle], list[Invalid]]:
    return parse_rows(archive_rows(data), exchange, symbol, timeframe)


def find_gaps(open_times: Sequence[int], step_ms: int) -> list[tuple[int, int]]:
    """Missing bars between the first and last present bar, as (first_missing, last_missing)."""
    gaps: list[tuple[int, int]] = []
    for prev, cur in itertools.pairwise(open_times):
        if cur - prev > step_ms:
            gaps.append((prev + step_ms, cur - step_ms))
    return gaps


def candle_values(c: Candle) -> tuple[Decimal | int, ...]:
    """Comparable market values (identity fields excluded)."""
    return (
        c.close_ms,
        c.open,
        c.high,
        c.low,
        c.close,
        c.volume,
        c.quote_volume,
        c.trades,
        c.taker_buy_base,
        c.taker_buy_quote,
    )
