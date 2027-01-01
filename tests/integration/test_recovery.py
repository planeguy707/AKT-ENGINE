"""Resume, reconnect and gap-recovery behaviour with fake network edges. No real network."""

import asyncio
import hashlib
import io
import json
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from akt_engine.bus import EventBus
from akt_engine.contracts.catalog import default_registry
from akt_engine.contracts.events import EventEnvelope
from akt_engine.contracts.market import Candle, Instrument, SourceRecord
from akt_engine.core.clock import SimulatedClock, to_epoch_ms
from akt_engine.core.config import MarketDataConfig
from akt_engine.market_data.backfill import Backfiller
from akt_engine.market_data.service import MarketDataService
from akt_engine.market_data.store import MarketStore
from akt_engine.market_data.stream import PROACTIVE_RECONNECT_S, LiveCollector
from akt_engine.storage.database import Database

pytestmark = pytest.mark.integration

HOUR = 3_600_000


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database.sqlite(tmp_path / "test.db")
    database.migrate()
    yield database  # type: ignore[misc]
    database.close()


def _candle(open_ms: int) -> Candle:
    return Candle(
        exchange="binance",
        symbol="BTCUSDT",
        timeframe="1h",
        open_ms=open_ms,
        close_ms=open_ms + HOUR - 1,
        open=Decimal("100"),
        high=Decimal("110"),
        low=Decimal("90"),
        close=Decimal("105"),
        volume=Decimal("1"),
        quote_volume=Decimal("100"),
        trades=1,
        taker_buy_base=Decimal("0.5"),
        taker_buy_quote=Decimal("50"),
    )


def _month_zip(year: int, month: int) -> bytes:
    start = to_epoch_ms(datetime(year, month, 1, tzinfo=UTC))
    nxt = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=UTC)
    end = to_epoch_ms(nxt)
    rows = [f"{t},100,110,90,105,1,{t + HOUR - 1},100,1,0.5,50,0" for t in range(start, end, HOUR)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"BTCUSDT-1h-{year}-{month:02d}.csv", "\n".join(rows) + "\n")
    return buf.getvalue()


class FakeArchiveApi:
    """Serves monthly archives; can fail once on a chosen month (simulated interruption)."""

    def __init__(self, fail_on: str | None = None) -> None:
        self.fail_on = fail_on
        self.downloads: list[str] = []

    async def instruments(self, symbols: tuple[str, ...]) -> list[Instrument]:
        return []

    def monthly_url(self, symbol: str, year: int, month: int) -> str:
        return f"https://data.binance.vision/fake/{symbol}-{year}-{month:02d}.zip"

    def daily_url(self, symbol: str, day: date) -> str:
        raise AssertionError("no daily archives expected")

    async def archive_checksum(self, url: str) -> str | None:
        return hashlib.sha256(self._data(url)).hexdigest()

    def _data(self, url: str) -> bytes:
        stem = url.rsplit("-", 2)
        return _month_zip(int(stem[-2]), int(stem[-1].removesuffix(".zip")))

    async def archive_file(self, url: str, expected_sha256: str) -> bytes | None:
        if self.fail_on is not None and url.endswith(self.fail_on):
            self.fail_on = None
            raise ConnectionError("simulated interruption")
        self.downloads.append(url)
        return self._data(url)

    async def klines_range(
        self, symbol: str, start_open_ms: int, end_open_ms: int
    ) -> AsyncIterator[tuple[list[Candle], list[Any]]]:
        return
        yield  # pragma: no cover


