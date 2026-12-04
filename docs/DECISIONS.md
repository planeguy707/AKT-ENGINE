# NEXUS Architecture Decision Records

Format: context, decision, alternatives, consequences. Superseded decisions stay, marked as such.

## ADR-001 Modular monolith with in-process event bus (2026-12-03, accepted)
Context: one developer, Windows development, small server, EUR 10-30 budget.
Decision: single backend process, package boundaries enforced by tests, asyncio event bus with
persist-before-dispatch to `event_log`, hand-written composition root.
Alternatives: microservices, message broker (Redis/Kafka), DI framework. Rejected as unnecessary
operational complexity.
Consequences: a crash between persist and dispatch loses only the dispatch; recovery re-derives
work from state tables.

## ADR-002 uv with committed lockfile, Python 3.12 (2026-12-03, accepted)
Decision: uv 0.13 manages the environment; `uv.lock` committed; `requires-python >=3.12,<3.13`.
Dependencies have major-version upper bounds; exact versions come from the lock.
Alternatives: pip-tools, Poetry.
Consequences: `uv lock --check` is part of the quality gate.

## ADR-003 SQLite WAL with single writer, PostgreSQL-compatible schema (2026-12-03, accepted)
Decision: one dedicated writer thread; exact Decimal stored as TEXT on SQLite; aware UTC datetimes
enforced by column type; research uses a separate database file.
Alternatives: PostgreSQL from day one (more operations work), async SQLAlchemy (more complexity
for no gain at this scale).

## ADR-004 No PyQtGraph in the QML desktop app (2026-12-03, accepted)
Context: PyQtGraph is QWidget/QGraphicsView based and does not integrate with Qt Quick.
Decision: Phase 12 spike chooses between Qt Charts QML and a custom `QQuickPaintedItem`.

## ADR-005 Raw HTTPX adapters, no vendor AI SDKs (2026-12-03, accepted)
Decision: every AI adapter uses HTTPX. Enforced by the architecture test.
Consequences: uniform timeouts and mocking; adapters must track API changes themselves.

## ADR-006 Signals from USDT pairs, portfolio in EUR (2026-12-03, accepted)
Context: Binance restricts USDT for EEA users under MiCA, but public USDT market data is the
deepest and longest. EUR pairs have thinner liquidity and shorter history.
Decision: signals on BTC/ETH/XRP/SOL USDT 1h bars; the EUR portfolio converts at the observed
EURUSDT rate with modelled conversion fee and spread.
Consequences: simulation includes an FX conversion step that real EU execution might not mirror
exactly; documented as a limitation.

## ADR-007 Three-level AI degradation and math-only portfolio (2026-12-03, accepted)
Decision: `NORMAL` / `LOCAL_FALLBACK` (qualified local models only) / `DEFERRED` (no new entries,
exits and risk continue). Telegram alerts on transitions. Deferred opportunities are revalidated
on recovery. A separate mathematics-only portfolio measures AI contribution.

## ADR-008 X as an optional provider with three modes (2026-12-03, accepted)
Decision: `disabled` (default) / `manual` / `api` with EUR 3/month cap shared with Grok `x_search`.
No scraping. Intelligence Bot must function without X.

## ADR-009 Per-strategy approval mode (2026-12-03, accepted)
Decision: `approval: required | automated` per strategy version; new versions default to
`required`; promotion is a human, audited action. Risk Guardian runs last on both paths.

## ADR-010 Grok (xAI) optional provider (2026-12-03, accepted)
Decision: optional cloud adapter behind the gateway, disabled by default, constructed only after
five gates (enabled flag, key, dated prices, qualification, recorded user approval).
Search-enabled calls produce evidence, never decisions. Shadow and reviewer roles can only add
friction.
Alternatives: mandatory Grok integration; vendor SDK. Rejected for provider independence and
LOCAL_ONLY compatibility.
Pending: verify current xAI API surface (search tooling), pricing and data-retention terms in
Phases 7-8 before any route is enabled.

