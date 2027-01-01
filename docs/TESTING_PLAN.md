# AKT Engine Testing Plan

Status: authoritative. Last updated: 2026-12-03 (Phase 1).

## 1. Quality gate

`scripts/check.ps1` must pass before any phase is marked complete:

1. `uv lock --check` (lockfile matches `pyproject.toml`)
2. `ruff check .`
3. `ruff format --check .`
4. `mypy` (strict, all of `src/akt_engine`)
5. `pytest`

CI (`.github/workflows/ci.yml`) runs the same steps on `windows-latest` and `ubuntu-latest`.
Until a remote exists, Linux is verified locally in a `python:3.12-slim` Docker container
against a clean copy of the files git would track.

Opt-in tests (not part of the default gate):
- `AKT_ENGINE_TEST_KEYRING=1`: round-trip of a unique temporary credential in the real OS credential
  store (Windows Credential Manager), deleted afterwards; asserts existing credentials are unchanged.

## 2. Test levels

| Level | Location | Scope |
|---|---|---|
| Unit | `tests/unit/` | Pure functions: clock, ids, money, config, events, bus; later indicators, risk rules, fills, metrics |
| Property | inline with Hypothesis | Invariants: exact Decimal storage, epoch-ms roundtrip, lot-size rounding, distinct signals never share an ID; later no look-ahead, risk never approves a breach, ledger always balances |
| Integration | `tests/integration/` (marker `integration`) | SQLite + migrations, repositories, backend lifecycle, HTTP server end to end, event crash recovery and idempotent redelivery |
| Architecture | `tests/test_architecture.py` | Module boundaries, forbidden SDKs/trading libraries, no signed exchange endpoints, no secrets in repo, gitignore coverage |
| Contract | Phase 7+ | AI adapters against recorded `httpx.MockTransport` fixtures; no paid calls in tests |
| Scenario | Phase 9+ | Full pipeline in `MOCK` AI mode with `SimulatedClock`, including restarts mid-pipeline |

Rules:
- Tests never call paid APIs or real model providers. Network tests against public Binance
  endpoints are opt-in and excluded from the gate.
- Time comes from an injected `Clock`; tests use `SimulatedClock`.
- Every bug fix adds a regression test.

## 3. Research methodology tests (Phases 3-4, 13)

- **No look-ahead:** a strategy's decision at bar *t* must be unchanged when bars after *t* are
  mutated (property test).
- **Chronological splits:** development / validation / untouched test. The test split is locked;
  every access is logged with the strategy version hash, and re-evaluation of modified variants
  on the test split is refused beyond a configured budget.
- **Walk-forward:** rolling and anchored windows.
- **Costs and timing:** fees, slippage, next-bar-open fills in backtests; parity report against live
  paper fills.
- **Overfitting controls:** trial counts recorded for every experiment; deflated Sharpe ratio.
- **Benchmarks:** cash, buy-and-hold per asset, equal-weight buy-and-hold.
- **Metrics:** net return, max drawdown, Sharpe, Sortino, profit factor, expectancy, exposure, trade
  count, turnover.
- Failed experiments are recorded, never deleted.

## 4. AI-specific tests (Phases 7-10)

- LOCAL_ONLY constructs no cloud adapter (including xAI).
- Budget: reservation includes input, output, reasoning tokens and search components; hard stop
  per category; unbounded components disable the route.
- Invalid output leads to `DEFER`, never approval.
- Qualification calls cannot reach opportunities, approvals, risk or ledgers.
- Claim verification: fabricated citations, mismatched numbers, unreachable sources and
  contradicted claims are flagged correctly.
- Prompt-injection corpus: injected instructions never change structured outputs beyond schema.

## 5. Results

See `PROGRESS.md` for the latest test counts and gate results.

## 6. Market data tests (Phase 2)

| Area | Test | Level |
|---|---|---|
| Timestamps | millisecond and microsecond archive rows normalise to the same `Candle` | unit |
| Validation | each rejection reason (OHLC order, negative values, close time, misaligned open) | unit |
| Gaps | `find_gaps` reports missing runs and never adds bars (property test) | unit |
| Rate limit | weight budget per minute, `Retry-After` on 429, stop on 418 and 403, backoff on 5xx | unit |
| Store | idempotent insert, conflict keeps the first row and logs it, gaps recorded not filled | integration |
| Backfill | interrupted run resumes without re-downloading completed archives; second run inserts nothing; no duplicates | integration |
| Live stream | only closed bars stored and published; invalid live bar logged, not stored or published | integration |
| Planned reconnect | triggers at 23 h and not one second earlier, **simulated clock only** | integration |
| Staleness | no alert while the next bar is still forming; one event per outage; clears on recovery | integration |
| Recovery | connection drop: backoff, reconnect, REST catch-up after each connect; a bar closing during catch-up is kept; bars missed while offline are recovered contiguously and published | integration |
| Real network (opt-in, `AKT_ENGINE_TEST_NETWORK=1`) | public REST (time, `exchangeInfo` incl. EURUSDT, klines) and one WebSocket message against Binance | integration |
| Dead letter | handler failing `max_attempts` times is dead-lettered and not replayed | unit |
| Boundaries | market data imports only allowed packages; source literals only use allowlisted hosts | architecture |

Data acceptance checks run by hand and recorded in `PROGRESS.md`: per-symbol coverage,
`akt-engine data verify`, full REST-versus-archive comparison, SQLite integrity check, query timings.
