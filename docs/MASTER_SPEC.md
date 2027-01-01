# AKT Engine Master Specification

Status: authoritative. Last updated: 2026-12-03 (Phase 1).
If any other document, code comment or AI instruction conflicts with this file, this file wins
until it is changed through a recorded decision in `DECISIONS.md`.

## 1. Purpose

AKT Engine is a modular, multi-agent cryptocurrency **trading research and paper-trading** platform
with a native Windows desktop application. It collects market data and external intelligence,
evaluates simple deterministic strategies, uses AI agents to interpret evidence, and simulates
trading a virtual portfolio under deterministic risk controls.

AKT Engine does not assume profitability. Finding that no strategy has an edge after costs is a valid
and documented outcome.

## 2. Hard boundaries (non-negotiable in this version)

1. All financial execution is simulated. There is no private Binance account access, no
   authenticated exchange trading, no real-money execution and no activatable live-trading switch.
   `execution_mode` accepts only `paper`. Future live execution requires a separate eligibility,
   authorisation, security and validation review and is out of scope.
2. The Independent Risk Guardian runs last on every simulated action. No AI output and no human
   approval can override it.
3. The Manager AI cannot create opportunities that fail mathematical eligibility.
4. AI agents have no shell access, no credentials, no database write access, no risk-configuration
   access and no order-execution access.
5. No agent imports a model provider SDK. All inference goes through the provider-agnostic AI
   Gateway. Switching to fully local AI must not require changes to agents or the math engine.
6. Invalid, missing or unverifiable AI output never becomes an approved action. The fallback is
   deferral.
7. Automated research may propose changes but never deploys them. Every change needs reproducible
   tests, independent validation, a versioned proposal, human approval and rollback support.
8. Secrets are never committed or stored in YAML configuration.
9. No unauthorised scraping or methods that violate platform terms.
10. Displayed metrics are never fabricated. Demonstration or unavailable data is labelled.

## 3. Confirmed requirements

| Topic | Decision |
|---|---|
| Language | Python 3.12 (pinned in `.python-version`, `requires-python >=3.12,<3.13`) |
| Dependencies | uv with committed `uv.lock` |
| Desktop | PySide6 + Qt Quick/QML, separate process from the backend |
| Backend | Independent Python process; GUI may close while simulations continue |
| Market data | Binance Spot **public** market data only |
| Assets | BTC, ETH, XRP, SOL |
| Signal source | USDT pairs (BTCUSDT, ETHUSDT, XRPUSDT, SOLUSDT): deepest liquidity and history |
| Portfolio currency | EUR, starting balance EUR 1,000; conversion at the observed EURUSDT rate with modelled fee and spread |
| Primary timeframe | 1h closed bars |
| Modes | Historical backtesting and paper trading |
| Budget | EUR 10–30/month operating cost (excludes subscriptions, hardware, electricity) |
| AI | Hybrid local/cloud with mandatory future fully-local compatibility |
| Intelligence | Crypto news, economic calendars, official announcements, regulators; X optional |
| Scheduling | Scheduled and event-driven analysis |
| Human review | Telegram, strategy-dependent expiry, replay protection |
| Approval policy | Per strategy (`approval: required | automated`); new strategy versions default to `required` |
| Hosting | Development on Windows; production backend on a small rented Linux server; GUI stays on Windows |

Development hardware: Ryzen 7 5800X, RTX 3060 12 GB, 32 GB RAM.

## 4. Operating modes

- Execution: `paper` only.
- AI modes: `LOCAL_ONLY`, `HYBRID`, `CLOUD_ONLY`, `MOCK` (see `AI_PROVIDER_SPEC.md`).
  `LOCAL_ONLY` means local inference only; market data collection may still use the network.
- AI degradation levels: `NORMAL`, `LOCAL_FALLBACK`, `DEFERRED` (see `AI_PROVIDER_SPEC.md`).
- Portfolios: the main paper portfolio plus a separate **mathematics-only research portfolio**
  with no AI and no human gate, used as the baseline to measure AI contribution.

