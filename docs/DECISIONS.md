# AKT Engine Architecture Decision Records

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

## ADR-019 Dependency hygiene (2026-12-04, accepted; superseded for httpx by Phase 2)
Decision: `httpx` moved to the dev group (only tests use it) until Phase 2 adds runtime HTTP.
`opentelemetry-api` is accepted as a transitive FastAPI dependency (no-op without an SDK).
Phase 2 moved `httpx` back to runtime and added `websockets`.

## ADR-020 SQLite candle store; history from 2020-09-01; VPS deferred (2026-12-04, accepted)
Decision: store historical and live candles in SQLite (WAL), not Parquet. History starts
2020-09-01 so BTC/ETH/XRP/SOL/EUR USDT all have continuous coverage. Server deployment of the
collector is a short step after Phase 2, not part of it.
Alternatives: Parquet + pyarrow (deferred until data volume justifies it); 2018 start (SOL/EUR
incomplete); deploy VPS in Phase 2 (rejected for scope).

## ADR-021 Binance public market-data verification (2026-12-04, accepted)
Verified against official docs and live endpoints on 2026-12-04:
- REQUEST_WEIGHT limit: 6000/min per IP; AKT Engine budgets 3000/min by default.
- HTTP 429 with Retry-After (backoff); 418 IP ban / 403 WAF: stop, do not retry.
- Public hosts only: `data-api.binance.vision` (REST), `data-stream.binance.vision` (WS),
  `data.binance.vision` (archives). No API keys.
- Spot archive timestamps: milliseconds before 2025-01-01, microseconds from 2025-01-01
  (binance-public-data README). Normaliser converts by digit length (`>= 1e14` → µs).
- All five configured symbols TRADING; monthly archives exist from 2020-08 for SOL and EUR.

## ADR-023 Future multi-asset expansion: equities and SEC EDGAR (2027-01-01, accepted; design only)
Context: the user wants eventual equities research and SEC EDGAR fundamental analysis, without
delaying Phase 2 or diluting crypto validation.
Decision: record equities and SEC analytics as a future milestone (ROADMAP Phase 16, unscheduled,
gated on an accepted Phase 14 report and explicit user approval). Adopt the shared design target in
`ARCHITECTURE.md` §15: asset class, venue, instrument and issuer identifiers, quote and base
currencies, market calendars, market-data and fundamentals provider protocols, and per-asset-class
strategy, execution and risk profiles. Current phases follow §15.8. Crypto-specific assumptions in
existing code were audited (§15.7) and deliberately left in place; they are isolated in `market_data`.
Signal ID compatibility: `asset_class` joins the canonical `signal_id` JSON only for non-default
classes, so existing `crypto_spot` IDs stay byte-identical (refines ADR-017).
Alternatives: build multi-asset abstractions now (delays Phase 2, speculative); ignore the
requirement (risks a breaking ID and schema change later).
Consequences: no code, dependency or data change now. Phase 16 step 1 must include regression tests
proving crypto results and IDs are unchanged. Equity provider licensing and cost, SEC fair-access
rules and identifier licensing are unverified and must be checked in that phase.

## ADR-022 Event dead-letter after N failed deliveries (2026-12-04, accepted; closes ADR-016 shortcut)
Decision: `dispatch_attempts` and `dead_lettered` on `event_log`. After `max_attempts`
(default 5) failed deliveries the event is parked (`dispatched=true`, `dead_lettered=true`)
and no longer replayed. Alert logged.

## ADR-024 Known defects in the stored history; kept as published (2027-01-01, accepted; repaired by ADR-025)
Method: every stored archive bar (274,004) was compared with REST `/api/v3/klines`. All 11 gap
dates were checked against raw REST output and public Binance notices.

Finding 1, incomplete monthly files. 38 bars differ from REST (7 each for BTC, ETH, XRP, SOL; 10
for EUR); the other 273,966 are equal. For four sampled bars the daily archive, REST and the sum of
the 1-minute bars agree with each other, and only the monthly 1h archive differs, always with fewer
trades. The stored bytes match the published monthly checksum, so the parser is not the cause.
- All five symbols: 2020-12-21 13:00, 2021-01-11 08:00, 2021-04-23 01:00, 2021-12-24 03:00,
  2021-12-27 07:00, 2022-04-13 05:00. BTC, ETH, XRP and SOL also: 2020-10-27 06:00.
- EURUSDT also: 2021-12-25 01:00 and 07:00, 2021-12-26 01:00, 2021-12-27 01:00. Here the monthly file
  holds 1 trade where REST holds 683 to 831.
- Prices are affected too, for example the BTC low on 2021-01-11 08:00 is 34249 stored, 34101.01 in REST.

Finding 2, rejected rows. All 29 fail one rule: close time is not open time + interval - 1 ms.

| Open time (UTC) | Symbols | Content of the rejected row |
|---|---|---|
| 2020-12-21 14:00 | 5 | zero volume; close time 13:47, before the open |
| 2021-02-11 03:00 | 5 | zero volume; closes about 03:41 |
| 2023-03-24 12:00 | 5 | zero volume; closes about 12:40 |
| 2021-04-25 04:00 | 5 | about one minute of real trading before the halt |
| 2021-08-13 01:00 | 5 | real, full-volume hour; close time 999 ms short |
| 2021-12-24 04:00 | 4 (not XRP) | real, near-full hour; close time up to 5.6 s short or 0.5 s long |

