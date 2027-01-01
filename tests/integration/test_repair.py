"""Repair of known bad history: verified from three sources, originals kept, all or nothing."""

import hashlib
import io
import zipfile
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from akt_engine.contracts.market import Candle, SourceRecord
from akt_engine.core.clock import SimulatedClock, to_epoch_ms
from akt_engine.core.config import MarketDataConfig
from akt_engine.market_data.normalize import CLOSE_TIME_PROBLEM
from akt_engine.market_data.repair import (
    INCOMPLETE,
    LATE_TRADES,
    REJECTED,
    REPAIR_REF,
    Repairer,
    RepairError,
    bars_from_trades,
    repair_targets,
)
from akt_engine.market_data.store import MarketStore
from akt_engine.storage.database import Database
from akt_engine.storage.models import CandleRow, DataQualityIssueRow, DatasetRevisionRow

pytestmark = pytest.mark.integration

HOUR = 3_600_000
CFG = MarketDataConfig(enabled=True, symbols=("BTCUSDT",), history_start=date(2020, 9, 1))


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database.sqlite(tmp_path / "test.db")
    database.migrate()
    yield database  # type: ignore[misc]
    database.close()


def _ms(hour: str) -> int:
    return to_epoch_ms(datetime.strptime(hour, "%Y-%m-%dT%H").replace(tzinfo=UTC))


REPLACED = [_ms(h) for h in INCOMPLETE if "BTCUSDT" in INCOMPLETE[h]]
RESTORED = [_ms(h) for h in REJECTED if "BTCUSDT" in REJECTED[h]]
LATE = _ms("2021-12-24T04")  # its last trade is stamped in the next hour
LATE_ID = LATE_TRADES["BTCUSDT", "2021-12-24T04"][0]


def _good(open_ms: int) -> Candle:
    """The true bar: two aggregate trades (3 trades), 100 x 2 taker buy then 90 x 1 taker sell."""
    short = 999 if open_ms in RESTORED else 0
    return Candle(
        exchange="binance",
        symbol="BTCUSDT",
        timeframe="1h",
        open_ms=open_ms,
        close_ms=open_ms + HOUR - 1 - short,
        open=Decimal(100),
        high=Decimal(100),
        low=Decimal(90),
        close=Decimal(90),
        volume=Decimal(3),
        quote_volume=Decimal(290),
        trades=3,
        taker_buy_base=Decimal(2),
        taker_buy_quote=Decimal(200),
    )


def _bad(open_ms: int) -> Candle:
    return _good(open_ms).model_copy(update={"volume": Decimal(2), "trades": 2})


