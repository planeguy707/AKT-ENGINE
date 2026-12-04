# NEXUS Database Schema

Status: authoritative. Last updated: 2026-12-03 (Phase 1). Migration head: `0001`.

## 1. Storage layout

| Store | Location | Purpose |
|---|---|---|
| Operational DB | `data/nexus.db` (SQLite, WAL) | System state, events, signals, decisions, ledger |
| Research DB | `data/research.db` (Phase 13) | Experiments, trial counts, proposals; separate file so research never contends for the operational writer lock |
| Historical candles | `data/parquet/{symbol}/{interval}/{year}.parquet` (Phase 2) | Immutable validated history from `data.binance.vision`; each backtest dataset has a manifest with a content hash |
| Logs | `data/logs/nexus.jsonl` | JSON lines, rotated 10 MB × 5 |

## 2. Conventions

- SQLAlchemy 2.0 models in `nexus.storage.models`; migrations in `nexus.storage.migrations`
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
| observed_at | UTCDateTime idx | NEXUS time |
| correlation_id | UUID idx | |
| causation_id | UUID null | |
| source_module | VARCHAR(64) | |
| payload | JSON | Validated payload |
| dispatched | BOOLEAN idx, default false | True once every handler succeeded; false rows are replayed at startup (ARCHITECTURE §6.1) |

The only permitted update on `event_log` is setting `dispatched = true`. No deletes.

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

## 4. Planned tables

| Table | Phase | Purpose |
|---|---|---|
| instruments | 2 | Symbols with exchange filters (lot, tick, min notional) |
| candles_live | 2 | Recent closed bars from the live stream |
| data_quality_issues | 2 | Gaps, duplicates, invalid bars |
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
