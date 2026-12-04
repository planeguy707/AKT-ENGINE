# NEXUS Architecture

Status: authoritative. Last updated: 2026-12-03 (Phase 1).

## 1. Style

A **modular monolith**: one backend process, clear package boundaries, typed interfaces, a
hand-written composition root (`nexus.app`) instead of a DI framework, and an in-process event
bus. No microservices, message brokers or containers are required during development.

## 2. Repository layout

```
.github/workflows/      ci.yml: backend gate on Windows and Ubuntu
config/                 default.yaml (non-secret), local.yaml (gitignored overlay),
                        risk_policy.yaml (Phase 5), ai_routing.yaml (Phase 7), strategies/*.yaml
docs/                   authoritative documentation
scripts/check.ps1       quality gate
src/nexus/
  core/                 clock, ids, Decimal money, errors, config, secrets, logging
  contracts/            Pydantic message contracts shared across modules
  bus/                  in-process async event bus
  storage/              SQLAlchemy models, repositories, Alembic migrations, (Parquet store)
  market_data/          Phase 2: Binance public REST/WS, normaliser, validator, backfill
  intelligence/         Phase 8: source adapters, dedup, credibility, claim verification
  math_engine/          Phase 3: indicators, strategies, regimes, cost model, eligibility
  backtest/             Phase 4: bar loop, splits, walk-forward, metrics, benchmarks
  risk/                 Phase 5: Risk Guardian (pure functions), policy loader
  execution/            Phase 6: paper broker, fill models, double-entry ledger
  ai_gateway/           Phase 7: contracts, router, budget, validation, adapters/
  agents/               Phase 9-10: analyst, manager, prompts
  orchestrator/         Phase 9-10: opportunity state machine, scheduler
  approvals/            Phase 11: channel-agnostic human review
  telegram/             Phase 11: Telegram Bot API channel
  research/             Phase 13: research lab (separate process and database)
  api/                  local HTTP API (FastAPI)
  app/                  composition root, backend entry point, CLI
src/nexus_gui/          Phase 12: PySide6/QML desktop client
tests/                  unit/, integration/, test_architecture.py
data/                   gitignored runtime data: nexus.db, research.db, parquet/, logs/
```

## 3. Dependency rules

- `core` imports no other nexus package.
- `contracts` imports only `core`.
- Every other package imports only `core`, `contracts` and itself.
- Only `app` wires packages together.
- `nexus_gui` imports only `nexus.contracts` and talks to the backend over HTTP/WebSocket.
- No module imports a vendor AI SDK or an exchange trading library.
- Enforced by `tests/test_architecture.py` (AST import scan). Relative imports are forbidden so
  the scan stays reliable.

Cross-module collaboration uses Protocols defined by the consumer (for example `bus.EventSink`,
implemented by `storage.repositories.EventStore`) and objects injected by `app`.

## 4. Modules and privileges

| Module | Reads | Writes | Must never |
|---|---|---|---|
| Market Data Bot | Binance public API | candles, data-quality events | use authenticated endpoints |
| External Intelligence Bot | permitted feeds, optional X / Grok search | intel items, verification results | act on content |
| Mathematical Engine | candles (read-only) | signals with eligibility | call AI |
| Senior AI Analyst | evidence bundle passed in | nothing (returns a validated report) | access DB, network, secrets |
| Manager AI | evidence + analyst report passed in | nothing (returns a validated decision) | act on ineligible signals |
| Orchestrator | all repositories | opportunity state | bypass risk |
| Risk Guardian | snapshots + policy | risk decisions | be configured at runtime |
| Paper Execution Engine | risk-approved intents | orders, fills, ledger | accept unchecked intents |
| Research Lab | Parquet, research.db | research.db, proposals | touch nexus.db or active config |

Agents receive an `AIClient` and a read-only evidence bundle; the orchestrator persists their
outputs. Least privilege is structural, not a convention.

## 5. Decision pipeline

1. `MarketBarClosed` (closed 1h kline) triggers the math engine for that symbol and bar.
2. Math engine emits a signal with a deterministic `signal_id` and an eligibility verdict.
   Ineligible signals stop here.
3. Senior Analyst produces a structured, citation-checked report.
4. Manager decides: accept, reject, defer, request research, escalate. It may only reference
   eligible signals and may only shrink size.
5. If the strategy requires approval: human review via Telegram/GUI with expiry.
6. Order intent goes to the Risk Guardian (always, for every path).
7. Paper Execution Engine fills, posts ledger entries and reconciles.

The math-only research portfolio runs steps 1, 2, 6, 7 in parallel on its own ledger.

