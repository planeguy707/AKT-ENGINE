import asyncio
from datetime import timedelta

import httpx
import pytest

from akt_engine.api.app import create_app
from akt_engine.app.backend import Backend
from akt_engine.app.backend_main import build_server, ensure_api_token
from akt_engine.contracts.api import HealthReport
from akt_engine.core.clock import SimulatedClock
from akt_engine.core.config import AktEngineConfig
from akt_engine.core.errors import ConfigError
from akt_engine.core.secrets import EnvSecretStore, MemorySecretStore
from akt_engine.storage.database import Database
from akt_engine.storage.repositories import EventStore

pytestmark = pytest.mark.integration

TOKEN = "t" * 43


async def test_restart_preserves_event_log(config: AktEngineConfig, clock: SimulatedClock) -> None:
    for _ in range(2):
        backend = Backend(config, clock)
        await backend.start()
        clock.advance(timedelta(seconds=5))
        await backend.stop("test")

    db = Database.sqlite(config.db_path)
    try:
        events = await EventStore(db).list()
    finally:
        db.close()
    assert [e.event_type for e in events] == ["SystemStarted", "SystemStopped"] * 2
    assert events[1].payload == {"reason": "test", "uptime_s": 5.0}
    assert events[0].payload["config_fingerprint"] == config.fingerprint()


async def test_health_degrades_when_heartbeat_is_stale(
    config: AktEngineConfig, clock: SimulatedClock
) -> None:
    backend = Backend(config, clock)
    await backend.start()
    try:
        assert (await backend.health()).status == "ok"
        clock.advance(timedelta(seconds=10 * config.backend.heartbeat_interval_s))
        report = await backend.health()
        assert report.status == "degraded"
        assert report.database == "ok"
    finally:
        await backend.stop()


async def test_backend_cannot_start_twice(config: AktEngineConfig) -> None:
    backend = Backend(config)
    await backend.start()
    try:
        with pytest.raises(RuntimeError):
            await backend.start()
    finally:
        await backend.stop()
    await backend.stop()  # second stop is a no-op


def test_api_token_generated_once_and_env_store_refuses() -> None:
    store = MemorySecretStore()
    token = ensure_api_token(store)
    assert len(token) >= 32
    assert ensure_api_token(store) == token
    with pytest.raises(ConfigError):
        ensure_api_token(EnvSecretStore({}))


async def test_api_requires_bearer_token(clock: SimulatedClock) -> None:
    async def health() -> HealthReport:
        return HealthReport(
            status="ok",
            version="0.1.0",
            execution_mode="paper",
            started_at=clock.now(),
            uptime_s=0,
            database="ok",
            last_heartbeat_at=None,
        )

    transport = httpx.ASGITransport(app=create_app(health, TOKEN))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        assert (await client.get("/health")).status_code == 401
        wrong = {"Authorization": "Bearer wrong"}
        assert (await client.get("/health", headers=wrong)).status_code == 401
        no_scheme = {"Authorization": TOKEN}
        assert (await client.get("/health", headers=no_scheme)).status_code == 401
        ok = await client.get("/health", headers={"Authorization": f"Bearer {TOKEN}"})
        assert ok.status_code == 200 and ok.json()["status"] == "ok"
        for path in ("/docs", "/openapi.json", "/redoc"):
            assert (await client.get(path)).status_code in (401, 404)


def test_api_rejects_short_tokens() -> None:
    async def health() -> HealthReport:
        raise AssertionError

    with pytest.raises(ValueError):
        create_app(health, "short")


async def test_http_server_end_to_end(config: AktEngineConfig, free_port: int) -> None:
    config = config.model_copy(update={"api": config.api.model_copy(update={"port": free_port})})
    server, _ = build_server(config, MemorySecretStore({"api_token": TOKEN}))
    task = asyncio.create_task(server.serve())
    try:
        for _ in range(200):
            if server.started:
                break
            await asyncio.sleep(0.025)
        assert server.started
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{free_port}") as client:
            assert (await client.get("/health")).status_code == 401
            resp = await client.get("/health", headers={"Authorization": f"Bearer {TOKEN}"})
        assert resp.status_code == 200
        report = HealthReport.model_validate(resp.json())
        assert report.status == "ok" and report.execution_mode == "paper"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)

    db = Database.sqlite(config.db_path)
    try:
        types = [e.event_type for e in await EventStore(db).list()]
    finally:
        db.close()
    assert types == ["SystemStarted", "SystemStopped"]  # lifespan shutdown ran
