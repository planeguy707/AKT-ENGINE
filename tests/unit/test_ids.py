from typing import Any

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from akt_engine.core.ids import (
    ID_PATTERN,
    deterministic_id,
    opportunity_id,
    signal_id,
    timeframe_ms,
)

DAY_MS = 86_400_000
BASE: dict[str, Any] = {
    "exchange": "binance",
    "symbol": "BTCUSDT",
    "timeframe": "1h",
    "strategy_id": "ma_cross",
    "strategy_version": "1.0.0",
    "bar_open_ms": 1_700_006_400_000,  # aligned to 1h and 4h
}


def test_pinned_value_is_stable() -> None:
    # Changing this value means every stored signal ID changes. Do not update casually.
    assert str(signal_id(**BASE)) == "24eea1f3-0955-51de-9e97-99e775bb1a29"


def test_retry_of_same_logical_signal_is_idempotent() -> None:
    retry = {**BASE, "exchange": "BINANCE", "symbol": "btcusdt"}  # normalised forms
    assert signal_id(**BASE) == signal_id(**retry)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("exchange", "kraken"),
        ("symbol", "BTCEUR"),
        ("timeframe", "4h"),
        ("strategy_id", "donchian"),
        ("strategy_version", "1.0.1"),
        ("bar_open_ms", 1_700_010_000_000),
    ],
)
def test_every_identity_field_changes_the_id(field: str, value: Any) -> None:
    other = {**BASE, field: value}
    assert signal_id(**BASE) != signal_id(**other)


def test_minute_and_month_are_different_timeframes() -> None:
    assert timeframe_ms("1m") == 60_000
    assert timeframe_ms("1M") is None
    a = signal_id(**{**BASE, "timeframe": "1m"})
    b = signal_id(**{**BASE, "timeframe": "1M"})
    assert a != b


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("timeframe", "1H"),
        ("timeframe", "0h"),
        ("timeframe", "60"),
        ("strategy_version", "1.0"),
        ("strategy_version", "01.0.0"),
        ("strategy_id", "ma|cross"),
        ("strategy_id", "Ma_Cross"),
        ("symbol", "BTC/USDT"),
        ("exchange", "bin ance"),
        ("bar_open_ms", -1),
        ("bar_open_ms", True),
        ("bar_open_ms", 1_700_002_800_001),  # not aligned to 1h
        ("bar_open_ms", 1_700_006_399_999),  # a Binance-style close time
    ],
)
def test_non_canonical_inputs_are_rejected(field: str, value: Any) -> None:
    with pytest.raises(ValueError):
        signal_id(**{**BASE, field: value})


signal_fields = st.fixed_dictionaries(
    {
        "exchange": st.sampled_from(["binance", "kraken", "coinbase"]),
        "symbol": st.sampled_from(["BTCUSDT", "ETHUSDT", "BTCEUR", "XRPUSDT", "SOLUSDT"]),
        "timeframe": st.sampled_from(["1m", "15m", "1h", "4h", "1d", "1w", "1M"]),
        "strategy_id": st.from_regex(ID_PATTERN, fullmatch=True).filter(lambda s: len(s) < 20),
        "strategy_version": st.sampled_from(["1.0.0", "1.0.1", "1.1.0", "10.0.0", "0.10.0"]),
        "bar_open_ms": st.integers(0, 30_000).map(lambda i: i * DAY_MS),
    }
)


@given(signal_fields, signal_fields)
def test_distinct_signals_never_share_an_id(a: dict[str, Any], b: dict[str, Any]) -> None:
    assume(a != b)
    assert signal_id(**a) != signal_id(**b)


@given(signal_fields)
def test_same_signal_always_same_id(a: dict[str, Any]) -> None:
    assert signal_id(**a) == signal_id(**dict(a))


def test_opportunity_id_separates_portfolios() -> None:
    sig = signal_id(**BASE)
    assert opportunity_id(sig, "main") == opportunity_id(sig, "main")
    assert opportunity_id(sig, "main") != opportunity_id(sig, "math_only")
    assert opportunity_id(sig, "main") != sig
    with pytest.raises(ValueError):
        opportunity_id(sig, "Main Portfolio")


def test_deterministic_id_encoding_is_injective() -> None:
    # Old '|'-joined encodings collided on values like these; JSON encoding cannot.
    assert deterministic_id("k", a="x|y", b="z") != deterministic_id("k", a="x", b="y|z")
    assert deterministic_id("k", a=1) != deterministic_id("k", a="1")
    assert deterministic_id("k", kind="x") != deterministic_id("x")
    with pytest.raises(TypeError):
        deterministic_id("k", a=True)
    with pytest.raises(ValueError):
        deterministic_id("k", a="")
