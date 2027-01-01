import argparse
import asyncio
import sys
from datetime import UTC, datetime

import httpx

from akt_engine import __version__
from akt_engine.core.clock import SystemClock, from_epoch_ms
from akt_engine.core.config import load_config
from akt_engine.core.errors import AktEngineError
from akt_engine.market_data.backfill import Backfiller
from akt_engine.market_data.binance import BinancePublic
from akt_engine.market_data.http import RateLimitedClient
from akt_engine.market_data.repair import Repairer
from akt_engine.market_data.store import MarketStore
from akt_engine.storage.database import Database


def _config_check() -> int:
    config = load_config()
    print(f"config OK  fingerprint={config.fingerprint()[:16]}")
    print(f"  execution_mode = {config.execution_mode}")
    print(f"  data_dir       = {config.data_dir}")
    print(f"  api            = {config.api.host}:{config.api.port}")
    print(f"  market_data    = {config.market_data.exchange} {config.market_data.timeframe}")
    print(f"  symbols        = {', '.join(config.market_data.symbols)}")
    print(f"  history_start  = {config.market_data.history_start.isoformat()}")
    print(f"  x.mode         = {config.intelligence.x.mode}")
    return 0


def _db_upgrade() -> int:
    db = Database.sqlite(load_config().db_path)
    try:
        db.migrate()
    finally:
        db.close()
    print("database is at the latest migration")
    return 0


async def _data_backfill() -> int:
    config = load_config()
    db = Database.sqlite(config.db_path)
    db.migrate()
    clock = SystemClock()
    client = httpx.AsyncClient(timeout=60.0, headers={"User-Agent": "akt-engine/0.2"})
    try:
        http = RateLimitedClient(
            client, clock, max_weight_per_minute=config.market_data.max_weight_per_minute
        )
        api = BinancePublic(http, config.market_data)
        store = MarketStore(db)
        report = await Backfiller(api, store, config.market_data, clock).run()
    finally:
        await client.aclose()
        db.close()
    print(f"backfill done  archives={report.archives_done} skipped={report.archives_skipped}")
    for symbol, result in report.symbols.items():
        gaps = report.gaps.get(symbol, [])
        print(
            f"  {symbol}: inserted={result.inserted} identical={result.identical} "
            f"conflicts={result.conflicts} invalid={result.invalid} gap_ranges={len(gaps)}"
        )
    return 0


async def _data_repair() -> int:
    config = load_config()
    db = Database.sqlite(config.db_path)
    db.migrate()
    clock = SystemClock()
    client = httpx.AsyncClient(timeout=120.0, headers={"User-Agent": "akt-engine/0.2"})
    try:
        http = RateLimitedClient(
            client, clock, max_weight_per_minute=config.market_data.max_weight_per_minute
        )
        api = BinancePublic(http, config.market_data)
        result = await Repairer(api, MarketStore(db), config.market_data, clock).run()
    finally:
        await client.aclose()
        db.close()
    if result is None:
        print("repair already applied")
    else:
        print(
            f"repair done  replaced={result.conflicts} restored={result.inserted} "
            f"already_correct={result.identical}"
        )
    await _data_verify()  # refresh the gap records
    return 0


async def _data_status() -> int:
    config = load_config()
    db = Database.sqlite(config.db_path)
    db.migrate()
    store = MarketStore(db)
    try:
        for symbol in config.market_data.symbols:
            first, last, count = await store.coverage(
                config.market_data.exchange, symbol, config.market_data.timeframe
            )
            first_s = from_epoch_ms(first).isoformat() if first is not None else "-"
            last_s = from_epoch_ms(last).isoformat() if last is not None else "-"
            print(f"{symbol}: bars={count} first={first_s} last={last_s}")
        issues = await store.issue_counts()
        print(f"quality issues: {issues or '{}'}")
        print(f"flagged bars: {await store.flag_counts() or '{}'}")
        size = config.db_path.stat().st_size if config.db_path.exists() else 0
        print(f"db path: {config.db_path}  size_bytes={size}")
    finally:
        db.close()
    return 0


async def _data_verify() -> int:
    config = load_config()
    db = Database.sqlite(config.db_path)
    db.migrate()
    store = MarketStore(db)
    clock = SystemClock()
    try:
        end = clock.now().date()
        start = config.market_data.history_start
        start_ms = int(datetime(start.year, start.month, start.day, tzinfo=UTC).timestamp() * 1000)
        end_ms = (
            int(datetime(end.year, end.month, end.day, tzinfo=UTC).timestamp() * 1000) - 3_600_000
        )
        bad = 0
        for symbol in config.market_data.symbols:
            gaps = await store.record_gaps(
                config.market_data.exchange,
                symbol,
                config.market_data.timeframe,
                start_ms=start_ms,
                end_ms=end_ms,
                at=clock.now(),
            )
            count = await store.count(
                config.market_data.exchange, symbol, config.market_data.timeframe
            )
            print(f"{symbol}: bars={count} gap_ranges={len(gaps)}")
            bad += len(gaps)
        return 1 if bad else 0
    finally:
        db.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="akt-engine", description="AKT Engine paper trading")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("version", help="print version")
    sub.add_parser("config", help="configuration").add_subparsers(
        dest="action", required=True
    ).add_parser("check", help="validate configuration")
    sub.add_parser("db", help="database").add_subparsers(dest="action", required=True).add_parser(
        "upgrade", help="apply migrations"
    )
    data = sub.add_parser("data", help="market data").add_subparsers(dest="action", required=True)
    data.add_parser("backfill", help="download and store historical candles")
    data.add_parser("repair", help="apply verified corrections to known bad bars (ADR-024)")
    data.add_parser("status", help="show candle coverage")
    data.add_parser("verify", help="re-scan for gaps (never fills them)")
    sub.add_parser("backend", help="run the backend (same as akt-engine-backend)")
    args = parser.parse_args(argv)

    try:
        if args.command == "version":
            print(__version__)
            return 0
        if args.command == "config":
            return _config_check()
        if args.command == "db":
            return _db_upgrade()
        if args.command == "data":
            if args.action == "backfill":
                return asyncio.run(_data_backfill())
            if args.action == "repair":
                return asyncio.run(_data_repair())
            if args.action == "status":
                return asyncio.run(_data_status())
            if args.action == "verify":
                return asyncio.run(_data_verify())
        from akt_engine.app.backend_main import main as backend_main

        return backend_main()
    except AktEngineError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
