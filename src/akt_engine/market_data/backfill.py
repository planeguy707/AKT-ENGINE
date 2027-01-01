"""Historical candle backfill: monthly archives, daily archives for the current month, REST for
the remainder. Resumes by skipping refs already recorded as completed. Never invents bars.
"""

import calendar
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import cast

from akt_engine.contracts.market import SourceKind, SourceRecord, UpsertResult
from akt_engine.core.clock import Clock, to_epoch_ms
from akt_engine.core.config import MarketDataConfig
from akt_engine.core.ids import timeframe_ms
from akt_engine.market_data.binance import BinancePublic
from akt_engine.market_data.normalize import parse_archive_zip
from akt_engine.market_data.store import MarketStore

log = logging.getLogger(__name__)


@dataclass
class BackfillReport:
    symbols: dict[str, UpsertResult] = field(default_factory=dict)
    archives_done: int = 0
    archives_skipped: int = 0
    gaps: dict[str, list[tuple[int, int]]] = field(default_factory=dict)


def _month_range(start: date, end: date) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append((y, m))
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return months


def _days_in_month(year: int, month: int) -> list[date]:
    last = calendar.monthrange(year, month)[1]
    return [date(year, month, d) for d in range(1, last + 1)]


class Backfiller:
    def __init__(
        self,
        api: BinancePublic,
        store: MarketStore,
        config: MarketDataConfig,
        clock: Clock,
    ) -> None:
        self._api = api
        self._store = store
        self._cfg = config
        self._clock = clock
        step = timeframe_ms(config.timeframe)
        assert step is not None
        self._step = step

    async def run(self, *, until: date | None = None) -> BackfillReport:
        today = until or self._clock.now().date()
        report = BackfillReport()
        instruments = await self._api.instruments(self._cfg.symbols)
        await self._store.upsert_instruments(instruments, at=self._clock.now())

        for symbol in self._cfg.symbols:
            total = UpsertResult()
            for year, month in _month_range(self._cfg.history_start, today):
                if (year, month) == (today.year, today.month):
                    # Current month: daily archives for completed days, then REST.
                    for day in _days_in_month(year, month):
                        if day >= today:
                            break
                        done, result = await self._ingest_archive(
                            symbol, self._api.daily_url(symbol, day), "archive_daily"
                        )
                        if done:
                            report.archives_skipped += 1
                        else:
                            report.archives_done += 1
                            total = _add(total, result)
                    total = _add(total, await self._rest_catchup(symbol, today))
                else:
                    url = self._api.monthly_url(symbol, year, month)
                    done, result = await self._ingest_archive(symbol, url, "archive_monthly")
                    if done:
                        report.archives_skipped += 1
                    else:
                        report.archives_done += 1
                        total = _add(total, result)
            start_ms = to_epoch_ms(
                datetime(
                    self._cfg.history_start.year,
                    self._cfg.history_start.month,
                    self._cfg.history_start.day,
                    tzinfo=UTC,
                )
            )
            end_ms = (
                to_epoch_ms(datetime(today.year, today.month, today.day, tzinfo=UTC)) - self._step
            )
            report.gaps[symbol] = await self._store.record_gaps(
                self._cfg.exchange,
                symbol,
                self._cfg.timeframe,
                start_ms=start_ms,
                end_ms=end_ms,
                at=self._clock.now(),
            )
            report.symbols[symbol] = total
            log.info(
                "backfill symbol done",
                extra={
                    "fields": {
                        "symbol": symbol,
                        "inserted": total.inserted,
                        "identical": total.identical,
                        "gaps": len(report.gaps[symbol]),
                    }
                },
            )
        return report

    async def _ingest_archive(self, symbol: str, url: str, kind: str) -> tuple[bool, UpsertResult]:
        if await self._store.revision_completed(url):
            return True, UpsertResult()
        checksum = await self._api.archive_checksum(url)
        if checksum is None:
            # Missing archive (symbol listed later, or month not published yet): skip, no invent.
            log.info("archive missing", extra={"fields": {"url": url}})
            return False, UpsertResult()
        data = await self._api.archive_file(url, checksum)
        if data is None:
            return False, UpsertResult()
        candles, invalid = parse_archive_zip(data, self._cfg.exchange, symbol, self._cfg.timeframe)
        if not candles and not invalid:
            return False, UpsertResult()
        period_start = candles[0].open_ms if candles else 0
        period_end = candles[-1].open_ms if candles else 0
        source = SourceRecord(
            exchange=self._cfg.exchange,
            symbol=symbol,
            timeframe=self._cfg.timeframe,
            kind=cast(SourceKind, kind),
            ref=url,
            sha256=checksum,
            period_start_ms=period_start,
            period_end_ms=period_end,
        )
        result = await self._store.upsert_candles(
            candles, source=source, invalid=invalid, at=self._clock.now()
        )
        return False, result

    async def _rest_catchup(self, symbol: str, today: date) -> UpsertResult:
        """Fill from after the last stored bar through the last closed bar."""
        last = await self._store.last_open_ms(self._cfg.exchange, symbol, self._cfg.timeframe)
        now = self._clock.now()
        current_hour = now.replace(minute=0, second=0, microsecond=0)
        end_open = to_epoch_ms(current_hour) - self._step
        if last is None:
            start = to_epoch_ms(datetime(today.year, today.month, 1, tzinfo=UTC))
        else:
            start = last + self._step
        if start > end_open:
            return UpsertResult()
        total = UpsertResult()
        async for candles, invalid in self._api.klines_range(symbol, start, end_open):
            if not candles and not invalid:
                continue
            source = SourceRecord(
                exchange=self._cfg.exchange,
                symbol=symbol,
                timeframe=self._cfg.timeframe,
                kind="rest",
                ref=f"rest:{start}-{end_open}",
                sha256=None,
                period_start_ms=candles[0].open_ms if candles else start,
                period_end_ms=candles[-1].open_ms if candles else end_open,
            )
            total = _add(
                total,
                await self._store.upsert_candles(
                    candles, source=source, invalid=invalid, at=self._clock.now()
                ),
            )
        return total


def _add(a: UpsertResult, b: UpsertResult) -> UpsertResult:
    return UpsertResult(
        inserted=a.inserted + b.inserted,
        identical=a.identical + b.identical,
        conflicts=a.conflicts + b.conflicts,
        invalid=a.invalid + b.invalid,
        # Aggregated reports drop per-candle lists; callers that need them use the raw result.
    )


def expected_bar_count(start: date, end_exclusive: date, step_ms: int) -> int:
    """Inclusive open times from start 00:00 UTC to the last closed bar before end_exclusive."""
    start_ms = to_epoch_ms(datetime(start.year, start.month, start.day, tzinfo=UTC))
    end_ms = to_epoch_ms(
        datetime(end_exclusive.year, end_exclusive.month, end_exclusive.day, tzinfo=UTC)
    )
    if end_ms <= start_ms:
        return 0
    return (end_ms - start_ms) // step_ms