## 5. External intelligence

- Default sources: official exchange announcements, RSS news feeds, regulatory announcements,
  free economic calendars (for example FRED release calendar, central bank calendars).
- X is an optional provider with three modes: `disabled` (default), `manual` (allowlisted users
  submit posts via Telegram or the GUI; tagged `user_submitted`, still untrusted), `api`
  (official X API, selective monitoring, hard spending cap; initial cap EUR 3/month).
- Grok (xAI) search is an optional evidence source, disabled by default (see `AI_PROVIDER_SPEC.md`).
- The Intelligence Bot must work fully without X or Grok.
- Citation presence alone never establishes credibility; claims are checked against their sources
  (see `AGENT_PROTOCOL.md` §6).

## 6. Budget allocation (initial targets)

| Line | Cap (EUR/month) |
|---|---|
| Small Linux VPS | ~5 (when deployed) |
| Cloud AI (all providers, tokens + search) | 15 hard cap |
| X data (X API and Grok `x_search` combined) | 3 hard cap, default 0 while disabled |
| Headroom | ~7 |

Caps are enforced by the AI Gateway budget ledger, not by convention.

## 7. Open assumptions (to confirm when the relevant phase starts)

- Production server OS is Linux (systemd). Backend code is kept cross-platform.
- Local AI (Ollama) runs on the home RTX 3060 PC and is reached by the server over a private
  network (WireGuard/Tailscale). When the PC is off the system degrades as specified.
- Binance public endpoints remain accessible from the server's jurisdiction; `data-api.binance.vision`
  is the market-data-only fallback.
- Current pricing, API specifications and data-retention policies of all external providers
  (cloud AI, xAI, X, news) are verified during their implementation phases, never assumed.

## 8. Future expansion: equities and SEC EDGAR fundamentals (not in current scope)

Status: architectural requirement recorded 2027-01-01 (ADR-023). No implementation now.

AKT Engine will eventually support equities research and paper trading, including fundamental analysis
based on SEC EDGAR filings. This is a future expansion milestone (ROADMAP Phase 16). It starts only
after the cryptocurrency system has been validated (Phase 14 results report accepted by the user).

Until then:
- Cryptocurrency research and paper trading remain the sole implementation priority.
- No equity, SEC or other non-crypto code, dependencies, data downloads or provider accounts are
  added. The expansion must not delay or change the scope of any current phase.
- The hard boundaries in §2 apply unchanged to any future asset class. In particular there is no
  live trading, and equity data licensing, provider terms and SEC fair-access rules are verified
  in the phase that uses them, never assumed.

Design rule for all current work: shared infrastructure (contracts, storage, bus, risk, execution,
backtest, agents, API, GUI) must not hardcode cryptocurrency assumptions. Crypto-specific logic lives
in clearly named adapters and per-asset-class configuration. The target shared model (instrument
identifiers, asset classes, venues, quote currencies, market calendars, data providers,
per-asset-class strategy/execution/risk profiles) is specified in `ARCHITECTURE.md` §15.

## 9. Document map

| Document | Content |
|---|---|
| `ARCHITECTURE.md` | Modules, boundaries, processes, orchestration, security, recovery, desktop |
| `AGENT_PROTOCOL.md` | Event envelope, events, opportunity state machine, agent contracts, evidence rules |
| `AI_PROVIDER_SPEC.md` | AI Gateway, routing, modes, fallback, budget, qualification, Grok |
| `RISK_POLICY.md` | Risk Guardian rules and change control |
| `DATABASE_SCHEMA.md` | Tables, types, storage layout |
| `TESTING_PLAN.md` | Test levels, gates, research methodology tests |
| `ROADMAP.md` | Phases, dependencies, acceptance criteria |
| `PROGRESS.md` | Current status and completed work |
| `DECISIONS.md` | Architecture decision records |