def _zip(text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data.csv", text)
    return buf.getvalue()


@dataclass
class FakeApi:
    rest_wrong_at: int | None = None
    trades_missing_at: int | None = None
    late_counted_twice: bool = False

    def daily_url(self, symbol: str, day: date) -> str:
        return f"klines/{day.isoformat()}"

    def agg_trades_url(self, symbol: str, day: date) -> str:
        return f"trades/{day.isoformat()}"

    def _data(self, url: str) -> bytes:
        kind, day = url.split("/")
        lines = []
        for t in REPLACED + RESTORED:
            if datetime.fromtimestamp(t / 1000, UTC).date().isoformat() != day:
                continue
            if kind == "klines":
                c = _good(t)
                lines.append(
                    f"{t},{c.open},{c.high},{c.low},{c.close},{c.volume},{c.close_ms},"
                    f"{c.quote_volume},{c.trades},{c.taker_buy_base},{c.taker_buy_quote},0"
                )
            else:
                lines.append(f"1,100,2,10,11,{t + 5},False,True")
                if t == LATE:
                    lines.append(f"2,90,1,{LATE_ID},{LATE_ID},{t + HOUR + 9},True,True")
                elif t != self.trades_missing_at:
                    lines.append(f"2,90,1,12,12,{t + 9},True,True")
        if day == "2021-12-24":  # the hour after the late trade: one trade of its own
            after, n = LATE + HOUR, 2 if self.late_counted_twice else 1
            if kind == "klines":
                lines.append(f"{after},90,90,90,90,{n},{after + HOUR - 1},{90 * n},{n},0,0,0")
            else:
                lines.append(f"3,90,1,{LATE_ID + 5},{LATE_ID + 5},{after + 20},True,True")
        return _zip("\n".join(lines) + "\n")

    async def archive_checksum(self, url: str) -> str | None:
        return hashlib.sha256(self._data(url)).hexdigest()

    async def archive_file(self, url: str, expected_sha256: str) -> bytes | None:
        return self._data(url)

    async def raw_kline(self, symbol: str, open_ms: int) -> Candle | None:
        return _bad(open_ms) if open_ms == self.rest_wrong_at else _good(open_ms)


async def _seed(store: MarketStore, clock: SimulatedClock) -> None:
    """History as published in the monthly files, plus one healthy neighbour bar."""
    source = SourceRecord(
        exchange="binance",
        symbol="BTCUSDT",
        timeframe="1h",
        kind="archive_monthly",
        ref="monthly.zip",
        period_start_ms=0,
        period_end_ms=0,
    )
    await store.upsert_candles(
        [_bad(t) for t in REPLACED] + [_bad(REPLACED[0] + HOUR)],
        source=source,
        invalid=[(_good(t).model_dump(mode="json"), [CLOSE_TIME_PROBLEM]) for t in RESTORED],
        at=clock.now(),
    )


def _dump(db: Database) -> list[Any]:
    with db.engine.connect() as c:
        return [
            c.execute(select(model.__table__).order_by(model.__table__.c.id)).all()
            for model in (CandleRow, DataQualityIssueRow, DatasetRevisionRow)
        ]


def test_targets_are_the_38_incomplete_and_9_rejected_bars() -> None:
    groups = repair_targets(("BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "EURUSDT"))
    actions = [action for bars in groups.values() for _, action in bars]
    assert actions.count("replaced") == 38
    assert actions.count("restored") == 9


def test_bars_from_trades_ignores_other_hours() -> None:
    t = REPLACED[0]
    rows = [
        ["1", "100", "2", "10", "11", str(t), "False", "True"],
        ["2", "90", "1", "12", "12", str(t + HOUR - 1), "True", "True"],
        ["3", "50", "9", "13", "13", str(t + HOUR), "True", "True"],
    ]
    good = _good(t)
    assert bars_from_trades(rows, [t], HOUR) == {
        t: (
            good.open,
            good.high,
            good.low,
            good.close,
            good.volume,
            good.quote_volume,
            good.trades,
            good.taker_buy_base,
            good.taker_buy_quote,
        )
    }


def test_late_trade_counts_in_its_own_bar_and_not_in_the_next() -> None:
    t = REPLACED[0]
    rows = [
        ["1", "100", "2", "10", "11", str(t), "False", "True"],
        ["2", "90", "1", "12", "12", str(t + HOUR + 10_512), "True", "True"],
        ["3", "95", "4", "13", "13", str(t + HOUR + 20_000), "True", "True"],
    ]
    bars = bars_from_trades(rows, [t, t + HOUR], HOUR, [(t, 12, 12)])
    assert (bars[t][4], bars[t][6]) == (3, 3)
    assert (bars[t + HOUR][4], bars[t + HOUR][6]) == (4, 1)


async def test_repair_keeps_originals_flags_bars_and_is_idempotent(
    db: Database, clock: SimulatedClock
) -> None:
    store = MarketStore(db)
    await _seed(store, clock)
    repairer = Repairer(FakeApi(), store, CFG, clock)  # type: ignore[arg-type]

    result = await repairer.run()

    assert result is not None
    assert (result.conflicts, result.inserted) == (len(REPLACED), len(RESTORED))
    for t in REPLACED + RESTORED:
        assert await store.get_candle("binance", "BTCUSDT", "1h", t) == _good(t)
    neighbour = REPLACED[0] + HOUR
    assert await store.get_candle("binance", "BTCUSDT", "1h", neighbour) == _bad(neighbour)
    assert await store.flag_counts() == {
        "corrected": len(REPLACED),
        "restored,irregular_close": len(RESTORED) - 1,
        "restored,irregular_close,late_trades": 1,
    }

    with db.engine.connect() as c:
        issues = c.execute(
            select(DataQualityIssueRow.__table__).where(DataQualityIssueRow.kind == "correction")
        ).all()
        revision = c.execute(
            select(DatasetRevisionRow.__table__).where(DatasetRevisionRow.ref == REPAIR_REF)
        ).one()
    originals = {i.open_ms: i.details["original"] for i in issues}
    for t in REPLACED:
        assert Candle.model_validate(originals[t]["row"]) == _bad(t)
        assert originals[t]["source_ref"] == "monthly.zip"
    for t in RESTORED:
        assert originals[t]["problems"] == [CLOSE_TIME_PROBLEM]
    assert await store.issue_counts() == {"invalid": len(RESTORED), "correction": len(issues)}
    assert (revision.kind, revision.status) == ("repair", "completed")
    assert (revision.conflicts, revision.inserted) == (len(REPLACED), len(RESTORED))

    before = _dump(db)
    assert await repairer.run() is None
    assert _dump(db) == before


@pytest.mark.parametrize(
    "api",
    [
        FakeApi(rest_wrong_at=RESTORED[-1]),
        FakeApi(trades_missing_at=REPLACED[-1]),
        FakeApi(late_counted_twice=True),
    ],
)
async def test_one_failed_check_changes_nothing(
    db: Database, clock: SimulatedClock, api: FakeApi
) -> None:
    store = MarketStore(db)
    await _seed(store, clock)
    before = _dump(db)
    with pytest.raises(RepairError):
        await Repairer(api, store, CFG, clock).run()  # type: ignore[arg-type]
    assert _dump(db) == before


async def test_write_failure_rolls_back_every_correction(
    db: Database, clock: SimulatedClock
) -> None:
    """No rejected source rows exist here, so restoring fails after the replacements."""
    store = MarketStore(db)
    source = SourceRecord(
        exchange="binance",
        symbol="BTCUSDT",
        timeframe="1h",
        kind="archive_monthly",
        ref="monthly.zip",
        period_start_ms=0,
        period_end_ms=0,
    )
    await store.upsert_candles(
        [_bad(t) for t in REPLACED], source=source, invalid=[], at=clock.now()
    )
    before = _dump(db)
    with pytest.raises(Exception, match="no rejected source row"):
        await Repairer(FakeApi(), store, CFG, clock).run()  # type: ignore[arg-type]
    assert _dump(db) == before
