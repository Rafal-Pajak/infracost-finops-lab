# AI Budget & Cost Circuit Breaker Simulation

> **Local simulation only.** This example makes **no live LLM calls**, uses no network, no cloud
> account and no API keys. It replays a JSON event stream against a policy. Thresholds, prices and
> budgets are **illustrative demonstration values**, not vendor prices and not a production policy.

> **Budget alerts alone do not reserve money.** A cloud budget alert (for example an Azure
> Consumption Budget or AWS Budgets notification) only tells you that spend crossed a line, usually
> hours after the fact. The only thing that holds funds is a **reservation made before the model call**,
> which is what this simulator models.

## What it models

```mermaid
flowchart TD
    A["Application request"] --> B["Reserve worst-case cost"]
    B --> C{"Projected utilization<br/>(settled + open reservations + this one)"}
    C -->|"< 70%"| D["Primary model"]
    C -->|"70% to < 85%"| W["Primary model + early warning"]
    C -->|"85% to < 95%"| O["Primary model + optimization recommendation"]
    C -->|"95% to < 100%"| F{"Application allows fallback?"}
    F -->|yes| G["Re-price on approved cheaper model"]
    F -->|no| N["Primary model, flagged near limit"]
    C -->|">= 100%"| X["Deny or defer, no reservation held"]
    D --> S["Settle against actual tokens"]
    W --> S
    O --> S
    G --> S
    N --> S
    S --> C
```

| Projected utilization after reservation | Decision |
| :--- | :--- |
| below 70% | `NORMAL` |
| 70% to below 85% | `WARNING` |
| 85% to below 95% | `OPTIMIZATION_RECOMMENDED` |
| 95% to below 100% | `FALLBACK` (re-priced on an approved cheaper model) or `NEAR_LIMIT_NO_FALLBACK` if the application does not allow it |
| 100% or more | `DENIED` (or `DEFERRED` when `on_exhausted` is `defer`) |

Exactly 70%, 85%, 95% and 100% fall in the *higher* band. Comparisons are exact `Decimal`, no floats.

Modelled separately, per application: **budget**, **request rate limit** (fixed window), **inference
profile** (primary model plus approved fallbacks) and **cost allocation** (`cost_center`,
`product_domain`).

## Rules the simulator enforces

- **Reservation:** worst case = `est_input_tokens x input price + max_output_tokens x output price`.
  Open reservations count against the budget, so two requests competing for the last funds cannot both win.
- **Settlement:** the reservation is released and the **actual** cost (at the reserved model's price) is booked.
  Actual usage above the reservation is booked and flagged, not hidden.
- **Cancel:** releases the reservation and books nothing. Cancel after settlement is refused.
- **Idempotent retry:** the same `request_id` returns the stored result (`idempotent_replay: true`), reserves
  nothing again and does not consume rate limit. Same id with a different payload is `IDEMPOTENCY_CONFLICT`.
- **Fallback validation:** a model is usable only if it is the application's primary or is listed in the
  application's `allowed_fallback_models`. Policy loading also requires every allowed fallback to be approved by the
  inference profile and to be no more expensive than the primary. Anything else is refused (`DISALLOWED_MODEL`).
- **Inputs:** token counts are raw non-negative integers. Floats (`1.5`, `2.0`), booleans, negatives, NaN and
  infinity raise `ValueError`. Prices and budgets are decimal strings.
- **Determinism:** events are processed strictly in order. "Concurrent" requests at the same timestamp are
  resolved by arrival order.

An API key identifies usage within a plan. It is not proof of the caller's identity or permissions, which
need separate verification. This simulation does not model authentication.

## Files

| File | Purpose |
| :--- | :--- |
| `budget_policy.json` | Thresholds, model prices, inference profiles, per-application budget / rate limit / fallback rules / cost allocation |
| `sample-requests.json` | Illustrative stream: normal, threshold crossings, concurrent competition, retry with the same id, cancellation, disallowed model |
| `simulate_budget.py` | The simulator (`BudgetSimulator`, `simulate()`, CLI) |
| `test_simulate_budget.py` | Unit tests |

## Run

```bash
python3 examples/ai-budget-simulation/simulate_budget.py                 # decision table
python3 examples/ai-budget-simulation/simulate_budget.py --output /tmp/sim.json
python3 -m unittest discover -s examples/ai-budget-simulation -v
```