async def test_backfill_resumes_after_interruption_without_duplicates(
    db: Database, clock: SimulatedClock
) -> None:
    cfg = MarketDataConfig(enabled=True, symbols=("BTCUSDT",), history_start=date(2024, 1, 1))
    store = MarketStore(db)
    api = FakeArchiveApi(fail_on="2024-02.zip")
    # Current month is April: months Jan-Mar are archives, April has no completed days.
    with pytest.raises(ConnectionError):
        await Backfiller(api, store, cfg, clock).run(until=date(2024, 4, 1))  # type: ignore[arg-type]
    january = 31 * 24
    assert await store.count("binance", "BTCUSDT", "1h") == january

    report = await Backfiller(api, store, cfg, clock).run(until=date(2024, 4, 1))  # type: ignore[arg-type]
    total = (31 + 29 + 31) * 24
    assert await store.count("binance", "BTCUSDT", "1h") == total
    assert report.archives_skipped == 1  # January not downloaded again
    assert sum("2024-01" in u for u in api.downloads) == 1
    assert report.gaps["BTCUSDT"] == []

    again = await Backfiller(api, store, cfg, clock).run(until=date(2024, 4, 1))  # type: ignore[arg-type]
    assert again.archives_skipped == 3 and again.archives_done == 0
    assert await store.count("binance", "BTCUSDT", "1h") == total


class _Sink:
    def __init__(self) -> None:
        self.events: list[EventEnvelope] = []

    async def append(self, envelope: EventEnvelope) -> None:
        self.events.append(envelope)

    async def mark_dispatched(self, event_id: Any) -> None:
        return None

    async def pending(self) -> list[EventEnvelope]:
        return []

    async def record_attempt(self, event_id: Any, *, max_attempts: int) -> tuple[int, bool]:
        return 0, False


class _CatchupApi:
    def __init__(self, missing_from: int, missing_to: int) -> None:
        self.ranges: list[tuple[int, int]] = []
        self._from, self._to = missing_from, missing_to

    async def klines_range(
        self, symbol: str, start_open_ms: int, end_open_ms: int
    ) -> AsyncIterator[tuple[list[Candle], list[Any]]]:
        self.ranges.append((start_open_ms, end_open_ms))
        yield [_candle(t) for t in range(self._from, self._to + 1, HOUR)], []


async def test_catchup_recovers_bars_missed_while_disconnected(
    db: Database, clock: SimulatedClock
) -> None:
    # Clock is 2026-01-01T00:00Z, so the last closed bar opens 2025-12-31T23:00.
    base = to_epoch_ms(datetime(2025, 12, 31, 18, tzinfo=UTC))
    store = MarketStore(db)
    source = SourceRecord(
        exchange="binance",
        symbol="BTCUSDT",
        timeframe="1h",
        kind="rest",
        ref="seed",
        period_start_ms=base,
        period_end_ms=base,
    )
    await store.upsert_candles([_candle(base)], source=source, invalid=[], at=clock.now())

    sink = _Sink()
    bus = EventBus(default_registry(), sink)
    api = _CatchupApi(base + HOUR, base + 5 * HOUR)
    cfg = MarketDataConfig(enabled=True, symbols=("BTCUSDT",), history_start=date(2020, 9, 1))
    collector = LiveCollector(api, store, bus, cfg, clock)  # type: ignore[arg-type]

    inserted = await collector.catchup()

    assert inserted == 5
    assert api.ranges == [(base + HOUR, base + 5 * HOUR)]
    opens = await store.open_times(
        "binance", "BTCUSDT", "1h", start_ms=base, end_ms=base + 5 * HOUR
    )
    assert opens == [base + i * HOUR for i in range(6)]
    assert [e.event_type for e in sink.events] == ["MarketBarClosed"] * 5
    # Nothing left to fetch: a second call must not hit the API.
    assert await collector.catchup() == 0
    assert len(api.ranges) == 1


def _kline(open_ms: int, *, closed: bool = True) -> str:
    return json.dumps(
        {
            "stream": "btcusdt@kline_1h",
            "data": {
                "e": "kline",
                "k": {
                    "t": open_ms,
                    "T": open_ms + HOUR - 1,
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
                    "x": closed,
                },
            },
        }
    )


