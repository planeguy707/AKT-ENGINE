# AKT Engine AI Provider Specification

Status: authoritative design. Implementation: Phase 7 (gateway), Phase 8 (search), Phases 9-10
(agents). Last updated: 2026-12-03.

## 1. Principles

- One provider-agnostic AI Gateway (`akt_engine.ai_gateway`). No agent imports a provider SDK.
- Adapters use raw HTTPX: uniform timeouts, no vendor SDK dependencies, testable with
  `httpx.MockTransport`.
- No model name appears in Python business logic. Models are configured in `config/ai_routing.yaml`
  through logical aliases.
- Switching to fully local AI is a configuration change.

## 2. Contracts (sketch)

```python
class AIRequest(BaseModel):
    request_id: UUID; correlation_id: UUID
    agent: AgentRole; task: TaskType
    purpose: Literal["operational", "qualification", "research"]
    messages: list[Message]          # untrusted content inside tagged data blocks
    output_schema: str               # registered Pydantic schema name
    max_input_tokens: int; max_output_tokens: int; max_reasoning_tokens: int | None
    search: SearchSpec | None        # provider-neutral server-side search request
    timeout_s: float; temperature: float

class SearchSpec(BaseModel):
    sources: set[Literal["web", "x"]]
    allowed_domains: list[str] | None; allowed_handles: list[str] | None
    from_date: date | None; to_date: date | None
    max_search_calls: int; max_results: int

class AIResponse(BaseModel, Generic[T]):
    status: Literal["OK", "INVALID_OUTPUT", "TIMEOUT", "BUDGET_DENIED",
                    "POLICY_DENIED", "PROVIDER_ERROR"]
    parsed: T | None
    provider: str; model: str; attempts: int; latency_ms: int
    usage: Usage                     # see §6
    cost_eur: Decimal

class ModelCapabilities(BaseModel):
    is_local: bool
    structured_output: bool
    context_window: int
    reports_reasoning_tokens: bool
    server_side_tools: set[Literal["web_search", "x_search"]]

class ProviderAdapter(Protocol):
    name: str; is_local: bool
    def capabilities(self, model: str) -> ModelCapabilities: ...
    async def complete(self, req: ProviderRequest) -> ProviderResult: ...
```

## 3. Adapters

| Adapter | Locality | Default | Notes |
|---|---|---|---|
| `mock` | local | MOCK mode | Deterministic, scripted responses for tests |
| `ollama` | local | enabled when configured | `format` = JSON schema for structured output |
| `openai_compat` | cloud or local | disabled | Any OpenAI-compatible endpoint (incl. local servers such as llama.cpp/vLLM) |
| `anthropic` | cloud | disabled | Structured output via tool/structured-output features |
| `xai` (Grok) | cloud | **disabled** | See §9 |

Structured output is always re-validated with Pydantic regardless of provider guarantees.

## 4. Operating modes

| Mode | Behaviour |
|---|---|
| `LOCAL_ONLY` | Cloud adapters are **not constructed**. No external inference request is possible. |
| `HYBRID` | Local models for routine work; permitted cloud models for difficult analysis. |
| `CLOUD_ONLY` | Configured cloud providers only (benchmarking or alternative operation). |
| `MOCK` | Only the mock adapter is constructed. Offline and reproducible. |

## 5. Routing

```yaml
# config/ai_routing.yaml (Phase 7, illustrative)
mode: HYBRID
models:
  local_fast:   {provider: ollama, model: "<set by user>"}
  local_large:  {provider: ollama, model: "<set by user>"}
  cloud_strong: {provider: anthropic, model: "<set by user>"}
routes:
  senior_analyst: {primary: cloud_strong, fallback: [local_large], escalate_on: [high_conflict]}
  manager:        {primary: local_large, fallback: []}
  intel_extract:  {primary: local_fast, fallback: []}
```

- Each agent has an independent route: primary alias, ordered fallbacks, escalation conditions.
- A fallback alias is used only if its model is **qualified** for that role (§8).
- A request needing a capability the route lacks (for example search) returns `POLICY_DENIED`;
  it never silently drops the capability.
- Bounded retries (max 2 for transport errors, 1 for schema repair), per-call timeouts.

## 6. Budget enforcement

The budget ledger tracks spend per category, per provider, per agent, per day and per month.

**Reservation before every billable call** is the worst case of each component, priced separately:

```
reserve = input_tokens_estimate      × input_price
        + max_output_tokens          × output_price
        + max_reasoning_tokens       × reasoning_price   (if billed separately or on top)
        + max_search_calls           × search_call_price
        + max_results                × per_source_price  (if the provider bills per source)
```

- Input tokens are estimated conservatively (tokenizer if available, otherwise characters/3).
- Models that bill hidden reasoning tokens must declare `max_reasoning_tokens`; if the provider
  cannot bound reasoning tokens, the reservation uses the model's maximum output allowance.
- If any component cannot be bounded before the call, the route is disabled.
- If the reservation would exceed any applicable cap, the request is re-routed to a qualified local
  model or denied with `BUDGET_DENIED`.

