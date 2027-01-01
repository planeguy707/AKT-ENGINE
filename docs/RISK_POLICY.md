# AKT Engine Risk Policy

Status: authoritative design. Implementation: Phase 5. Last updated: 2026-12-03.

## 1. Principle

The Risk Guardian is a pure deterministic function:

```
evaluate(intent, portfolio_snapshot, market_snapshot, policy, clock) -> RiskDecision
```

No I/O, no AI, no randomness. It runs last on every simulated entry and exit, for automated and
human-approved paths alike. No AI output, human approval or Telegram command can override a
rejection.

## 2. Rules (initial; values in `config/risk_policy.yaml`)

| Rule | Applies to |
|---|---|
| Spot only: no leverage, no shorting, no borrowing | all |
| Max position size as % of equity, per asset | entries |
| Max total exposure as % of equity | entries |
| Max open positions | entries |
| Daily loss limit → pause new entries until next UTC day | entries |
| Max drawdown from equity peak → halt new entries until human resume | entries |
| Max trades per day; cooldown after N consecutive losses | entries |
| Market data age ≤ limit (from `observed_at`) | all |
| Signal age ≤ strategy expiry | entries |
| Price drift since signal ≤ limit | entries |
| Spread / liquidity within limits | all |
| Exchange filters: lot size, tick size, minimum notional | all |
| Idempotency key not previously used | all |
| System mode allows entries (not paused, not `DEFERRED`, no failed reconciliation) | entries |

Exits (including stop-loss) are always allowed when data is valid, even when entries are paused.

## 3. Change control

- `risk_policy.yaml` is versioned in git and hashed at startup; the hash is logged and recorded.
- Changes: edit file, run `akt-engine risk apply --confirm` (shows diff, records `audit_log` entry),
  restart backend. There is no API endpoint, AI path or Telegram command that modifies it.
- The research lab may propose policy changes as versioned proposals only.

## 4. Testing

- Unit tests per rule with boundary values.
- Hypothesis property test: no randomly generated intent that breaches any limit is approved for any
  randomly generated portfolio and market snapshot.
- Exits remain possible under every pause/halt state.