class _WS:
    def __init__(self, messages: list[str]) -> None:
        self._messages = list(messages)

    async def recv(self) -> str:
        if not self._messages:
            await asyncio.sleep(3600)
        return self._messages.pop(0)

    async def __aenter__(self) -> "_WS":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


async def test_reconnects_with_backoff_and_catches_up_after_failure(
    db: Database, clock: SimulatedClock
) -> None:
    store = MarketStore(db)
    bus = EventBus(default_registry(), _Sink())
    cfg = MarketDataConfig(enabled=True, symbols=("BTCUSDT",), history_start=date(2020, 9, 1))
    attempts: list[str] = []
    open_ms = to_epoch_ms(datetime(2025, 12, 31, 22, tzinfo=UTC))

    def connect(url: str, **kwargs: Any) -> _WS:
        attempts.append(url)
        if len(attempts) == 1:
            raise ConnectionError("simulated drop")
        return _WS([_kline(open_ms, closed=False), _kline(open_ms)])

    collector = LiveCollector(
        None,
        store,
        bus,
        cfg,
        clock,  # type: ignore[arg-type]
        connect=connect,
        rng=lambda: 0.0,
    )
    catchups = 0

    async def fake_catchup() -> int:
        nonlocal catchups
        catchups += 1
        return 0

    collector.catchup = fake_catchup  # type: ignore[method-assign]
    collector.start()
    for _ in range(100):
        if await store.count("binance", "BTCUSDT", "1h") == 1:
            break
        await asyncio.sleep(0.05)
    await collector.stop()

    assert len(attempts) == 2
    assert collector.reconnects == 1
    assert catchups == 1  # runs once subscribed, so not for the connect that failed
    assert await store.count("binance", "BTCUSDT", "1h") == 1


class _TimedWS(_WS):
    """Each message carries the monotonic time at which it is delivered."""

    def __init__(self, timed: list[tuple[float, str]], mono: list[float]) -> None:
        super().__init__([m for _, m in timed])
        self._times = [t for t, _ in timed]
        self._mono = mono
        self.closed = False

    async def recv(self) -> str:
        if self._times:
            self._mono[0] = self._times.pop(0)
        return await super().recv()

    async def __aexit__(self, *args: object) -> None:
        self.closed = True


async def test_proactive_reconnect_at_23h_simulated_clock(
    db: Database, clock: SimulatedClock
) -> None:
    """Simulated time only: proves the trigger, not a real 23-hour connection."""
    assert PROACTIVE_RECONNECT_S == 23 * 3600
    store = MarketStore(db)
    cfg = MarketDataConfig(enabled=True, symbols=("BTCUSDT",), history_start=date(2020, 9, 1))
    first = to_epoch_ms(datetime(2025, 12, 31, 20, tzinfo=UTC))
    mono = [0.0]
    sessions = [
        _TimedWS(
            [
                (PROACTIVE_RECONNECT_S - 1, _kline(first)),  # one second early: must stay open
                (PROACTIVE_RECONNECT_S, _kline(first + HOUR, closed=False)),
                (PROACTIVE_RECONNECT_S + 1, _kline(first + 5 * HOUR)),  # must never be read
            ],
            mono,
        ),
        _TimedWS([(PROACTIVE_RECONNECT_S + 2, _kline(first + HOUR))], mono),
    ]
    opened: list[_TimedWS] = []

    def connect(url: str, **kwargs: Any) -> _TimedWS:
        assert all(ws.closed for ws in opened)  # the old socket is closed first
        opened.append(sessions[len(opened)])
        return opened[-1]

    sink = _Sink()
    collector = LiveCollector(
        None,  # type: ignore[arg-type]
        store,
        EventBus(default_registry(), sink),
        cfg,
        clock,
        connect=connect,
        monotonic=lambda: mono[0],
    )
    catchups = 0

    async def fake_catchup() -> int:
        nonlocal catchups
        catchups += 1
        return 0

    collector.catchup = fake_catchup  # type: ignore[method-assign]
    collector.start()
    for _ in range(100):
        if await store.count("binance", "BTCUSDT", "1h") == 2:
            break
        await asyncio.sleep(0.05)
    await collector.stop()

    opens = await store.open_times("binance", "BTCUSDT", "1h", start_ms=0, end_ms=first + 9 * HOUR)
    assert opens == [first, first + HOUR]
    assert len(opened) == 2
    assert catchups == 2
    assert collector.reconnects == 0  # planned, so not counted as a failure
    assert len(sink.events) == 2


