# AKT Engine Progress

Last updated: 2027-01-01.

## Current status

| Phase | Status |
|---|---|
| 1 Foundation and architecture | Complete (provisionally approved 2026-12-04) |
| 1.1 Verification and hardening | **Complete, awaiting user review**; baseline tag `v0.1.0-foundation` |
| 2 Market Data Bot | **Complete, awaiting user review**; tag `v0.2.0-market-data` |
| 3-15 | Not started |

## Before Phase 3: history repair (2027-01-01)

User decision: repair the defects of ADR-024. Method and evidence rule: ADR-025.

| Symbol | Bars before | Bars after | Replaced | Restored | Gap ranges after |
|---|---|---|---|---|---|
| BTCUSDT | 55,488 | 55,490 | 7 | 2 | 10 |
| ETHUSDT | 55,488 | 55,490 | 7 | 2 | 10 |
| XRPUSDT | 55,489 | 55,490 | 7 | 1 | 10 |
| SOLUSDT | 55,488 | 55,490 | 7 | 2 | 10 |
| EURUSDT | 55,488 | 55,490 | 10 | 2 | 10 |

- All 47 bars agree in the daily archive, REST and a rebuild from individual trades. One of them, BTCUSDT
  2021-12-24 04:00, needed a pinned exception for two trades stamped 10.5 s after the hour (ADR-025).
- Compared with a backup taken before the repair: 38 rows changed, 9 added, 0 lost, every other candle
  identical. All 38 original rows are recoverable from the correction records. Events untouched.
- The repair ran on a copy whose content hash matched the live database; the checked copy then became
  the live database. SQLite `integrity_check`: ok. A second run changes nothing.
- The remaining 50 gap ranges (10 per symbol) and 20 rejected rows are left as they are.

## Before Phase 3: rename to AKT Engine (2027-01-01)

The project was called NEXUS until this point. Names old and new: ADR-026. The phase reports below were
written under the former name and keep it; replace `nexus` with `akt-engine` in their commands.

Verification after the repair and the rename:
- Windows gate and Linux gate (Docker `python:3.12-slim`, clean copy): **136 passed, 2 skipped** on both.
  The opt-in network test passed on Windows. The opt-in keyring test was not run.
- The renamed backend was started on a copy of the database with a temporary token: `/health` ok, paper
  mode, live stream connected, requests without a token rejected.
- The lockfile differs only in the project's own name; no dependency version changed.

## Phase 2: Market Data Bot (2027-01-01)

The figures below are from before the repair above.

### Delivered
- Public, unauthenticated Binance Spot data only: REST, WebSocket, `data.binance.vision` archives.
  Verified limits and formats recorded in ADR-021; SQLite-only candle store in ADR-020; event
  dead-letter in ADR-022. Module overview: ARCHITECTURE §16. Schema: DATABASE_SCHEMA §3b
  (migration `0002`).
- `nexus data backfill | status | verify` CLI. Backend starts the live collector and reports
  `/health` as `degraded` on clock skew, stale symbols or a disconnected stream.
- Version 0.2.0. New runtime dependency: `websockets`; `httpx` moved from dev to runtime.

### Historical data (2020-09-01 00:00 to 2027-01-01 00:00 UTC, 1h bars)
| Symbol | Bars | Gap ranges | Archive bars equal to REST |
|---|---|---|---|
| BTCUSDT | 55,488 | 11 | 54,808 of 54,815 |
| ETHUSDT | 55,488 | 11 | 54,808 of 54,815 |
| XRPUSDT | 55,489 | 10 | 54,809 of 54,816 |
| SOLUSDT | 55,488 | 11 | 54,808 of 54,815 |
| EURUSDT | 55,488 | 11 | 54,733 of 54,743 |

- 277,441 candle rows: 273,716 from monthly archives, 288 from daily archives, 3,432 from REST and
  5 from the live stream. Every archive was checked against its published SHA-256 checksum.
- Full REST comparison of all 274,004 archive bars: 38 differ. Binance's monthly files are missing
  trades in those hours (ADR-024, finding 1). Earlier 50-bar samples had missed this.
- 29 source rows were rejected, all for a close time that does not match the interval. 15 have no
  volume, 5 hold about one minute of trading, and **9 are real trading hours** (2021-08-13 01:00 for
  all symbols, 2021-12-24 04:00 for all but XRP). Full list in ADR-024, finding 2.
