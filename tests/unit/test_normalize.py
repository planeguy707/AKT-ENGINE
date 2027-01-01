import io
import zipfile
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from akt_engine.contracts.market import Candle
from akt_engine.market_data.normalize import (
    find_gaps,
    parse_archive_zip,
    parse_kline_row,
    parse_ws_kline,
    to_ms,
    validate_candle,
)

BASE = {
    "exchange": "binance",
    "symbol": "BTCUSDT",
    "timeframe": "1h",
    "open_ms": 1_700_006_400_000,
    "close_ms": 1_700_009_999_999,
    "open": Decimal("100"),
    "high": Decimal("110"),
    "low": Decimal("90"),
    "close": Decimal("105"),
    "volume": Decimal("10"),
    "quote_volume": Decimal("1000"),
    "trades": 5,
    "taker_buy_base": Decimal("4"),
    "taker_buy_quote": Decimal("400"),
}


def test_to_ms_detects_microseconds_from_digit_length() -> None:
    assert to_ms(1_733_011_200_000) == 1_733_011_200_000  # 2024-12 ms
    assert to_ms(1_735_689_600_000_000) == 1_735_689_600_000  # 2025-01 µs


def test_parse_rest_and_archive_row() -> None:
    row = [
        "1700006400000",
        "100.00000000",
        "110",
        "90",
        "105.00",
        "10",
        "1700009999999",
        "1000",
        "5",
        "4",
        "400",
        "0",
    ]
    c = parse_kline_row(row, "binance", "BTCUSDT", "1h")
    assert c.open == Decimal("100") and c.close == Decimal("105")
    assert validate_candle(c) == []


def test_parse_ws_only_returns_closed_flag() -> None:
    msg = {
        "stream": "btcusdt@kline_1h",
        "data": {
            "k": {
                "t": 1_700_006_400_000,
                "T": 1_700_009_999_999,
                "s": "BTCUSDT",
                "i": "1h",
                "o": "100",
                "h": "110",
                "l": "90",
                "c": "105",
                "v": "10",
                "q": "1000",
                "n": 5,
                "V": "4",
                "Q": "400",
                "x": False,
            }
        },
    }
    candle, closed = parse_ws_kline(msg, "binance")
    assert not closed and candle.symbol == "BTCUSDT"
    msg["data"]["k"]["x"] = True
    _, closed = parse_ws_kline(msg, "binance")
    assert closed


@pytest.mark.parametrize(
    ("patch", "problem"),
    [
        ({"high": Decimal("80")}, "OHLC inconsistent"),
        ({"volume": Decimal("-1")}, "negative volume"),
        ({"open_ms": 1_700_006_400_001}, "open time not aligned"),
        ({"close_ms": 1_700_006_400_000}, "close time"),
        ({"taker_buy_base": Decimal("11")}, "taker volume"),
        ({"open": Decimal("0")}, "non-positive"),
    ],
)
def test_validate_candle_flags_problems(patch: dict, problem: str) -> None:
    c = Candle(**{**BASE, **patch})
    assert any(problem in p for p in validate_candle(c))


def test_find_gaps_never_fills() -> None:
    step = 3_600_000
    opens = [0, step, 3 * step]
    assert find_gaps(opens, step) == [(2 * step, 2 * step)]


def test_parse_archive_zip_normalises_microseconds() -> None:
    csv = (
        "1735689600000000,4.15,4.16,4.14,4.155,10,1735693199999999,40,2,5,20,0\n"
        "1735693200000000,4.155,4.17,4.15,4.16,8,1735696799999999,33,1,3,12,0\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("BTCUSDT-1h-2025-01.csv", csv)
    candles, invalid = parse_archive_zip(buf.getvalue(), "binance", "BTCUSDT", "1h")
    assert invalid == []
    assert candles[0].open_ms == 1_735_689_600_000
    assert candles[0].close_ms == 1_735_693_199_999


@given(st.integers(min_value=0, max_value=100))
def test_gap_finder_properties(n: int) -> None:
    step = 3_600_000
    opens = [i * step for i in range(n)]
    assert find_gaps(opens, step) == []
    if n >= 2:
        broken = opens[:1] + opens[2:]
        gaps = find_gaps(broken, step)
        if n > 2:
            assert gaps == [(step, step)]