## 6. Orchestration and scheduling

- In-process asyncio event bus (`nexus.bus`). `publish()` validates the envelope against the
  registry, persists it to `event_log`, then dispatches. Handler failures are isolated and logged.
  Each handler receives its own deep copy of the envelope.

### 6.1 Delivery, replay and idempotency semantics

| Property | Guarantee |
|---|---|
| Persistence | An event is committed to `event_log` before any handler sees it. Publishing fails (and nothing is dispatched) if the write fails. |
| Delivery | **At-least-once** per handler, in-process. An event is marked `dispatched` only after every subscribed handler returned without error. |
| Crash after persist, before or during delivery | The event stays `dispatched = false`. On the next start, `Backend.start` calls `EventBus.replay_pending()` before publishing anything new; pending events are re-delivered in `seq` (publication) order. Replay never re-appends. |
| Handler failure | The event stays pending and is retried on the next start (not in a hot loop). All handlers of that event are re-invoked, including those that succeeded. |
| Ordering | Publication order within one process; replay preserves `seq` order. Handlers of one event run concurrently. |
| Idempotency | Handlers **must** be idempotent. Pattern: inside the handler's own `Database.write`, call `claim_key(session, f"{handler}:{event_id}", ...)` and apply the effect only if it returns true. Claim and effect commit or roll back together. |
| Duplicate events | Impossible at the log level (`event_id` unique). Logically duplicate producers are prevented by deterministic IDs (for example `signal_id`). |
| Not provided | No cross-process delivery, no broker, no exactly-once. No attempt counter or dead-letter state yet (shortcut, to be added with the first business handler in Phase 2). |

The event log is both the audit trail and the replay source. State tables remain the source of
truth for business state; replay only re-triggers handlers.
- Event-driven triggers: closed bars, price shocks (|return| > k·σ), high-impact verified intel,
  approval responses.
- Scheduled jobs (APScheduler 3.x, added when first needed): intel polling, approval expiry sweep,
  daily data integrity check and backfill, daily summary, monthly budget rollover, heartbeat watchdog.
- Coalescing: one pipeline run per (symbol, bar), idempotent through `signal_id`.

## 7. Process model and deployment

- Backend: one process (`nexus-backend`). The FastAPI app runs inside it on uvicorn. The backend
  lifecycle runs inside the ASGI lifespan so shutdown completes before the stop signal is
  re-raised. SIGINT, SIGTERM and Ctrl+Break all shut down gracefully with exit code 0.
- CPU-heavy work (backtests, research) runs in a separate process with its own database.
- Ollama is a separate service reached over HTTP.
- GUI: separate process; closing it never affects the backend.
- Development: everything on the Windows PC.
- Production: backend on a small Linux VPS under systemd. Ollama stays on the home GPU PC and is
  reached over WireGuard/Tailscale. The GUI connects to the VPS over the same private network.
- The API binds to loopback by default. A non-loopback bind is refused unless
  `api.allow_remote: true`, which must only be set behind a private network. A bearer token is
  always required.

## 8. Configuration and secrets

- `config/default.yaml` + optional overlay (`config/local.yaml` or `NEXUS_CONFIG`) + environment
  overrides (`NEXUS_DATA_DIR`). Unknown keys are rejected. The config fingerprint (SHA-256) is
  recorded in every `SystemStarted` event.
- Secrets: Windows Credential Manager via `keyring` on the desktop; `NEXUS_SECRET_<NAME>`
  environment variables or systemd credentials on the server. Selected with
  `NEXUS_SECRET_BACKEND` (default `keyring` on Windows, `env` elsewhere).
- Registered secret values are redacted from all log output.

## 9. Security threat model

| Threat | Mitigation |
|---|---|
| Prompt injection in news, posts, articles, search results | Untrusted content passed only as tagged data blocks; outputs restricted to schema fields; agents have no tools; Manager limited to eligible signals; Risk Guardian last |
| Hallucinated facts or numbers | Evidence-ID citation check; claim-support verification; downstream logic uses math-engine numbers only |
| Credible-looking but unsupported citations | Claim verification against source content; unverifiable claims flagged and down-weighted (AGENT_PROTOCOL §6) |
| Duplicate or replayed events | Deterministic IDs, unique `event_id`, idempotency keys, Telegram `update_id` dedup |
| Stale data or signals | `observed_at` age checks in risk; approval expiry; re-validation of deferred opportunities |
| Unauthorised commands | Telegram chat-ID allowlist; single-use request IDs; loopback API with bearer token |
| Secret leakage | OS credential store / env; gitignore; log redaction; repository secret scan test |
| Corrupted state | Transactions per state change; ledger reconciliation; startup integrity checks |
| Runaway spend | Pre-call budget reservation with hard stop per category |
| Accidental live trading | No authenticated exchange code; `execution_mode` only `paper`; tests forbid signed endpoints and trading libraries |
| Qualification calls affecting trading | Qualification runs isolated with no path to opportunities or ledgers (AI_PROVIDER_SPEC §8) |

