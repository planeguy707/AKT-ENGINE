"""market data tables and event delivery attempts

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import akt_engine.storage.types

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("event_log", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("dispatch_attempts", sa.Integer(), server_default="0", nullable=False)
        )
        batch_op.add_column(
            sa.Column("dead_lettered", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch_op.create_index(
            batch_op.f("ix_event_log_dead_lettered"), ["dead_lettered"], unique=False
        )

    op.create_table(
        "instruments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("base_asset", sa.String(length=16), nullable=False),
        sa.Column("quote_asset", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("tick_size", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("step_size", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("min_notional", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column(
            "updated_at", akt_engine.storage.types.UTCDateTime(timezone=True), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_instruments")),
        sa.UniqueConstraint("exchange", "symbol", name=op.f("uq_instruments_exchange")),
    )
    with op.batch_alter_table("instruments", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_instruments_exchange"), ["exchange"], unique=False)
        batch_op.create_index(batch_op.f("ix_instruments_symbol"), ["symbol"], unique=False)

    op.create_table(
        "candles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("open_ms", sa.BigInteger(), nullable=False),
        sa.Column("close_ms", sa.BigInteger(), nullable=False),
        sa.Column("open", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("high", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("low", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("close", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("volume", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("quote_volume", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("trades", sa.Integer(), nullable=False),
        sa.Column("taker_buy_base", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("taker_buy_quote", akt_engine.storage.types.DecimalText(), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("source_ref", sa.String(length=512), nullable=False),
        sa.Column(
            "ingested_at", akt_engine.storage.types.UTCDateTime(timezone=True), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_candles")),
        sa.UniqueConstraint(
            "exchange", "symbol", "timeframe", "open_ms", name=op.f("uq_candles_exchange")
        ),
    )
    with op.batch_alter_table("candles", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_candles_open_ms"), ["open_ms"], unique=False)
        batch_op.create_index(batch_op.f("ix_candles_symbol"), ["symbol"], unique=False)

    op.create_table(
        "data_quality_issues",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "recorded_at", akt_engine.storage.types.UTCDateTime(timezone=True), nullable=False
        ),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("open_ms", sa.BigInteger(), nullable=True),
        sa.Column("end_ms", sa.BigInteger(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_data_quality_issues")),
    )
    with op.batch_alter_table("data_quality_issues", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_data_quality_issues_kind"), ["kind"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_data_quality_issues_recorded_at"), ["recorded_at"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_data_quality_issues_symbol"), ["symbol"], unique=False)

    op.create_table(
        "dataset_revisions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "recorded_at", akt_engine.storage.types.UTCDateTime(timezone=True), nullable=False
        ),
        sa.Column("exchange", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("timeframe", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("ref", sa.String(length=512), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("period_start_ms", sa.BigInteger(), nullable=False),
        sa.Column("period_end_ms", sa.BigInteger(), nullable=False),
        sa.Column("inserted", sa.Integer(), nullable=False),
        sa.Column("identical", sa.Integer(), nullable=False),
        sa.Column("conflicts", sa.Integer(), nullable=False),
        sa.Column("invalid", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_revisions")),
    )
    with op.batch_alter_table("dataset_revisions", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_dataset_revisions_recorded_at"), ["recorded_at"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_dataset_revisions_ref"), ["ref"], unique=False)
        batch_op.create_index(batch_op.f("ix_dataset_revisions_symbol"), ["symbol"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("dataset_revisions", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_dataset_revisions_symbol"))
        batch_op.drop_index(batch_op.f("ix_dataset_revisions_ref"))
        batch_op.drop_index(batch_op.f("ix_dataset_revisions_recorded_at"))
    op.drop_table("dataset_revisions")

    with op.batch_alter_table("data_quality_issues", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_data_quality_issues_symbol"))
        batch_op.drop_index(batch_op.f("ix_data_quality_issues_recorded_at"))
        batch_op.drop_index(batch_op.f("ix_data_quality_issues_kind"))
    op.drop_table("data_quality_issues")

    with op.batch_alter_table("candles", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_candles_symbol"))
        batch_op.drop_index(batch_op.f("ix_candles_open_ms"))
    op.drop_table("candles")

    with op.batch_alter_table("instruments", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_instruments_symbol"))
        batch_op.drop_index(batch_op.f("ix_instruments_exchange"))
    op.drop_table("instruments")

    with op.batch_alter_table("event_log", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_event_log_dead_lettered"))
        batch_op.drop_column("dead_lettered")
        batch_op.drop_column("dispatch_attempts")
