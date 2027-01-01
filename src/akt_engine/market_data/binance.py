"""Public, unauthenticated Binance Spot market data: REST, archive files. No API keys exist here."""

import hashlib
import json
from collections.abc import AsyncIterator
from datetime import date
from decimal import Decimal
from typing import Any

from akt_engine.contracts.market import Candle, Instrument
from akt_engine.core.config import MarketDataConfig
from akt_engine.core.errors import AktEngineError
from akt_engine.core.ids import timeframe_ms
from akt_engine.market_data.http import RateLimitedClient
from akt_engine.market_data.normalize import Invalid, parse_kline_row, parse_rows

KLINES_WEIGHT = 2
KLINES_LIMIT = 1000
EXCHANGE_INFO_WEIGHT = 20
TIME_WEIGHT = 1


class ChecksumMismatchError(AktEngineError):
    pass


class BinancePublic:
    def __init__(self, http: RateLimitedClient, config: MarketDataConfig) -> None:
        self._http = http
        self._cfg = config

    async def server_time_ms(self) -> int:
        response = await self._http.get(f"{self._cfg.rest_base_url}/api/v3/time", weight=1)
        assert response is not None
        return int(response.json()["serverTime"])

    async def instruments(self, symbols: tuple[str, ...]) -> list[Instrument]:
        response = await self._http.get(
            f"{self._cfg.rest_base_url}/api/v3/exchangeInfo",
            params={"symbols": json.dumps(list(symbols), separators=(",", ":"))},
            weight=EXCHANGE_INFO_WEIGHT,
        )
        assert response is not None
        result = []
        for s in response.json()["symbols"]:
            filters = {f["filterType"]: f for f in s["filters"]}
            notional = filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL") or {}
            result.append(
                Instrument(
                    exchange=self._cfg.exchange,
                    symbol=s["symbol"],
                    base_asset=s["baseAsset"],
                    quote_asset=s["quoteAsset"],
                    status=s["status"],
                    tick_size=Decimal(filters["PRICE_FILTER"]["tickSize"]),
                    step_size=Decimal(filters["LOT_SIZE"]["stepSize"]),
                    min_notional=Decimal(notional.get("minNotional", "0")),
                )
            )
        return result

    async def klines_range(
        self, symbol: str, start_open_ms: int, end_open_ms: int
    ) -> AsyncIterator[tuple[list[Candle], list[Invalid]]]:
        """Pages of closed bars with open time in [start_open_ms, end_open_ms]."""
        step = timeframe_ms(self._cfg.timeframe)
        assert step is not None
        cursor = start_open_ms
        while cursor <= end_open_ms:
            response = await self._http.get(
                f"{self._cfg.rest_base_url}/api/v3/klines",
                params={
                    "symbol": symbol,
                    "interval": self._cfg.timeframe,
                    "startTime": cursor,
                    "endTime": end_open_ms,
                    "limit": KLINES_LIMIT,
                },
                weight=KLINES_WEIGHT,
            )
            assert response is not None
            rows: list[list[Any]] = response.json()
            if not rows:
                return
            yield parse_rows(rows, self._cfg.exchange, symbol, self._cfg.timeframe)
            last_open = int(rows[-1][0])
            if len(rows) < KLINES_LIMIT:
                return
            cursor = last_open + step

    async def raw_kline(self, symbol: str, open_ms: int) -> Candle | None:
        """One bar exactly as REST reports it, without validation."""
        response = await self._http.get(
            f"{self._cfg.rest_base_url}/api/v3/klines",
            params={
                "symbol": symbol,
                "interval": self._cfg.timeframe,
                "startTime": open_ms,
                "endTime": open_ms,
            },
            weight=KLINES_WEIGHT,
        )
        assert response is not None
        rows: list[list[Any]] = response.json()
        if len(rows) != 1:
            return None
        return parse_kline_row(rows[0], self._cfg.exchange, symbol, self._cfg.timeframe)

    def monthly_url(self, symbol: str, year: int, month: int) -> str:
        tf = self._cfg.timeframe
        return (
            f"{self._cfg.archive_base_url}/data/spot/monthly/klines/{symbol}/{tf}/"
            f"{symbol}-{tf}-{year:04d}-{month:02d}.zip"
        )

    def daily_url(self, symbol: str, day: date) -> str:
        tf = self._cfg.timeframe
        return (
            f"{self._cfg.archive_base_url}/data/spot/daily/klines/{symbol}/{tf}/"
            f"{symbol}-{tf}-{day.isoformat()}.zip"
        )

    def agg_trades_url(self, symbol: str, day: date) -> str:
        return (
            f"{self._cfg.archive_base_url}/data/spot/daily/aggTrades/{symbol}/"
            f"{symbol}-aggTrades-{day.isoformat()}.zip"
        )

    async def archive_checksum(self, url: str) -> str | None:
        response = await self._http.get(f"{url}.CHECKSUM", missing_ok=True)
        if response is None:
            return None
        digest = response.text.split()[0].strip().lower()
        if len(digest) != 64:
            raise ChecksumMismatchError(f"malformed checksum file for {url}")
        return digest

    async def archive_file(self, url: str, expected_sha256: str) -> bytes | None:
        response = await self._http.get(url, missing_ok=True)
        if response is None:
            return None
        actual = hashlib.sha256(response.content).hexdigest()
        if actual != expected_sha256:
            raise ChecksumMismatchError(f"{url}: sha256 {actual} != published {expected_sha256}")
        return response.content