## ADR-011 Budget reservation per billable component (2026-12-03, accepted)
Decision: reservations separately price input tokens, output tokens, separately billed reasoning
tokens, search calls and search sources. Components that cannot be bounded disable the route.
Settlement records each component actually used.

## ADR-012 Isolated, authorised qualification runs (2026-12-03, accepted)
Decision: a provider may be qualified before operational approval only through an explicitly
authorised, audited, separately budgeted run using recorded test bundles. Qualification code has
no path to opportunities, approvals, risk or ledgers. Passing qualification does not grant
operational approval.

## ADR-013 Claim verification beyond citation presence (2026-12-03, accepted)
Decision: claims are checked against fetched source content (deterministic passage/number/entity
match, then AI entailment if needed) and labelled `verified`, `single_source`, `unverifiable` or
`contradicted`. Only verified claims can trigger high-impact analysis. Credibility scoring is
deterministic.

## ADR-014 Production backend on a Linux VPS, local AI on home GPU (2026-12-03, accepted; assumptions open)
Decision: backend code stays cross-platform; secrets via env/systemd credentials on the server;
API reachable only through a private network; Ollama on the home RTX 3060 reached over
WireGuard/Tailscale. When the PC is offline the degradation levels apply.
Open: confirm server OS and provider in the deployment step.

## ADR-015 Backend lifecycle inside the ASGI lifespan (2026-12-03, accepted)
Context: uvicorn 0.55 captures SIGINT/SIGTERM/SIGBREAK and re-raises them after shutdown, which
would interrupt cleanup code placed after `serve()`.
Decision: backend start/stop runs in the FastAPI lifespan; SIGTERM and SIGBREAK are mapped to
`KeyboardInterrupt` so re-raised signals end with exit code 0.
Verified with a real-process test (Ctrl+Break, two restarts, event log intact).

## ADR-016 At-least-once in-process event delivery with startup replay (2026-12-04, accepted; refines ADR-001)
Context: ADR-001 left a gap: a crash after persisting an event but before handler delivery lost
the dispatch silently.
Decision: `event_log.dispatched` flag set only when all handlers succeed; `replay_pending()`
re-delivers undispatched events in `seq` order at startup before new events; handlers must be
idempotent using `claim_key` in the same transaction as their effect; handlers get deep copies.
Alternatives: transactional outbox with a broker (unneeded at this scale), per-handler delivery
tracking (more state; revisit if handler fan-out grows), at-most-once with state-table recovery
only (silent loss).
Consequences: handlers that succeeded are re-invoked when a sibling fails. Shortcut: no attempt
counter or dead-letter state until the first business handler (Phase 2).

## ADR-017 Signal identity dimensions and canonical encoding (2026-12-04, accepted)
Context: the Phase 1 `signal_id` omitted exchange and timeframe, keyed bars by close time and
joined fields with `|`.
Decision: `signal_id(exchange, symbol, timeframe, strategy_id, strategy_version, bar_open_ms)`
over canonical JSON; strict canonical forms (case rules, semver without leading zeros, `1m` vs
`1M`, bar open time aligned to fixed timeframes). Signals are portfolio-independent;
`opportunity_id(signal_id, portfolio_id)` separates portfolios.
Consequences: no signal IDs had been stored, so no migration was needed. New pinned test value.
Adding another identity dimension later is a breaking change requiring a decision record.

## ADR-018 CI on Windows and Ubuntu; GUI dependencies isolated (2026-12-04, accepted)
Decision: GitHub Actions matrix (`windows-latest`, `ubuntu-latest`) with uv 0.13.12 pinned,
`uv sync --locked`, Ruff, mypy, pytest. PySide6 will live in a non-default `gui` dependency group.
Status: workflow created; not executed on GitHub because no remote exists. Linux verified locally
in Docker (`python:3.12-slim`).

## ADR-019 Dependency hygiene (2026-12-04, accepted)
Decision: `httpx` moved to the dev group (only tests use it) until Phase 2 adds runtime HTTP.
`opentelemetry-api` is accepted as a transitive FastAPI dependency (no-op without an SDK).