**Settlement after the call** records actual `Usage`:
`input_tokens`, `cached_input_tokens`, `output_tokens`, `reasoning_tokens`, `search_calls`,
`search_sources`, plus the price-table version used. The difference to the reservation is released.

**Categories and caps** (initial):

| Category | Cap (EUR/month) | Charged items |
|---|---|---|
| `cloud_ai` | 15 | tokens of all cloud providers, web search |
| `x_data` | 3 (0 while disabled) | X API usage and Grok `x_search` |
| `qualification` | sub-cap inside `cloud_ai`, set per authorised run | all qualification calls |
| per provider | default 0 for newly enabled providers | — |

Prices live in a versioned price table in `ai_routing.yaml` with an effective date and a manually
set USD→EUR rate. Calls to a model without a current price entry are denied. Alerts at 50/80/100%.
Local inference is recorded with cost 0 but its tokens and latency are still tracked.

## 7. Degradation levels

| Level | Trigger | Behaviour |
|---|---|---|
| `NORMAL` | All required routes healthy and within budget | Routing as configured |
| `LOCAL_FALLBACK` | Cloud unavailable or cloud budget exhausted | Only qualified local models. Normal paper trading continues only if every required assessment is valid. |
| `DEFERRED` | No valid assessment possible, or assessments unreliable | No new simulated entries. Deterministic exits, portfolio monitoring and risk management continue. |

- Required AI assessments are never silently skipped.
- Entering and recovering from a degraded level emits `SystemModeChanged` and a Telegram alert.
- On recovery, deferred opportunities are revalidated (math eligibility, staleness, price drift)
  before reconsideration; expired ones become `EXPIRED`.
- The mathematics-only research portfolio is unaffected by AI availability.

## 8. Model qualification

A model may serve an operational role only after passing qualification for that role.

- **Test set** per role: fixed, versioned cases with expected structured outputs (from recorded
  evidence bundles), including prompt-injection and conflicting-evidence cases.
- **Metrics**: schema validity rate, citation accuracy, claim-verification accuracy (intel roles),
  agreement with reference decisions, refusal of injected instructions, latency, cost per case.
- **Thresholds** per role in config. Results stored in `ai_model_qualifications` with model,
  provider, test-set version, metrics and pass/fail.

**Isolated qualification runs.** Qualification of a cloud provider that is not yet operationally
approved is allowed only when:
1. A human explicitly authorises the run (`akt-engine ai qualify <provider> --role <role> --budget-eur <n>`),
   recorded in `audit_log` with the budget and test-set version.
2. The run has its own hard budget (charged to the `qualification` category) and stops when it is
   reached.
3. Requests carry `purpose="qualification"`. The gateway refuses to return qualification responses
   to the orchestrator, and qualification code has no access to opportunities, approvals, risk or
   ledgers. It reads only the frozen test set and writes only qualification results.
4. Inputs are recorded historical bundles, never live opportunities, so results cannot influence
   the active paper portfolio.

Qualification success does not grant operational use. Operational approval is a separate,
explicit human action (§9 gate 5).

## 9. Grok (xAI) provider

Optional cloud provider, **disabled by default**.

- Adapter `ai_gateway/adapters/xai.py`, raw HTTPX against the official xAI API; chat reuses the
  OpenAI-compatible adapter base. No `xai-sdk` dependency. Consumer subscriptions (SuperGrok, X
  Premium) are not API access and are never used through unofficial means.
- Server-side `web_search` and `x_search` are exposed only through the provider-neutral
  `SearchSpec`. The current API surface for search (it has changed before) is verified in Phase 7/8.
- **Search-enabled calls produce evidence, never decisions.** Search runs only in the intelligence
  role; output is a list of claims with citation URLs that goes through claim verification
  (AGENT_PROTOCOL §6).

| Role | Search | Effect |
|---|---|---|
| External intelligence analysis | web + X allowed | Evidence items only |
| Senior Analyst (alternative/benchmark) | off | Normal report when routed as primary |
| Manager benchmarking | off | Shadow only, never acted on |
| Independent reviewer | off | Can only defer or escalate |

**Enablement gates** (all required; otherwise the adapter is never constructed):
1. `providers.xai.enabled: true`.
2. API key present in the secret store.
3. Dated price-table entries for every model and search type used (tokens incl. reasoning, search
   calls, sources).
4. Qualification passed for each role (§8; isolated authorised runs are allowed before approval).
5. User approval recorded in `audit_log` (`akt-engine ai approve-provider xai --role <role>`).

Data sent: public market data, public news, paper-portfolio figures only (`allowed_data_classes`).
Never secrets or credentials. Current pricing, API specifications and data-retention terms are
verified and recorded in `DECISIONS.md` before gate 5.

## 10. Data sensitivity per provider

Each provider config declares `allowed_data_classes` (`public_market`, `public_news`,
`paper_portfolio`, `user_submitted`). The gateway rejects requests containing other classes.
