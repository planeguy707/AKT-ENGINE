# NEXUS Progress

Last updated: 2026-12-04.

## Current status

| Phase | Status |
|---|---|
| 1 Foundation and architecture | Complete (provisionally approved 2026-12-04) |
| 1.1 Verification and hardening | **Complete, awaiting user review**; baseline tag `v0.1.0-foundation` |
| 2 Market Data Bot | Not started (plan proposed, awaiting approval) |
| 3-15 | Not started |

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
- No attempt counter / dead-letter for permanently failing handlers (shortcut until Phase 2).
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
