from decimal import Decimal
from pathlib import Path

import pytest

from akt_engine.contracts.market import Candle, SourceRecord
from akt_engine.core.clock import SimulatedClock
from akt_engine.market_data.store import MarketStore
from akt_engine.storage.database import Database

pytestmark = pytest.mark.integration


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database.sqlite(tmp_path / "test.db")
    database.migrate()
    yield database  # type: ignore[misc]
    database.close()


def _candle(open_ms: int, close: str = "100") -> Candle:
    return Candle(
        exchange="binance",
        symbol="BTCUSDT",
        timeframe="1h",
        open_ms=open_ms,
        close_ms=open_ms + 3_599_999,
        open=Decimal("100"),
        high=Decimal("110"),
        low=Decimal("90"),
        close=Decimal(close),
        volume=Decimal("1"),
        quote_volume=Decimal("100"),
        trades=1,
        taker_buy_base=Decimal("0.5"),
        taker_buy_quote=Decimal("50"),
    )


def _source(ref: str = "test") -> SourceRecord:
    return SourceRecord(
        exchange="binance",
        symbol="BTCUSDT",
        timeframe="1h",
        kind="rest",
        ref=ref,
        period_start_ms=0,
        period_end_ms=0,
    )


async def test_idempotent_insert_and_conflict(db: Database, clock: SimulatedClock) -> None:
    store = MarketStore(db)
    at = clock.now()
    c = _candle(1_700_006_400_000)
    r1 = await store.upsert_candles([c], source=_source("a"), invalid=[], at=at)
    r2 = await store.upsert_candles([c], source=_source("b"), invalid=[], at=at)
    assert r1.inserted == 1 and r2.identical == 1
    conflict = await store.upsert_candles(
        [_candle(1_700_006_400_000, close="999")], source=_source("c"), invalid=[], at=at
    )
    assert conflict.conflicts == 1
    stored = await store.get_candle("binance", "BTCUSDT", "1h", 1_700_006_400_000)
    assert stored is not None and stored.close == Decimal("100")  # first wins
    assert await store.revision_completed("a")
    assert (await store.issue_counts()).get("conflict") == 1


async def test_gaps_recorded_not_filled(db: Database, clock: SimulatedClock) -> None:
    store = MarketStore(db)
    at = clock.now()
    step = 3_600_000
    for i in (0, 1, 3):
        await store.upsert_candles(
            [_candle(1_700_006_400_000 + i * step)],
            source=_source(f"g{i}"),
            invalid=[],
            at=at,
        )
    gaps = await store.record_gaps(
        "binance",
        "BTCUSDT",
        "1h",
        start_ms=1_700_006_400_000,
        end_ms=1_700_006_400_000 + 3 * step,
        at=at,
    )
    assert gaps == [(1_700_006_400_000 + 2 * step, 1_700_006_400_000 + 2 * step)]
    assert await store.count("binance", "BTCUSDT", "1h") == 3  # still three bars, nothing invented