Finding 3, gap causes. Simultaneous gaps alone do not prove downtime, so each was sourced.

| Gap (UTC) | Cause | Evidence |
|---|---|---|
| 2020-11-30 06:00 | scheduled upgrade | Binance notice 1344e0dd30e843a8801aa58e23d6d82e |
| 2020-12-21 14:00-17:00 | unscheduled halt, resumed 18:00 | Binance notices b05b72a7608943b186b981b4cc733e4e, b026ae47a3ab4335990d1c2f92aaeb29 |
| 2020-12-25 02:00 | scheduled upgrade, resumed 03:00 | Binance notice 38b072b7f1004812a16f9bbd53206ca7 |
| 2021-02-11 03:00-04:00 | unscheduled maintenance | Binance notice 7eee583e3d2346d5ac78682ac8ec9a48 (gives no times) |
| 2021-03-06 02:00 | scheduled upgrade | Binance notice f02cab4e685b46da803bb0a680546d4b |
| 2021-04-20 02:00-03:00 | scheduled upgrade | Binance notice 69e82a64b2c442b18eb1cf11934b27eb |
| 2021-04-25 04:00-07:00 | scheduled upgrade, resumed 08:45 | Binance notices 849160fe70214641baa6385619595aa1, 8acdc6f4ce0e43c6a402475d35ce41ac |
| 2021-08-13 02:00-05:00 | scheduled upgrade, resumed 06:30 | Binance notices 92a9a5bc0129427f8e9928c9b7b09836, 3ef1861772a44c67acc2c9f5ec9f87e4 |
| 2021-08-13 01:00 | **not downtime**: our validator rejected a real hour | finding 2 |
| 2021-09-29 07:00-08:00 | scheduled upgrade | third-party copies of the Binance notice only (Running Fox, BitUniverse) |
| 2021-12-24 04:00 (not XRP) | **not downtime**: our validator rejected a real hour | finding 2; press reports put the incident around 05:00 |
| 2023-03-24 12:00-13:00 | matching-engine fault, resumed 14:00 | Binance notice 813a31506e9f478ea8c1058b425df87a |

Notice IDs are paths under `https://www.binance.com/en/support/announcement/detail/`.

Decision: store what was published and checksummed, and change nothing silently. Open for the user
before strategy work: (a) replace the 38 incomplete bars from the daily archive as a new recorded
revision, and (b) accept the 9 real hours of 2021-08-13 and 2021-12-24 with a recorded flag. Both were approved
on 2027-01-01 and are carried out by ADR-025.

## ADR-025 Verified repair of the stored history (2027-01-01, accepted; user decision)
Decision: replace the 38 incomplete bars and restore the 9 real hours of ADR-024. The other 20 rejected
rows (no volume, or about one minute of trading) stay out, and no gap is filled.

Evidence rule: a bar is accepted only if three sources agree on every value: the daily kline archive
(SHA-256 checked), REST, and a bar rebuilt from the archive of individual trades (SHA-256 checked).
All 47 bars are verified before anything is written, and all are written in one transaction. One
failure changes nothing.

One pinned exception: BTCUSDT 2021-12-24 04:00. Trades 1199848757 and 1199848758 (0.03061 BTC) are
counted in that bar by the kline archive and REST, but are stamped 05:00:10.512, when trading restarted
after the halt. They are assigned to the 04:00 bar by trade id. The repair also checks that the 05:00
bar equals its trades without these two, so they are counted once. The bar carries the flag
`late_trades`. The first rehearsal stopped on this bar; the tolerance was not widened.

Records:
- The original row, or the rejected row, is copied in full into a `data_quality_issues` row of kind
  `correction`, with the evidence URLs and checksums. The original `invalid` issues stay.
- Each symbol gets a `dataset_revisions` row of kind `repair`, ref `repair:adr-024:v1`. A second run
  does nothing.
- `candles.quality_flags` marks every touched bar. Close times are stored as published in the daily
  archive, so 8 of the 9 restored bars (and 2020-12-21 13:00, when trading halted at 13:47) carry
  `irregular_close`.

Consequence: research code can include or exclude flagged bars, and any result can be traced to the
data before or after the repair.

## ADR-026 Project renamed from NEXUS to AKT Engine (2027-01-01, accepted; user decision)
| Item | Before | Now |
|---|---|---|
| Brand | NEXUS | AKT Engine |
| Python package | `nexus` | `akt_engine` |
| Distribution and CLI | `nexus` | `akt-engine` |
| Backend command | `nexus-backend` | `akt-engine-backend` |
| Desktop package (Phase 12) | `nexus_gui` | `akt_engine_gui` |
| Environment variables | `NEXUS_*` | `AKT_ENGINE_*` |
| Database, log | `nexus.db`, `nexus.jsonl` | `akt_engine.db`, `akt_engine.jsonl` |
| Credential store service | `nexus` | `akt_engine` |

Unchanged: table names, migration ids, event types, and the UUID namespace value behind all
deterministic ids (pinned by a test). The old name was not stored anywhere in the database.

No aliases for the old names: nothing outside this repository used them. The local API token is stored
under the service name, so the next backend start creates a new one. The old credential is left in the
Windows Credential Manager for the user to delete.

Git history, tags and the finished phase reports in PROGRESS.md keep the former name.
