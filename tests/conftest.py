import socket
from datetime import UTC, datetime
from pathlib import Path

import pytest

from akt_engine.core.clock import SimulatedClock
from akt_engine.core.config import AktEngineConfig, load_config

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def clock() -> SimulatedClock:
    return SimulatedClock(datetime(2026, 1, 1, tzinfo=UTC))


@pytest.fixture
def config(tmp_path: Path) -> AktEngineConfig:
    cfg = load_config(ROOT / "config", environ={"AKT_ENGINE_DATA_DIR": str(tmp_path / "data")})
    # Default gate tests never open live market-data sockets.
    md = cfg.market_data.model_copy(update={"enabled": False})
    return cfg.model_copy(
        update={
            "logging": cfg.logging.model_copy(update={"file_enabled": False}),
            "market_data": md,
        }
    )


@pytest.fixture
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port
