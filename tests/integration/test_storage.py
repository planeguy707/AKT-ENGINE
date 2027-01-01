from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config as AlembicConfig
from alembic.migration import MigrationContext
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import Column, Integer, MetaData, Table, insert, inspect, select, text

from akt_engine.contracts.catalog import default_registry
from akt_engine.contracts.system import SystemStarted
from akt_engine.core.clock import SimulatedClock
from akt_engine.storage.database import MIGRATIONS_DIR, Database
from akt_engine.storage.models import Base
from akt_engine.storage.repositories import AuditLog, EventStore, IdempotencyKeys, SystemState
from akt_engine.storage.types import DecimalText, UTCDateTime

pytestmark = pytest.mark.integration


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database.sqlite(tmp_path / "test.db")
    database.migrate()
    yield database  # type: ignore[misc]
    database.close()


def test_sqlite_pragmas_applied(db: Database) -> None:
    with db.engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        assert conn.execute(text("PRAGMA synchronous")).scalar() == 1  # NORMAL
        assert conn.execute(text("PRAGMA busy_timeout")).scalar() == 5000


def test_migrations_match_models(db: Database) -> None:
    with db.engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        assert compare_metadata(ctx, Base.metadata) == []


def test_migration_downgrade_and_reupgrade(db: Database) -> None:
    cfg = AlembicConfig()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    with db.engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "base")
    assert set(inspect(db.engine).get_table_names()) <= {"alembic_version"}
    db.migrate()
    db.migrate()  # idempotent
    assert {"event_log", "audit_log", "system_state", "idempotency_keys"} <= set(
        inspect(db.engine).get_table_names()
    )


# --- column types ------------------------------------------------------------------------

_probe = MetaData()
_probe_table = Table(
    "probe",
    _probe,
    Column("id", Integer, primary_key=True),
    Column("amount", DecimalText),
    Column("at", UTCDateTime),
)


@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], max_examples=200)
@given(st.decimals(min_value=-(10**20), max_value=10**20, places=18))
def test_decimal_text_roundtrip_is_exact(db: Database, value: Decimal) -> None:
    _probe.create_all(db.engine)
    with db.engine.begin() as conn:
        row_id = conn.execute(insert(_probe_table).values(amount=value)).inserted_primary_key[0]
        stored = conn.execute(
            select(_probe_table.c.amount).where(_probe_table.c.id == row_id)
        ).scalar_one()
    assert stored == value


def test_decimal_text_rejects_float(db: Database) -> None:
    _probe.create_all(db.engine)
    with pytest.raises(Exception, match="finite Decimal"), db.engine.begin() as conn:
        conn.execute(insert(_probe_table).values(amount=0.1))


def test_utc_datetime_roundtrip_and_naive_rejection(db: Database) -> None:
    _probe.create_all(db.engine)
    cet = timezone(timedelta(hours=1))
    with db.engine.begin() as conn:
        conn.execute(insert(_probe_table).values(id=1, at=datetime(2026, 1, 1, 1, tzinfo=cet)))
        stored = conn.execute(select(_probe_table.c.at)).scalar_one()
    assert stored == datetime(2026, 1, 1, tzinfo=UTC)
    assert stored.tzinfo is UTC
    with pytest.raises(Exception, match="naive"), db.engine.begin() as conn:
        conn.execute(insert(_probe_table).values(id=2, at=datetime(2026, 1, 1)))  # noqa: DTZ001


# --- repositories ------------------------------------------------------------------------


async def test_event_store_roundtrip(db: Database, clock: SimulatedClock) -> None:
    registry = default_registry()
    env = registry.create(
        SystemStarted(version="0.1.0", config_fingerprint="b" * 64, execution_mode="paper"),
        source_module="test",
        clock=clock,
    )
    store = EventStore(db)
    await store.append(env)
    assert await store.count() == 1
    [loaded] = await store.list(correlation_id=env.correlation_id)
    assert loaded == env
    registry.validate(loaded)
    with pytest.raises(Exception, match="UNIQUE"):
        await store.append(env)  # an event can be logged only once


async def test_system_state_upsert(db: Database, clock: SimulatedClock) -> None:
    state = SystemState(db)
    assert await state.get("k") is None
    await state.set("k", {"a": 1}, at=clock.now())
    await state.set("k", {"a": 2}, at=clock.now())
    assert await state.get("k") == {"a": 2}


async def test_idempotency_claim_once(db: Database, clock: SimulatedClock) -> None:
    keys = IdempotencyKeys(db)
    assert await keys.claim("order:1", scope="paper_order", at=clock.now()) is True
    assert await keys.claim("order:1", scope="paper_order", at=clock.now()) is False


async def test_audit_log_record(db: Database, clock: SimulatedClock) -> None:
    await AuditLog(db).record(at=clock.now(), actor="cli", action="test", details={"x": 1})
    with db.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar() == 1


async def test_failed_write_rolls_back(db: Database, clock: SimulatedClock) -> None:
    state = SystemState(db)

    def broken(session: object) -> None:
        state_row_sql = text(
            "INSERT INTO system_state (key, value, updated_at) VALUES ('x', '1', '2026-01-01')"
        )
        session.execute(state_row_sql)  # type: ignore[attr-defined]
        raise RuntimeError("fail after write")

    with pytest.raises(RuntimeError):
        await db.write(broken)
    assert await state.get("x") is None
