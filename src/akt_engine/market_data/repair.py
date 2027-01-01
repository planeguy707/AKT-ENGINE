"""Verified repair of known defects in Binance's published monthly files (ADR-024, ADR-025).

A bar is accepted only when three sources agree on every value: the checksummed daily kline
archive, REST, and a bar rebuilt from the checksummed archive of individual trades. Nothing is
interpolated. One failed check aborts the whole repair before anything is written.
"""

import logging
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Literal

from akt_engine.contracts.market import Candle, Correction, UpsertResult
from akt_engine.core.clock import Clock, from_epoch_ms, to_epoch_ms
from akt_engine.core.config import MarketDataConfig
from akt_engine.core.errors import AktEngineError
from akt_engine.core.ids import timeframe_ms
from akt_engine.market_data.binance import BinancePublic
from akt_engine.market_data.normalize import (
    CLOSE_TIME_PROBLEM,
    archive_rows,
    candle_values,
    parse_kline_row,
    to_ms,
    validate_candle,
)
from akt_engine.market_data.store import MarketStore

log = logging.getLogger(__name__)

REPAIR_REF = "repair:adr-024:v1"
Action = Literal["replaced", "restored"]

_ALL = ("BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT", "EURUSDT")
_NOT_EUR = ("BTCUSDT", "ETHUSDT", "XRPUSDT", "SOLUSDT")
_NOT_XRP = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "EURUSDT")

# Hours (UTC) whose monthly-archive bar is missing trades.
INCOMPLETE: dict[str, tuple[str, ...]] = {
    "2020-10-27T06": _NOT_EUR,
    "2020-12-21T13": _ALL,
    "2021-01-11T08": _ALL,
    "2021-04-23T01": _ALL,
    "2021-12-24T03": _ALL,
    "2021-12-25T01": ("EURUSDT",),
    "2021-12-25T07": ("EURUSDT",),
    "2021-12-26T01": ("EURUSDT",),
    "2021-12-27T01": ("EURUSDT",),
    "2021-12-27T07": _ALL,
    "2022-04-13T05": _ALL,
}
# Real trading hours that the validator rejected only for their close time.
REJECTED: dict[str, tuple[str, ...]] = {
    "2021-08-13T01": _ALL,
    "2021-12-24T04": _NOT_XRP,
}
# Trades Binance counted in the bar although it stamped them after the hour: matched as trading
# restarted after a halt, stamped 10.5 s into the next hour. Pinned by trade id, first to last.
LATE_TRADES: dict[tuple[str, str], tuple[int, int]] = {
    ("BTCUSDT", "2021-12-24T04"): (1199848757, 1199848758),
}


class RepairError(AktEngineError):
    pass


def repair_targets(symbols: Iterable[str]) -> dict[tuple[str, date], list[tuple[int, Action]]]:
    """Bars to repair, grouped by the (symbol, day) whose archives prove them."""
    groups: dict[tuple[str, date], list[tuple[int, Action]]] = {}
    wanted = set(symbols)
    tables: tuple[tuple[dict[str, tuple[str, ...]], Action], ...] = (
        (INCOMPLETE, "replaced"),
        (REJECTED, "restored"),
    )
    for table, action in tables:
        for hour, affected in table.items():
            opened = datetime.strptime(hour, "%Y-%m-%dT%H").replace(tzinfo=UTC)
            for symbol in affected:
                if symbol in wanted:
                    groups.setdefault((symbol, opened.date()), []).append(
                        (to_epoch_ms(opened), action)
                    )
    return groups


def bars_from_trades(
    rows: Iterable[Sequence[str]],
    opens: Iterable[int],
    step: int,
    late: Iterable[tuple[int, int, int]] = (),
) -> dict[int, tuple[Decimal | int, ...]]:
    """Rebuild bar values (as candle_values, without the close time) from aggregate trades.

    Row: agg id, price, quantity, first trade id, last trade id, time, buyer is maker, ...
    `late` holds (bar open, first trade id, last trade id) for trades stamped after their bar.
    """
    bars: dict[int, list[Decimal | int]] = {}
    wanted = set(opens)
    for row in rows:
        if not row[0].isdigit():
            continue  # header
        ts = to_ms(int(row[5]))
        open_ms = ts - ts % step
        for bar_open, first_id, last_id in late:
            if first_id <= int(row[3]) and int(row[4]) <= last_id:
                open_ms = bar_open
        if open_ms not in wanted:
            continue
        price, qty = Decimal(row[1]), Decimal(row[2])
        quote, count = price * qty, int(row[4]) - int(row[3]) + 1
        taker_buy = row[6].lower() == "false"
        bar = bars.get(open_ms)
        if bar is None:
            bar = bars[open_ms] = [price, price, price, price, *[Decimal(0)] * 2, 0]
            bar += [Decimal(0)] * 2
        bar[1], bar[2], bar[3] = max(bar[1], price), min(bar[2], price), price
        bar[4] += qty
        bar[5] += quote
        bar[6] += count
        if taker_buy:
            bar[7] += qty
            bar[8] += quote
    return {open_ms: tuple(bar) for open_ms, bar in bars.items()}