- Gaps are recorded, never filled. Exchange downtime is supported by Binance notices for most of
  them and by third-party copies for 2021-09-29. It does not explain the 9 real hours above, which
  are missing because of our validator (ADR-024, finding 3). An earlier version of this file
  attributed all gaps to downtime; that was wrong.
- `nexus data verify` exits 1 while gaps exist, by design.
- SQLite `integrity_check`: ok. DB file 93.3 MB. Query timings (local, warm): last 500 bars 2.2 ms;
  one year of bars 23.8 ms; full symbol scan 177 ms.

### Verification results
- Windows gate (`scripts/check.ps1`): lock check, Ruff, Ruff format, mypy strict, pytest
  **128 passed, 2 skipped** (opt-in keyring and network tests). Linux gate, Docker
  `python:3.12-slim`, clean copy: **128 passed, 2 skipped**.
- Opt-in network test against real Binance: passed.
- **Live closed bars, real stream:** the 2027-01-01 00:00 UTC bar closed at 01:00 and arrived over the
  WebSocket for all five symbols within 0.3 s. Each was stored once with source `ws`, passed the
  validator, equalled REST in every field, and produced one dispatched `MarketBarClosed` event.
  Re-submitting the same bars from REST (on a database copy) gave 5 identical, 0 inserted, 0
  conflicts. This is one hour boundary, not a long soak test.
- **Planned reconnect:** the 23 h trigger was tested with a simulated clock only. Separately, the real
  Binance stream was reconnected once with the interval shortened to 8 s. No real 23-hour
  connection has been run.
- Resume and recovery: an interrupted backfill continues without repeat downloads or duplicates;
  after a connection drop the collector backs off, reconnects and catches up (fake network edges).

### Defects found and fixed during final verification
- Staleness check flagged every symbol from 5 minutes after each hourly close until the next one,
  and repeated the event every minute. It now waits until a bar is due and alerts once per outage.
  The 105 false `MarketDataStale` events already in the local development log were left in place,
  because the log is append-only.
- Live bars were stored without running the validator. They are now validated like all other bars.
- REST catch-up ran before the stream connected, so a bar closing in between would have been lost.
  It now runs after connecting. It also waits out the tolerated clock skew just after an hour
  boundary, so a bar that is still forming is not read as closed.

### Not verified
- A real 23-hour connection, a multi-hour network outage and multi-day operation.
- GitHub Actions: workflow exists, not executed (no remote).

### Known limitations
- 1h timeframe and five symbols only (configurable, but untested beyond that).
- A bar that is missed live and followed by a stored bar is not refetched by catch-up; the next
  `nexus data backfill` recovers it from the daily archive.
- No derived timeframes, order book, trades or futures data.
- Equities and SEC support is a recorded future requirement only (ADR-023).

## Phase 1.1: Verification and hardening (complete 2026-12-04)

### Delivered
- CI workflow `.github/workflows/ci.yml` (Windows + Ubuntu, uv 0.13.12 pinned, locked install,
  Ruff lint/format, mypy, pytest).
- Opt-in Windows Credential Manager integration test (`NEXUS_TEST_KEYRING=1`).
- At-least-once event delivery: `event_log.dispatched`, `EventBus.replay_pending()` at backend
  start, `claim_key()` for idempotent handlers in the same transaction, per-handler deep copies
  (ADR-016, ARCHITECTURE §6.1).
- Signal identity: `signal_id(exchange, symbol, timeframe, strategy_id, strategy_version,
  bar_open_ms)` with canonical JSON encoding and strict canonical inputs; `opportunity_id`
  for portfolios (ADR-017). Strategy config version now requires canonical semver.
- Security review (ARCHITECTURE §13). Fixed: secrets are now also redacted in JSON-escaped form.
- `httpx` moved to dev dependencies (ADR-019).

### Verification results
- Windows gate (`scripts/check.ps1`): lock check, Ruff, Ruff format, mypy strict (29 files),
  pytest **100 passed, 1 skipped** (the opt-in keyring test).
- Linux gate, local Docker `python:3.12-slim` (Debian, Python 3.12.16, uv 0.13.12), clean copy
  of the files git tracks: same steps, **100 passed, 1 skipped**.
- GitHub Actions: workflow created and YAML-validated; **not executed** (no remote; pushing
  requires user permission).
