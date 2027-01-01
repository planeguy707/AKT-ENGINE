"""Candle persistence: idempotent inserts, conflict recording, gap detection. Never invents bars."""

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy import Select, delete, func, select
from sqlalchemy.orm import Session

from akt_engine.contracts.market import Candle, Correction, Instrument, SourceRecord, UpsertResult
from akt_engine.core.errors import AktEngineError
from akt_engine.core.ids import timeframe_ms
from akt_engine.market_data.normalize import Invalid, candle_values, find_gaps
from akt_engine.storage.database import Database
from akt_engine.storage.models import (
    CandleRow,
    DataQualityIssueRow,
    DatasetRevisionRow,
    InstrumentRow,
)


def _row_values(row: CandleRow) -> tuple[Any, ...]:
    return (
        row.close_ms,
        row.open,
        row.high,
        row.low,
        row.close,
        row.volume,
        row.quote_volume,
        row.trades,
        row.taker_buy_base,
        row.taker_buy_quote,
    )


def _to_candle(row: CandleRow) -> Candle:
    return Candle(
        exchange=row.exchange,
        symbol=row.symbol,
        timeframe=row.timeframe,
        open_ms=row.open_ms,
        close_ms=row.close_ms,
        open=row.open,
        high=row.high,
        low=row.low,
        close=row.close,
        volume=row.volume,
        quote_volume=row.quote_volume,
        trades=row.trades,
        taker_buy_base=row.taker_buy_base,
        taker_buy_quote=row.taker_buy_quote,
    )


class MarketStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def upsert_instruments(self, instruments: list[Instrument], *, at: datetime) -> None:
        def write(s: Session) -> None:
            for inst in instruments:
                row = s.execute(
                    select(InstrumentRow).where(
                        InstrumentRow.exchange == inst.exchange,
                        InstrumentRow.symbol == inst.symbol,
                    )
                ).scalar_one_or_none()
                if row is None:
                    s.add(
                        InstrumentRow(
                            exchange=inst.exchange,
                            symbol=inst.symbol,
                            base_asset=inst.base_asset,
                            quote_asset=inst.quote_asset,
                            status=inst.status,
                            tick_size=inst.tick_size,
                            step_size=inst.step_size,
                            min_notional=inst.min_notional,
                            updated_at=at,
                        )
                    )
                else:
                    row.base_asset = inst.base_asset
                    row.quote_asset = inst.quote_asset
                    row.status = inst.status
                    row.tick_size = inst.tick_size
                    row.step_size = inst.step_size
                    row.min_notional = inst.min_notional
                    row.updated_at = at

        await self._db.write(write)

    async def upsert_candles(
        self,
        candles: list[Candle],
        *,
        source: SourceRecord,
        invalid: list[Invalid],
        at: datetime,
        status: str = "completed",
    ) -> UpsertResult:
        """Insert new bars. Identical bars are no-ops. Conflicting values keep the stored row."""

        def write(s: Session) -> UpsertResult:
            inserted = identical = conflicts = 0
            inserted_candles: list[Candle] = []
            for candle in candles:
                existing = s.execute(
                    select(CandleRow).where(
                        CandleRow.exchange == candle.exchange,
                        CandleRow.symbol == candle.symbol,
                        CandleRow.timeframe == candle.timeframe,
                        CandleRow.open_ms == candle.open_ms,
                    )
                ).scalar_one_or_none()
                if existing is None:
                    s.add(
                        CandleRow(
                            exchange=candle.exchange,
                            symbol=candle.symbol,
                            timeframe=candle.timeframe,
                            open_ms=candle.open_ms,
                            close_ms=candle.close_ms,
                            open=candle.open,
                            high=candle.high,
                            low=candle.low,
                            close=candle.close,
                            volume=candle.volume,
                            quote_volume=candle.quote_volume,
                            trades=candle.trades,
                            taker_buy_base=candle.taker_buy_base,
                            taker_buy_quote=candle.taker_buy_quote,
                            source_kind=source.kind,
                            source_ref=source.ref,
                            ingested_at=at,
                        )
                    )
                    inserted += 1
                    inserted_candles.append(candle)
                elif _row_values(existing) == candle_values(candle):
                    identical += 1
                else:
                    conflicts += 1
                    labels = (
                        "close_ms",
                        "open",
                        "high",
                        "low",
                        "close",
                        "volume",
                        "quote_volume",
                        "trades",
                        "taker_buy_base",
                        "taker_buy_quote",
                    )
                    s.add(
                        DataQualityIssueRow(
                            recorded_at=at,
                            exchange=candle.exchange,
                            symbol=candle.symbol,
                            timeframe=candle.timeframe,
                            kind="conflict",
                            open_ms=candle.open_ms,
                            end_ms=candle.close_ms,
                            details={
                                "stored": dict(
                                    zip(
                                        labels, (str(v) for v in _row_values(existing)), strict=True
                                    )
                                ),
                                "incoming": candle.model_dump(mode="json"),
                                "source": source.model_dump(mode="json"),
                            },
                        )
                    )
            for payload, problems in invalid:
                s.add(
                    DataQualityIssueRow(
                        recorded_at=at,
                        exchange=source.exchange,
                        symbol=source.symbol,
                        timeframe=source.timeframe,
                        kind="invalid",
                        open_ms=None,
                        end_ms=None,
                        details={"row": payload, "problems": problems, "source": source.ref},
                    )
                )
            s.add(
                DatasetRevisionRow(
                    recorded_at=at,
                    exchange=source.exchange,
                    symbol=source.symbol,
                    timeframe=source.timeframe,
                    kind=source.kind,
                    ref=source.ref,
                    sha256=source.sha256,
                    period_start_ms=source.period_start_ms,
                    period_end_ms=source.period_end_ms,
                    inserted=inserted,
                    identical=identical,
                    conflicts=conflicts,
                    invalid=len(invalid),
                    status=status,
                )
            )
            return UpsertResult(
                inserted=inserted,
                identical=identical,
                conflicts=conflicts,
                invalid=len(invalid),
                inserted_candles=tuple(inserted_candles),
            )

        return await self._db.write(write)

    async def apply_corrections(
        self, corrections: list[Correction], *, ref: str, reason: str, at: datetime
    ) -> UpsertResult:
        """Apply verified corrections in one transaction, all or nothing.

        Every original row is copied into a "correction" issue before it changes, and each symbol
        gets a dataset revision (inserted = restored bars, conflicts = replaced bars).
        """

        def write(s: Session) -> UpsertResult:
            inserted = identical = replaced = 0
            by_symbol: dict[tuple[str, str, str], list[Correction]] = {}
            for item in corrections:
                c = item.candle
                by_symbol.setdefault((c.exchange, c.symbol, c.timeframe), []).append(item)
            for (exchange, symbol, timeframe), items in by_symbol.items():
                n_new = n_same = n_replaced = 0
                rejected = {
                    issue.details["row"]["open_ms"]: issue
                    for issue in s.scalars(
                        select(DataQualityIssueRow).where(
                            DataQualityIssueRow.exchange == exchange,
                            DataQualityIssueRow.symbol == symbol,
                            DataQualityIssueRow.timeframe == timeframe,
                            DataQualityIssueRow.kind == "invalid",
                        )
                    )
                    if isinstance(issue.details["row"], dict)
                }
                for item in items:
                    c = item.candle
                    label = f"{symbol} open_ms={c.open_ms}"
                    row = s.execute(
                        select(CandleRow).where(
                            CandleRow.exchange == exchange,
                            CandleRow.symbol == symbol,
                            CandleRow.timeframe == timeframe,
                            CandleRow.open_ms == c.open_ms,
                        )
                    ).scalar_one_or_none()
                    if row is not None and _row_values(row) == candle_values(c):
                        n_same += 1
                        continue
                    if (row is not None) != (item.action == "replaced"):
                        raise AktEngineError(f"cannot apply {item.action!r} correction: {label}")
                    original: dict[str, Any]
                    if row is not None:
                        original = {
                            "row": _to_candle(row).model_dump(mode="json"),
                            "source_kind": row.source_kind,
                            "source_ref": row.source_ref,
                            "ingested_at": row.ingested_at.isoformat(),
                            "quality_flags": row.quality_flags,
                        }
                        n_replaced += 1
                    else:
                        issue = rejected.get(c.open_ms)
                        if issue is None:
                            raise AktEngineError(f"no rejected source row to restore: {label}")
                        original = {**issue.details, "issue_id": issue.id}
                        row = CandleRow(
                            exchange=exchange,
                            symbol=symbol,
                            timeframe=timeframe,
                            open_ms=c.open_ms,
                        )
                        s.add(row)
                        n_new += 1
                    row.close_ms = c.close_ms
                    row.open, row.high, row.low, row.close = c.open, c.high, c.low, c.close
                    row.volume, row.quote_volume, row.trades = c.volume, c.quote_volume, c.trades
                    row.taker_buy_base, row.taker_buy_quote = c.taker_buy_base, c.taker_buy_quote
                    row.source_kind, row.source_ref = "archive_daily", item.source_ref
                    row.quality_flags = ",".join(item.flags)
                    row.ingested_at = at
                    s.add(
                        DataQualityIssueRow(
                            recorded_at=at,
                            exchange=exchange,
                            symbol=symbol,
                            timeframe=timeframe,
                            kind="correction",
                            open_ms=c.open_ms,
                            end_ms=c.close_ms,
                            details={
                                "revision": ref,
                                "reason": reason,
                                "original": original,
                                "correction": item.model_dump(mode="json"),
                            },
                        )
                    )
                content = json.dumps([i.model_dump(mode="json") for i in items], sort_keys=True)
                s.add(
                    DatasetRevisionRow(
                        recorded_at=at,
                        exchange=exchange,
                        symbol=symbol,
                        timeframe=timeframe,
                        kind="repair",
                        ref=ref,
                        sha256=hashlib.sha256(content.encode()).hexdigest(),
                        period_start_ms=min(i.candle.open_ms for i in items),
                        period_end_ms=max(i.candle.open_ms for i in items),
                        inserted=n_new,
                        identical=n_same,
                        conflicts=n_replaced,
                        invalid=0,
                        status="completed",
                    )
                )
                inserted, identical = inserted + n_new, identical + n_same
                replaced += n_replaced
            return UpsertResult(inserted=inserted, identical=identical, conflicts=replaced)

        return await self._db.write(write)

    async def flag_counts(self) -> dict[str, int]:
        def query(s: Session) -> dict[str, int]:
            rows = s.execute(
                select(CandleRow.quality_flags, func.count())
                .where(CandleRow.quality_flags.is_not(None))
                .group_by(CandleRow.quality_flags)
            )
            return {str(flags): count for flags, count in rows}

        return await self._db.read(query)

    async def revision_completed(self, ref: str) -> bool:
        def query(s: Session) -> bool:
            row = s.execute(
                select(DatasetRevisionRow.id).where(
                    DatasetRevisionRow.ref == ref, DatasetRevisionRow.status == "completed"
                )
            ).first()
            return row is not None

        return await self._db.read(query)

    async def open_times(
        self, exchange: str, symbol: str, timeframe: str, *, start_ms: int, end_ms: int
    ) -> list[int]:
        def query(s: Session) -> list[int]:
            stmt: Select[Any] = (
                select(CandleRow.open_ms)
                .where(
                    CandleRow.exchange == exchange,
                    CandleRow.symbol == symbol,
                    CandleRow.timeframe == timeframe,
                    CandleRow.open_ms >= start_ms,
                    CandleRow.open_ms <= end_ms,
                )
                .order_by(CandleRow.open_ms)
            )
            return list(s.scalars(stmt))

        return await self._db.read(query)

    async def last_open_ms(self, exchange: str, symbol: str, timeframe: str) -> int | None:
        def query(s: Session) -> int | None:
            return s.execute(
                select(func.max(CandleRow.open_ms)).where(
                    CandleRow.exchange == exchange,
                    CandleRow.symbol == symbol,
                    CandleRow.timeframe == timeframe,
                )
            ).scalar_one()

        return await self._db.read(query)

    async def get_candle(
        self, exchange: str, symbol: str, timeframe: str, open_ms: int
    ) -> Candle | None:
        def query(s: Session) -> Candle | None:
            row = s.execute(
                select(CandleRow).where(
                    CandleRow.exchange == exchange,
                    CandleRow.symbol == symbol,
                    CandleRow.timeframe == timeframe,
                    CandleRow.open_ms == open_ms,
                )
            ).scalar_one_or_none()
            return None if row is None else _to_candle(row)

        return await self._db.read(query)

    async def count(self, exchange: str, symbol: str, timeframe: str) -> int:
        def query(s: Session) -> int:
            return s.execute(
                select(func.count()).where(
                    CandleRow.exchange == exchange,
                    CandleRow.symbol == symbol,
                    CandleRow.timeframe == timeframe,
                )
            ).scalar_one()

        return await self._db.read(query)

    async def coverage(
        self, exchange: str, symbol: str, timeframe: str
    ) -> tuple[int | None, int | None, int]:
        def query(s: Session) -> tuple[int | None, int | None, int]:
            row = s.execute(
                select(
                    func.min(CandleRow.open_ms),
                    func.max(CandleRow.open_ms),
                    func.count(),
                ).where(
                    CandleRow.exchange == exchange,
                    CandleRow.symbol == symbol,
                    CandleRow.timeframe == timeframe,
                )
            ).one()
            return (
                int(row[0]) if row[0] is not None else None,
                (int(row[1]) if row[1] is not None else None),
                int(row[2]),
            )

        return await self._db.read(query)

    async def record_gaps(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        *,
        start_ms: int,
        end_ms: int,
        at: datetime,
    ) -> list[tuple[int, int]]:
        """Detect gaps between stored bars. Records them; never fills them."""
        step = timeframe_ms(timeframe)
        assert step is not None
        opens = await self.open_times(exchange, symbol, timeframe, start_ms=start_ms, end_ms=end_ms)
        gaps = find_gaps(opens, step)

        def write(s: Session) -> None:
            s.execute(
                delete(DataQualityIssueRow).where(
                    DataQualityIssueRow.exchange == exchange,
                    DataQualityIssueRow.symbol == symbol,
                    DataQualityIssueRow.timeframe == timeframe,
                    DataQualityIssueRow.kind == "gap",
                )
            )
            for first, last in gaps:
                s.add(
                    DataQualityIssueRow(
                        recorded_at=at,
                        exchange=exchange,
                        symbol=symbol,
                        timeframe=timeframe,
                        kind="gap",
                        open_ms=first,
                        end_ms=last,
                        details={"bars_missing": (last - first) // step + 1},
                    )
                )

        await self._db.write(write)
        return gaps

    async def issue_counts(self) -> dict[str, int]:
        def query(s: Session) -> dict[str, int]:
            rows = s.execute(
                select(DataQualityIssueRow.kind, func.count()).group_by(DataQualityIssueRow.kind)
            )
            return {kind: count for kind, count in rows}

        return await self._db.read(query)