## 10. Failure recovery

- State tables are the source of truth; `event_log` is the audit trail and replay source for
  undispatched events (§6.1); there is no full event sourcing.
- Every state transition commits in one transaction before its event is published.
- Startup sequence: migrations, integrity checks, ledger reconciliation, expire overdue approvals,
  mark in-flight AI calls failed and their opportunities deferred, backfill candle gaps, resume
  streams.
- WebSocket reconnect with exponential backoff and jitter; proactive reconnect before Binance's
  24h limit; REST weight tracking via `X-MBX-USED-WEIGHT`.
- Heartbeats per module (Phase 1: backend heartbeat in `system_state`; `/health` reports
  `degraded` when stale). A degraded module blocks new entries, never exits.
- Clock skew checked against Binance server time (Phase 2).

## 11. Windows desktop architecture (Phase 12)

- PySide6 + QML client using Qt-native asynchronous networking (`QNetworkAccessManager`,
  `QWebSocket`), so no worker threads are needed and the UI never blocks.
- Backend data reaches QML through `QAbstractListModel`s.
- Every widget shows provenance: `LIVE`, `STALE`, `DEMO` or `UNAVAILABLE`.
- Charts: PyQtGraph is not used (QWidget-only, incompatible with Qt Quick). A Phase 12 spike
  selects between Qt Charts QML `CandlestickSeries` and a custom `QQuickPaintedItem`.
- First release: Overview, Market, Portfolio, Approvals, Logs/Health. Remaining pages follow.

## 12. Continuous integration

- `.github/workflows/ci.yml`: backend gate (locked install, Ruff lint and format, mypy, pytest)
  on `windows-latest` and `ubuntu-latest`. Not yet executed on GitHub (no remote configured).
- Linux is verified locally by running the same steps in a `python:3.12-slim` container on the
  files git would track.
- Desktop dependencies (PySide6) will go into a separate `gui` dependency group outside uv's
  default groups, so the backend gate never installs them.

## 13. Security review (Phase 1.1)

| Area | Finding |
|---|---|
| Configuration | Strict models (`extra="forbid"`), `execution_mode` only `paper`, loopback-only bind unless `allow_remote`. With `allow_remote` the API is plain HTTP and must only be reachable over WireGuard/Tailscale. |
| Authentication | Every route requires `Authorization: Bearer <token>`, ≥ 32 characters (generated: 256-bit `token_urlsafe(32)`), constant-time comparison; docs/OpenAPI disabled; no CORS. |
| Log redaction | Registered secrets are redacted in raw and JSON-escaped form; access logs disabled. Secrets shorter than 6 characters are not redacted (would mask ordinary words). |
| Secrets | Keyring (verified against Windows Credential Manager) or env/systemd credentials; never in YAML; repository secret scan test. |
| Module boundaries | AST test enforces package rules and forbids vendor AI SDKs and exchange trading libraries. |
| Real-money execution | None. No network client exists in `src`; no authenticated Binance endpoint strings (test enforced); no API-key setting; `execution_mode` cannot be anything but `paper`. |
| Dependencies | 7 direct runtime packages. FastAPI 0.165 pulls `opentelemetry-api` (no-op API without exporter; no telemetry is sent). `httpx` is dev-only until Phase 2. |

## 14. Technology stack

| Component | Status |
|---|---|
| Python 3.12, uv | In use |
| Pydantic v2, FastAPI, uvicorn | In use |
| HTTPX | Tests only; runtime dependency from Phase 2 |
| SQLAlchemy 2.0, Alembic, SQLite WAL | In use; schema PostgreSQL-compatible |
| keyring, PyYAML | In use |
| pytest, pytest-asyncio, Hypothesis, Ruff, mypy (strict) | In use |
| NumPy, Pandas, SciPy, pyarrow (Parquet) | Added in Phases 2-4 |
| APScheduler 3.x | Added when first scheduled job is needed |
| PySide6 / QML | Phase 12 |
| PyQtGraph | Rejected (see DECISIONS ADR-004) |
| Vendor AI SDKs | Rejected; adapters use HTTPX (ADR-005) |
| Telegram | Raw HTTPX long polling (Phase 11) |