- Credential Manager: backend `WinVaultKeyring`; unique `nexus_test_<uuid>` credential created,
  read, deleted; 0 NEXUS credentials before and after; existing `api_token` lookup unchanged.

### Known limitations
- (Resolved in Phase 2: attempt counter and dead-letter, ADR-022.)
- Opt-in keyring test is not part of CI (GitHub runners' credential stores are not a target).
- `allow_remote` serves plain HTTP; only safe behind WireGuard/Tailscale.

## Phase 1: Foundation and architecture (complete 2026-12-03)

### Delivered
- Toolchain: uv 0.13.12, Python 3.12.10, `uv.lock` (50 packages; key pins: SQLAlchemy 2.0.58,
  Alembic, Pydantic 2.14.4, FastAPI 0.165.1, uvicorn 0.55.0, HTTPX 0.29.0, keyring 25.7.0,
  pytest 8.4.2, Hypothesis 6.170, Ruff 0.17.6, mypy 1.20.2).
- `nexus.core`: injectable clocks (`SystemClock`, `SimulatedClock`), exact epoch-ms conversion,
  deterministic IDs (`signal_id`), Decimal money helpers (floats rejected), typed errors,
  strict YAML config with overlay/env overrides and fingerprint, strategy config (`approval`
  field), X provider `mode` field, secret stores (keyring, env/systemd credentials, memory),
  JSON-lines logging with correlation IDs and secret redaction.
- `nexus.contracts`: `EventEnvelope`, versioned `EventRegistry`, catalog, `SystemStarted`,
  `SystemStopped`, `HealthReport`.
- `nexus.bus`: async event bus with validation, persist-before-dispatch and handler isolation.
- `nexus.storage`: SQLite WAL engine with pragmas and single writer thread, `UTCDateTime` and
  `DecimalText` types, models, Alembic baseline `0001` (event_log, audit_log, system_state,
  idempotency_keys), repositories.
- `nexus.api`: FastAPI app with bearer-token auth on every route; docs/OpenAPI endpoints disabled.
- `nexus.app`: backend lifecycle (migrate, start event, heartbeat, stop event), `nexus-backend`
  entry point with graceful shutdown on Ctrl+C / SIGTERM / Ctrl+Break, `nexus` CLI
  (`version`, `config check`, `db upgrade`, `backend`).
- Documentation: all ten documents in `docs/`; Cursor rules in `.cursor/rules/`
  (`00-project`, `10-architecture`, `20-safety`, `30-testing`).
- Quality gate `scripts/check.ps1`.

### Verification results
- Quality gate: `uv lock --check`, `ruff check`, `ruff format --check`, `mypy --strict`
  (29 source files), `pytest` — all pass. **69 tests passed**, 0 failed, 0 skipped.
- Clean-copy reproducibility: the 60 files git would track, copied to a fresh directory,
  `uv sync --locked` + pytest → 69 passed.
- Real-process smoke test: `nexus-backend` started twice on a temporary data directory;
  `/health` 200 with token, 401 without; Ctrl+Break → graceful shutdown, exit code 0;
  event log `[SystemStarted, SystemStopped, SystemStarted, SystemStopped]`; WAL active;
  log file contains no token.
- Non-loopback bind (`0.0.0.0`) without `allow_remote` → refused at startup, exit code 2.

### Defects found and fixed during Phase 1
- Epoch-ms conversion used float timestamps and lost 1 ms for some values (found by Hypothesis);
  replaced with integer timedelta arithmetic.
- Ctrl+Break / SIGTERM exited with code 3 because uvicorn re-raises captured signals into the
  default handler; mapped to `KeyboardInterrupt` (ADR-015).
- `check.ps1` aborted on uv's stderr progress output under Windows PowerShell 5.1; now relies on
  exit codes.

### Known limitations / not done in Phase 1 (by design)
- No market data, strategies, AI, risk, execution, Telegram or GUI code (later phases).
- Keyring backend is exercised only through the selection logic in automated tests; the real
  Windows Credential Manager is used on first interactive `nexus-backend` start.
- `nvidia-smi` and Ollama are not installed on the development PC; relevant from Phase 7.
- (Resolved in Phase 1.1: Linux verification, git baseline commit and tag.)

### Phase 2 entry notes
- Verify Binance public REST/WebSocket and `data.binance.vision` formats and limits at
  implementation time.
- Add pandas/numpy/pyarrow only when Phase 2 code needs them.
