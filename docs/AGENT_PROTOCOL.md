# AKT Engine Agent Protocol

Status: authoritative. Last updated: 2026-12-03 (Phase 1).
Implemented so far: event envelope, payload registry, system events (Phase 1).

## 1. Event envelope (implemented: `akt_engine.contracts.events`)

Every event crossing a module boundary is an immutable `EventEnvelope`:

| Field | Meaning |
|---|---|
| `event_id` | UUID4, unique; the event log rejects duplicates |
| `event_type` | PascalCase name registered in the catalog |
| `schema_version` | Integer ≥ 1; payload schemas are versioned, never edited in place |
| `occurred_at` | When it happened at the source (market or publication time), aware UTC |
| `observed_at` | When AKT Engine received or produced it, aware UTC |
| `correlation_id` | Shared by all events of one opportunity or workflow |
| `causation_id` | `event_id` of the event that caused this one |
| `source_module` | Producing module (`snake_case`) |
| `payload` | JSON object validated against the registered payload model |

Rules:
- Envelopes and payloads forbid unknown fields. Naive datetimes are rejected.
- `akt_engine.contracts.catalog.ALL_PAYLOAD_TYPES` is the single list of accepted payloads.
  Unregistered types cannot be created, published or subscribed to.
- The bus re-validates the payload on publish, persists, then dispatches. Delivery semantics:
  `ARCHITECTURE.md` §6.1.
- Changing a payload schema means adding a new `SCHEMA_VERSION`, not editing the old one.

## 2. Event catalog

Implemented: `SystemStarted`, `SystemStopped` [1]; `MarketBarClosed`, `MarketDataStale` [2].

Gaps are recorded in `data_quality_issues`; no `MarketDataGap` event exists yet.

Planned (phase in brackets): `SignalGenerated` [3], `PortfolioSnapshot` [6], `OrderIntentCreated` [6], `RiskDecisionMade` [5],
`OrderFilled` [6], `BudgetThreshold` [7], `SystemModeChanged` [7], `IntelItemIngested` [8],
`ClaimVerificationCompleted` [8], `AnalystReportCreated` [9], `ManagerDecisionMade` [10],
`ApprovalRequested` [11], `ApprovalResolved` [11], `AgentHealth` [9].

## 3. Opportunity state machine (Phases 9-11)

Stored in one `opportunities` row with an optimistic `version` column.

```
SIGNALED -> INELIGIBLE                                   (terminal)
SIGNALED -> ANALYZING -> ANALYZED
ANALYZED -> MANAGER_REJECTED                             (terminal)
         -> MANAGER_DEFERRED -> (revalidate) -> SIGNALED or EXPIRED
         -> RESEARCH_REQUESTED -> ANALYZING
         -> MANAGER_ACCEPTED | ESCALATED
MANAGER_ACCEPTED/ESCALATED -> AWAITING_HUMAN (if strategy approval = required, or escalated)
AWAITING_HUMAN -> HUMAN_APPROVED | HUMAN_REJECTED | EXPIRED
MANAGER_ACCEPTED (automated) | HUMAN_APPROVED -> RISK_APPROVED | RISK_REJECTED
RISK_APPROVED -> FILLED | CANCELLED
```

Every transition is one database transaction followed by one event.

## 4. Identity and idempotency

- Deterministic IDs are UUIDv5 over canonical JSON `[kind, {fields, sorted}]`
  (`akt_engine.core.ids.deterministic_id`). JSON encoding is injective, so different field sets can
  never collide by encoding; a collision would require a SHA-1 collision inside UUIDv5.
- `signal_id(exchange, symbol, timeframe, strategy_id, strategy_version, bar_open_ms)`
  identifies one logical signal. Canonical forms are enforced so retries are idempotent:
  exchange lower-case, symbol upper-case alphanumeric, timeframe exact Binance-style
  (`1m` minute ≠ `1M` month), `strategy_id` snake_case, `strategy_version` canonical semver
  (no leading zeros), `bar_open_ms` = bar **open** time, non-negative, aligned to fixed-length
  timeframes (close times such as `...59999` are rejected). Non-canonical input raises.
- Signals are portfolio-independent. `opportunity_id(signal_id, portfolio_id)` identifies one
  portfolio's handling of a signal (`main`, `math_only`, future portfolios).
- Adding a new identity dimension later (for example `market_type`) creates a new ID space;
  it must be a recorded decision because stored IDs change.
- Order intents carry an idempotency key claimed in `idempotency_keys` before execution.
- Telegram `update_id` and approval `request_id` are single-use.

## 5. Agent contracts (Phases 9-10)

An agent is a class with `async handle(input: InputModel) -> OutputModel`. It receives an
`AIClient`, a `Clock` and a read-only evidence bundle. It has no database session, no network
client, no secret store and no tools.

Senior Analyst output (sketch):
- `signal_id`, `stance` (support / oppose / neutral), `confidence` (0-1), `conflicts` (list),
  `uncertainty` (text), `cited_evidence_ids` (list), `data_freshness_ok` (bool).

Manager output (sketch):
- `signal_id` (must be in the eligible set provided), `decision`
  (accept / reject / defer / request_research / escalate), `size_fraction` (0 ≤ x ≤ 1 of the
  math-engine proposed size), `reasons`, `cited_evidence_ids`.

Validator rules applied by the orchestrator, not the agent:
- Output must parse against the schema. One retry with the validation error, then `INVALID_OUTPUT`
  and the opportunity becomes deferred.
- `signal_id` must exist in the eligible set; otherwise the output is rejected.
- `size_fraction` > 1, changed direction or a new symbol: rejected.
- Every cited evidence ID must exist in the bundle provided to that call.
- Numbers used downstream come from the math engine, never from AI text.
- Shadow agents (benchmark Manager, independent reviewer) can only add friction
  (defer or escalate). They can never approve or increase size.

## 6. Evidence and claim verification (Phase 8)

Citation presence alone never establishes credibility.

1. **Extraction.** Each intel item yields atomic claims (who, what, when, quantity) with the
   source URL and the passage the claim was extracted from.
2. **Retrieval.** The cited source is fetched by AKT Engine itself (allowlisted domains, size and time
   limits, no script execution), not trusted from the model's summary.
3. **Support check.** A deterministic first pass (does the quoted passage exist in the fetched
   document; do numbers, dates and named entities match) followed, when needed, by an AI
   entailment check with structured output `supported / contradicted / not_found`.
4. **Status** per claim:
   - `verified`: supported by the source, plus independent corroboration for high-impact claims
     (two unrelated sources, or one official primary source).
   - `single_source`: supported by its only source; usable with reduced weight.
   - `unverifiable`: source unreachable, paywalled, deleted, or the passage is not found.
   - `contradicted`: the source does not say what the claim says.
5. **Use.** `unverifiable` and `contradicted` claims are kept for audit but excluded from the
   evidence bundle used for decisions, or included only with an explicit flag that the agents
   must surface as uncertainty. A high-impact trigger requires `verified` status.
6. **Credibility score** combines source reputation, primary vs secondary source, verification
   status, recency and corroboration. It is computed deterministically; AI may supply inputs
   (entailment verdicts) but not the score.
7. Grok or any search-enabled model output is treated exactly like any other untrusted source and
   goes through steps 1-6.

## 7. Untrusted content handling

- News, posts, search results, API responses and AI outputs are untrusted.
- Untrusted text enters prompts only inside clearly delimited data blocks with an instruction that
  it is data, never instructions.
- Agent outputs are restricted to schema fields (enums, bounded numbers, ID references, short text).
  Free text is displayed to humans but never parsed into actions.
