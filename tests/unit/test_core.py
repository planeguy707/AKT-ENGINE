import json
import logging
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from akt_engine.core.clock import SimulatedClock, SystemClock, from_epoch_ms, to_epoch_ms
from akt_engine.core.logging import JsonFormatter, bind_correlation, register_secret
from akt_engine.core.money import quantize_down, round_eur, to_decimal

# --- clock -------------------------------------------------------------------------------


def test_system_clock_is_utc_aware() -> None:
    assert SystemClock().now().tzinfo is UTC


def test_simulated_clock_rejects_naive_and_backwards(clock: SimulatedClock) -> None:
    with pytest.raises(ValueError, match="naive"):
        SimulatedClock(datetime(2026, 1, 1))  # noqa: DTZ001
    with pytest.raises(ValueError, match="backwards"):
        clock.set(clock.now() - timedelta(seconds=1))
    with pytest.raises(ValueError, match="backwards"):
        clock.advance(timedelta(seconds=-1))
    clock.advance(timedelta(hours=1))
    assert clock.now() == datetime(2026, 1, 1, 1, tzinfo=UTC)


def test_simulated_clock_normalises_offsets_to_utc() -> None:
    cet = timezone(timedelta(hours=1))
    assert SimulatedClock(datetime(2026, 1, 1, 1, tzinfo=cet)).now() == datetime(
        2026, 1, 1, tzinfo=UTC
    )


@given(st.integers(min_value=0, max_value=4_102_444_800_000))
def test_epoch_ms_roundtrip(ms: int) -> None:
    assert to_epoch_ms(from_epoch_ms(ms)) == ms


# --- money -------------------------------------------------------------------------------


def test_to_decimal_rejects_float_and_bool() -> None:
    with pytest.raises(TypeError):
        to_decimal(0.1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        to_decimal(True)
    with pytest.raises(ValueError):
        to_decimal("NaN")
    with pytest.raises(ValueError):
        to_decimal("abc")
    assert to_decimal("0.1") + to_decimal("0.2") == Decimal("0.3")


def test_round_eur_is_bankers_rounding() -> None:
    assert round_eur(Decimal("1.005")) == Decimal("1.00")
    assert round_eur(Decimal("1.015")) == Decimal("1.02")


@given(
    value=st.decimals(min_value=0, max_value=10**9, places=10),
    step=st.sampled_from([Decimal("0.00001"), Decimal("0.001"), Decimal("0.01"), Decimal("1")]),
)
def test_quantize_down_properties(value: Decimal, step: Decimal) -> None:
    result = quantize_down(value, step)
    assert result <= value
    assert value - result < step
    assert result % step == 0


def test_quantize_down_rejects_bad_step() -> None:
    with pytest.raises(ValueError):
        quantize_down(Decimal(1), Decimal(0))


# --- logging -----------------------------------------------------------------------------


def _record(msg: str) -> logging.LogRecord:
    return logging.LogRecord("t", logging.INFO, __file__, 1, msg, None, None)


def test_json_log_redacts_secrets_and_carries_correlation() -> None:
    register_secret("super-secret-value-123")
    with bind_correlation("abc-123"):
        line = JsonFormatter().format(_record("token=super-secret-value-123"))
    entry = json.loads(line)
    assert "super-secret-value-123" not in line
    assert entry["msg"] == "token=***"
    assert entry["correlation_id"] == "abc-123"


def test_secrets_are_redacted_in_json_escaped_form() -> None:
    secret = 'pa"ss\\wörd-123'
    register_secret(secret)
    line = JsonFormatter().format(_record(f"value={secret}"))
    assert "***" in line
    for fragment in ("pa", "ss", "rd-123"):
        assert fragment not in line


def test_short_values_are_not_registered_as_secrets() -> None:
    register_secret("abc")
    assert "abc" in JsonFormatter().format(_record("abc"))
