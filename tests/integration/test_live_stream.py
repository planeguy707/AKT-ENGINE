import asyncio
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from akt_engine.bus import EventBus
from akt_engine.contracts.catalog import default_registry
from akt_engine.contracts.events import EventEnvelope
from akt_engine.core.clock import SimulatedClock
from akt_engine.core.config import MarketDataConfig
from akt_engine.market_data.store import MarketStore
from akt_engine.market_data.stream import LiveCollector
from akt_engine.storage.database import Database

pytestmark = pytest.mark.integration


class FakeWS:
    def __init__(self, messages: list[str]) -> None:
        self._messages = list(messages)
        self._i = 0

    async def recv(self) -> str:
        if self._i >= len(self._messages):
            await asyncio.sleep(3600)
            raise AssertionError("no more messages")
        msg = self._messages[self._i]
        self._i += 1
        return msg

    async def __aenter__(self) -> "FakeWS":
        return self

    async def __aexit__(self, *args: object) -> None:
        return None


def _kline_msg(*, closed: bool, open_ms: int = 1_700_006_400_000) -> str:
    return json.dumps(
        {
            "stream": "btcusdt@kline_1h",
            "data": {
                "e": "kline",
                "k": {
                    "t": open_ms,
                    "T": open_ms + 3_599_999,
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


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database.sqlite(tmp_path / "test.db")
    database.migrate()
    yield database  # type: ignore[misc]
    database.close()


async def test_only_closed_bars_stored_and_published(db: Database, clock: SimulatedClock) -> None:
    registry = default_registry()
    store = MarketStore(db)
    published: list[EventEnvelope] = []

    class Sink:
        async def append(self, envelope: EventEnvelope) -> None:
            published.append(envelope)

        async def mark_dispatched(self, event_id: Any) -> None:
            return None

        async def pending(self) -> list[EventEnvelope]:
            return []

        async def record_attempt(self, event_id: Any, *, max_attempts: int) -> tuple[int, bool]:
            return 0, False

    bus = EventBus(registry, Sink())
    cfg = MarketDataConfig(
        enabled=True,
        symbols=("BTCUSDT",),
        history_start=__import__("datetime").date(2020, 9, 1),
    )
    messages = [_kline_msg(closed=False), _kline_msg(closed=True), _kline_msg(closed=True)]

    def connect(url: str, **kwargs: Any) -> FakeWS:
        # websockets.connect is used as an async context manager, not awaited first.
        return FakeWS(messages)

    collector = LiveCollector(
        api=None,  # type: ignore[arg-type]
        store=store,
        bus=bus,
        config=cfg,
        clock=clock,
        connect=connect,
    )

    # Bypass catchup (needs API): run one session only.
    async def no_catchup() -> int:
        return 0

    collector.catchup = no_catchup  # type: ignore[method-assign]
    collector.start()
    for _ in range(50):
        if await store.count("binance", "BTCUSDT", "1h") >= 1 and published:
            break
        await asyncio.sleep(0.05)
    await collector.stop()

    assert await store.count("binance", "BTCUSDT", "1h") == 1
    assert len(published) == 1
    assert published[0].event_type == "MarketBarClosed"
    candle = await store.get_candle("binance", "BTCUSDT", "1h", 1_700_006_400_000)
    assert candle is not None and candle.close == Decimal("105")
