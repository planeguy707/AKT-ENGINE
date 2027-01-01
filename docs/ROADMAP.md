# AKT Engine Roadmap

Status: authoritative. Last updated: 2027-01-01.

Every phase additionally requires: quality gate green (`scripts/check.ps1`), `PROGRESS.md` and
`DECISIONS.md` updated, no secrets in git, and user review before the next phase starts.

| # | Phase | Depends on | Acceptance criteria |
|---|---|---|---|
| 1 | Foundation and architecture | — | See §1 below. **Complete.** |
| 1.1 | Verification and hardening | 1 | Windows + Ubuntu CI workflow; Credential Manager round-trip; event replay and idempotency semantics; signal identity review; security review; git baseline `v0.1.0-foundation`. **Complete.** |
| 2 | Market Data Bot | 1.1 | Backfill BTC/ETH/XRP/SOL/EUR USDT 1h from 2020-09-01 into SQLite with archive checksums and dataset revisions; live WebSocket writes only closed bars; gap detection (never fill); REST catch-up after reconnect; clock-skew and staleness in `/health`; dead-letter bus; validator property tests. VPS deploy deferred. **Complete** (known data defects: ADR-024). |
| 3 | Mathematical Engine | 2 | 3-5 simple strategies (MA crossover, Donchian breakout, RSI mean reversion, time-series momentum); deterministic regimes (trend/range, volatility); cost model; eligibility rules; deterministic `signal_id`; no-look-ahead property test. |
| 4 | Historical backtesting laboratory | 3 | Locked chronological splits with access log; walk-forward; fees, slippage, next-bar-open fills; metrics and benchmarks; trial counts; deflated Sharpe; results reproducible from manifest hash; honest results report including failures. |
| 5 | Risk Guardian and portfolio accounting | 1 | All rules in `RISK_POLICY.md` with boundary tests; Hypothesis "never approves a breach"; double-entry EUR ledger with FX rate per entry; reconciliation. |
| 6 | Paper Execution Engine | 3, 5 | Market-order fills from `bookTicker` + slippage + fees; stop-loss with gap-through; restart mid-position recovers exactly; main and math-only portfolios; backtest-vs-paper parity report. |
| 7 | AI Provider Gateway | 1 | Mock, Ollama, OpenAI-compatible, Anthropic adapters (xAI adapter present but disabled) tested on recorded fixtures; modes incl. LOCAL_ONLY constructs no cloud adapter; budget reservation per token type and search; degradation levels; qualification harness with isolated authorised runs. |
| 8 | External Intelligence Bot | 1, 7 | RSS, official announcements, regulators, economic calendar adapters; X provider modes (disabled/manual/api); optional Grok search behind gates; dedup; claim extraction and verification; deterministic credibility score; bot works with X and Grok disabled. |
| 9 | Senior AI Analyst | 3, 7, 8 | Structured reports; citation and claim-status checks; conflict and uncertainty fields; works in MOCK and LOCAL_ONLY; opportunity state machine begins. |
| 10 | Manager AI | 5, 9 | Cannot act on ineligible signals; can only shrink size; escalation rules; shadow benchmark manager and independent reviewer can only add friction. |
| 11 | Telegram integration | 10 | Allowlist; unique single-use request IDs; adaptive expiry; stale-signal rejection; replay protection; risk re-check after approval; /status /pause /resume /summary /health; manual X submission; degradation alerts. |
| 12 | Native Windows dashboard | API from 1-11 | 5 core pages first; provenance badges; GUI close leaves backend running; no UI freeze under load; remote connection over private network. |
| 13 | Automated research laboratory | 4 | Separate process and DB; AI proposes parameters within declared spaces only; versioned proposals; human approval, deployment pointer and rollback; failed experiments retained; test split protected. |
| 14 | Integrated validation and extended paper trading | all | 4-8 weeks continuous paper trading on the server; AI vs math-only comparison; failure drills (provider outage, PC offline, restart, data gap); honest results report. |
| 15 | Windows packaging and server deployment | 14 | PyInstaller or Nuitka build of the GUI; systemd service and hardening for the backend; backups; PostgreSQL migration test. |
| 16 | Future expansion: equities and SEC EDGAR analytics (**not scheduled**) | 14, user go-ahead | See "Phase 16 outline" below. Starts only after the crypto system is validated and the user approves. No work, dependencies or data before then. |

## Phase 16 outline (future; details decided at kickoff)

Entry gate: Phase 14 honest results report accepted; user explicitly approves Phase 16. Design
reference: `ARCHITECTURE.md` §15, ADR-023.

Candidate scope, to be re-planned then:
1. Multi-asset core: `Instrument` / venue / calendar / data-provider generalisation behind the
   existing crypto behaviour, with crypto regression tests proving identical results and IDs.
2. Equities market data through a verified provider (licensing, cost, retention checked first);
   corporate-action-adjusted prices; exchange calendars and sessions.
3. SEC EDGAR ingestion (filings index, XBRL company facts) with point-in-time fundamentals,
   fair-access compliance and filing-time (not period-end) availability to avoid look-ahead.
4. Equity strategy candidates, execution simulation (fees, lots, settlement, shorting rules) and risk
   profile per asset class, each validated with the same split and overfitting controls as crypto.
5. Budget, threat model and acceptance criteria reviewed before any code.

Not in scope even then: live trading, margin or derivatives.

## 1. Phase 1 acceptance criteria

1. `uv sync --locked` reproduces the environment from `uv.lock`.
2. `scripts/check.ps1` passes: Ruff lint and format, mypy strict, pytest.
3. Backend starts, serves `/health` only with a valid bearer token, rejects requests without one.
4. Ctrl+C / SIGTERM / Ctrl+Break shut down gracefully with exit code 0; the event log survives
   restarts.
5. Module boundary test passes.
6. Configuration loader rejects invalid YAML and unknown keys with clear messages; non-loopback
   bind refused without `allow_remote`.
7. Secrets interface with keyring and env/systemd-credential backends, both tested.
8. Strategy `approval` field and X `mode` field validated (no behaviour yet).
9. No secret appears in the repository (scan test).
10. All ten documents and Cursor project rules exist.
