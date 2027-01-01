# AKT Engine Database Schema

Status: authoritative. Last updated: 2027-01-01 (Phase 2). Migration head: `0002`.

## 1. Storage layout

| Store | Location | Purpose |
|---|---|---|
| Operational DB | `data/akt_engine.db` (SQLite, WAL) | System state, events, signals, decisions, ledger |
| Research DB | `data/research.db` (Phase 13) | Experiments, trial counts, proposals; separate file so research never contends for the operational writer lock |
| Historical candles | `candles` table in the operational DB (ADR-020; Parquet was dropped) | Validated history from `data.binance.vision` plus REST and live bars, with per-row provenance. Backtest dataset manifests (Phase 4) hash a query over this table |
| Logs | `data/logs/akt_engine.jsonl` | JSON lines, rotated 10 MB × 5 |

## 2. Conventions

- SQLAlchemy 2.0 models in `akt_engine.storage.models`; migrations in `akt_engine.storage.migrations`
  (Alembic, batch mode for SQLite). Models and migrations must match (test enforced).
- Connection pragmas: `journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`,
  `busy_timeout=5000`.
- Single writer: all writes run on one dedicated thread, one transaction per call.
- Time: `UTCDateTime` accepts only aware datetimes and returns aware UTC. Market data timestamps
  are int64 epoch milliseconds (Binance convention).
- Money and quantities: `DecimalText` (TEXT on SQLite, NUMERIC(38,18) on PostgreSQL). Floats are
  rejected. Do not sort or compute on these columns in SQL on SQLite.
- IDs: `Uuid` type (CHAR(32) on SQLite, native on PostgreSQL).
- Constraint naming convention is fixed in `models.py` for deterministic migrations.
- No SQLite-only SQL. PostgreSQL migration test in Phase 15.

## 3. Tables (implemented, migration 0001)

### `event_log` (append-only)
| Column | Type | Notes |
|---|---|---|
| seq | INTEGER PK autoincrement | Total order of publication |
| event_id | UUID UNIQUE | Duplicate publication rejected |
| event_type | VARCHAR(64) idx | |
| schema_version | INTEGER | |
| occurred_at | UTCDateTime | Source time |
| observed_at | UTCDateTime idx | AKT Engine time |
| correlation_id | UUID idx | |
| causation_id | UUID null | |
| source_module | VARCHAR(64) | |
| payload | JSON | Validated payload |
| dispatched | BOOLEAN idx, default false | True once every handler succeeded; false rows are replayed at startup (ARCHITECTURE §6.1) |
| dispatch_attempts | INTEGER, default 0 | Added in 0002. Failed delivery attempts |
| dead_lettered | BOOLEAN, default false | Added in 0002. Set after `max_attempts` failures (ADR-022); excluded from replay |

Permitted updates on `event_log`: `dispatched`, `dispatch_attempts`, `dead_lettered`. No deletes.

### `audit_log`
`id` PK, `recorded_at` (idx), `actor`, `action` (idx), `details` JSON, `correlation_id` null.
Security-relevant actions: approvals, config/risk changes, provider approvals, qualification runs.

### `system_state`
`key` PK (VARCHAR 128), `value` JSON, `updated_at`. Example: `backend.heartbeat_at`.

### `idempotency_keys`
`key` PK (VARCHAR 200), `scope` (idx), `created_at`, `result_ref` null.
`claim()` returns true exactly once per key. Handlers use `claim_key(session, ...)` inside
their own write transaction so the claim and the guarded effect commit together.

Note: migration `0001` was amended in Phase 1.1 (added `event_log.dispatched`) before the first
commit; no database had been deployed. From the first commit on, migrations are append-only.

## 3b. Market data tables (implemented, migrations 0002 and 0003)

Market timestamps are int64 epoch milliseconds (UTC). Prices and volumes are `DecimalText`.
Historical archive rows and live rows share one format (`canonical_decimal`), compared with REST
for every archive bar; the 38 differing bars are listed in ADR-024 and were repaired by ADR-025.

### `instruments`
`exchange`, `symbol` (unique together), `base_asset`, `quote_asset`, `status`, `tick_size`,
`step_size`, `min_notional`, `updated_at`. Spot filters from public `exchangeInfo`.

### `candles`
| Column | Notes |
|---|---|
| exchange, symbol, timeframe, open_ms | Unique together (idempotent upsert key) |
| close_ms | Must equal `open_ms + timeframe - 1` (validator), except on bars flagged `irregular_close` |
| open, high, low, close, volume, quote_volume | Decimal |
| trades, taker_buy_base, taker_buy_quote | Binance kline fields |
| source_kind, source_ref | `archive_monthly`, `archive_daily`, `rest`, `ws`; archive URL or request range |
| ingested_at | AKT Engine time |
| quality_flags | Migration 0003. Comma-separated `corrected`, `restored`, `irregular_close`, `late_trades`; null means stored as published |

Insert-only, except for the verified repair of ADR-025. A later row with the same key and identical values is counted and ignored; a row
with different values keeps the first and logs a `conflict` issue. Invalid rows are never stored.

### `data_quality_issues`
`id`, `recorded_at`, `exchange`, `symbol`, `timeframe`, `kind` (`gap`, `invalid`, `conflict`, `correction`),
`open_ms`, `end_ms` (both nullable; null for `invalid`, whose rejected row and reasons are in `details`), `details` JSON. Gaps are recorded, never filled. Re-running gap
detection replaces the prior gap rows for the symbol instead of duplicating them. A `correction` holds
the full original row and the evidence for the new one.

### `dataset_revisions`
`id`, `exchange`, `symbol`, `timeframe`, `kind`, `ref` (archive URL or request range), `sha256`
(archives), `period_start_ms`, `period_end_ms`, `inserted`, `identical`, `conflicts`,
`invalid`, `status` (`completed` | `failed`), `recorded_at`. Backfill skips refs that
already have a completed revision, which is how it resumes. Kind `repair` records corrections:
`inserted` counts restored bars, `conflicts` counts replaced bars, `sha256` covers the corrections.

## 4. Planned tables

| Table | Phase | Purpose |
|---|---|---|
| strategy_versions | 3 | Versioned strategy configs with hash and approval mode |
| signals | 3 | Deterministic `signal_id`, eligibility verdict and inputs |
| backtest_runs | 4 | Dataset manifest hash, split, parameters, metrics, trial count |
| risk_decisions | 5 | Every rule result per intent |
| ledger_entries | 5-6 | Double-entry: account, asset, amount (Decimal), fx rate, ref |
| order_intents, fills | 6 | Paper orders with idempotency keys |
| portfolio_snapshots | 6 | Per portfolio (`main`, `math_only`) |
| ai_calls | 7 | Provider, model, purpose, usage (input/cached/output/reasoning tokens, search calls/sources), cost, latency, status |
| budget_ledger | 7 | Reservations and settlements per category |
| ai_model_qualifications | 7 | Model, role, test-set version, metrics, pass/fail |
| intel_items, intel_claims | 8 | Items, extracted claims, verification status, credibility |
| analyst_reports | 9 | Structured reports with cited evidence IDs |
| opportunities | 9-10 | State machine with optimistic `version` |
| manager_decisions | 10 | Including shadow decisions (flagged) |
| approval_requests | 11 | request_id, expiry, state, responder, Telegram update_id |