class Repairer:
    def __init__(
        self, api: BinancePublic, store: MarketStore, config: MarketDataConfig, clock: Clock
    ) -> None:
        self._api = api
        self._store = store
        self._cfg = config
        self._clock = clock
        step = timeframe_ms(config.timeframe)
        assert step is not None
        self._step = step

    async def run(self) -> UpsertResult | None:
        """Verify every target, then apply them together. None if already applied."""
        if await self._store.revision_completed(REPAIR_REF):
            return None
        corrections: list[Correction] = []
        for (symbol, day), bars in repair_targets(self._cfg.symbols).items():
            corrections += await self._verify_day(symbol, day, bars)
        return await self._store.apply_corrections(
            corrections,
            ref=REPAIR_REF,
            reason="ADR-024: monthly archive bar incomplete or rejected for its close time",
            at=self._clock.now(),
        )

    async def _archive(self, url: str) -> tuple[bytes, str]:
        checksum = await self._api.archive_checksum(url)
        data = None if checksum is None else await self._api.archive_file(url, checksum)
        if checksum is None or data is None:
            raise RepairError(f"evidence not available: {url}")
        return data, checksum

    async def _verify_day(
        self, symbol: str, day: date, bars: list[tuple[int, Action]]
    ) -> list[Correction]:
        cfg = self._cfg
        daily_url = self._api.daily_url(symbol, day)
        trades_url = self._api.agg_trades_url(symbol, day)
        daily_data, daily_sha = await self._archive(daily_url)
        trades_data, trades_sha = await self._archive(trades_url)
        daily: dict[int, Candle] = {}
        for row in archive_rows(daily_data):
            if row and row[0].isdigit():
                candle = parse_kline_row(row, cfg.exchange, symbol, cfg.timeframe)
                daily[candle.open_ms] = candle
        late = {
            open_ms: ids
            for open_ms, _ in bars
            if (ids := LATE_TRADES.get((symbol, f"{from_epoch_ms(open_ms):%Y-%m-%dT%H}")))
        }
        # The hour after a late trade is rebuilt too, to prove the trade is not counted twice.
        opens = [open_ms for open_ms, _ in bars] + [open_ms + self._step for open_ms in late]
        rebuilt = bars_from_trades(
            archive_rows(trades_data),
            opens,
            self._step,
            [(open_ms, *ids) for open_ms, ids in late.items()],
        )
        for open_ms in late:
            following = daily.get(open_ms + self._step)
            if following is None or rebuilt.get(following.open_ms) != candle_values(following)[1:]:
                raise RepairError(f"{symbol} {day}: late trades are not excluded from the next bar")

        corrections: list[Correction] = []
        for open_ms, action in bars:
            label = f"{symbol} {from_epoch_ms(open_ms).isoformat()}"
            found = daily.get(open_ms)
            if found is None or found.trades == 0:
                raise RepairError(f"{label}: no trading in the daily archive")
            rest = await self._api.raw_kline(symbol, open_ms)
            if rest != found:
                raise RepairError(f"{label}: REST differs from the daily archive")
            if rebuilt.get(open_ms) != candle_values(found)[1:]:
                raise RepairError(f"{label}: trades do not rebuild the daily archive bar")
            problems = validate_candle(found)
            if [p for p in problems if p != CLOSE_TIME_PROBLEM]:
                raise RepairError(f"{label}: {problems}")
            flags = ["corrected" if action == "replaced" else "restored"]
            if problems:
                flags.append("irregular_close")
            if open_ms in late:
                flags.append("late_trades")
            corrections.append(
                Correction(
                    action=action,
                    candle=found,
                    flags=tuple(flags),
                    source_ref=daily_url,
                    evidence={
                        "daily_klines": {"url": daily_url, "sha256": daily_sha},
                        "agg_trades": {"url": trades_url, "sha256": trades_sha},
                        "rest_equal": True,
                        "rebuilt_from_trades_equal": True,
                        "late_trade_ids": late.get(open_ms),
                    },
                )
            )
            log.info("repair verified", extra={"fields": {"bar": label, "action": action}})
        return corrections