async def test_bar_closing_during_catchup_is_not_lost(db: Database, clock: SimulatedClock) -> None:
    """The socket must be open before catch-up starts, or a bar closing in between is lost."""
    store = MarketStore(db)
    cfg = MarketDataConfig(enabled=True, symbols=("BTCUSDT",), history_start=date(2020, 9, 1))
    ws = _WS([])
    open_ms = to_epoch_ms(datetime(2025, 12, 31, 22, tzinfo=UTC))
    collector = LiveCollector(
        None,  # type: ignore[arg-type]
        store,
        EventBus(default_registry(), _Sink()),
        cfg,
        clock,
        connect=lambda url, **kwargs: ws,
    )

    async def catchup_while_bar_closes() -> int:
        assert collector.connected
        ws._messages.append(_kline(open_ms))
        return 0

    collector.catchup = catchup_while_bar_closes  # type: ignore[method-assign]
    collector.start()
    for _ in range(100):
        if await store.count("binance", "BTCUSDT", "1h") == 1:
            break
        await asyncio.sleep(0.05)
    await collector.stop()
    assert await store.count("binance", "BTCUSDT", "1h") == 1


async def test_invalid_live_bar_is_logged_not_stored(db: Database, clock: SimulatedClock) -> None:
    store = MarketStore(db)
    sink = _Sink()
    cfg = MarketDataConfig(enabled=True, symbols=("BTCUSDT",), history_start=date(2020, 9, 1))
    collector = LiveCollector(
        None,  # type: ignore[arg-type]
        store,
        EventBus(default_registry(), sink),
        cfg,
        clock,
    )
    message = json.loads(_kline(to_epoch_ms(datetime(2025, 12, 31, 22, tzinfo=UTC))))
    message["data"]["k"]["T"] -= 1000

    await collector._on_message(message)

    assert await store.count("binance", "BTCUSDT", "1h") == 0
    assert await store.issue_counts() == {"invalid": 1}
    assert sink.events == []


async def test_staleness_waits_for_bar_to_be_due_and_alerts_once(
    db: Database, clock: SimulatedClock
) -> None:
    sink = _Sink()
    cfg = MarketDataConfig(enabled=False, symbols=("BTCUSDT",), history_start=date(2020, 9, 1))
    service = MarketDataService(cfg, db, EventBus(default_registry(), sink), clock)
    await service.start()
    base = to_epoch_ms(datetime(2025, 12, 31, 23, tzinfo=UTC))
    source = SourceRecord(
        exchange="binance",
        symbol="BTCUSDT",
        timeframe="1h",
        kind="rest",
        ref="seed",
        period_start_ms=base,
        period_end_ms=base,
    )
    await service.runtime.store.upsert_candles(
        [_candle(base)], source=source, invalid=[], at=clock.now()
    )

    # 00:00 bar closes at 01:00 and is due at 01:05 (300 s grace).
    for minutes in (6, 59, 64):
        clock.set(datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=minutes))
        assert await service.check_staleness() == []
    assert sink.events == []

    for minutes in (65, 66):
        clock.set(datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=minutes))
        assert await service.check_staleness() == ["BTCUSDT"]
    assert [e.event_type for e in sink.events] == ["MarketDataStale"]

    await service.runtime.store.upsert_candles(
        [_candle(base + HOUR)], source=source, invalid=[], at=clock.now()
    )
    assert await service.check_staleness() == []
    await service.stop()
