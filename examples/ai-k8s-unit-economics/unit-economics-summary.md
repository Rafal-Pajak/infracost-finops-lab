# AI & Shared Kubernetes Unit Economics Summary

*Auto-generated from `sample-ai-k8s-focus-3m.csv` (FOCUS 1.0 `EffectiveCost`, `ChargeCategory=Usage`) joined with `business-telemetry-3m.csv` by `unit_economics_report.py`.*

## Total Spend vs. Unit Cost

Total spend rises while the cost to serve one thousand transactions falls.

```mermaid
xychart-beta
    title "Total Effective Cost (USD)"
    x-axis ["2026-10", "2026-11", "2026-12"]
    y-axis "Effective Cost (USD)" 0 --> 4000
    bar [2940.06, 3233.99, 3720.26]
```

```mermaid
xychart-beta
    title "Cost per 1,000 Processed Transactions (USD)"
    x-axis ["2026-10", "2026-11", "2026-12"]
    y-axis "USD per 1k transactions" 0 --> 1
    line [0.75, 0.73, 0.71]
```

| Month | Total effective cost | Cost per 1k transactions | AI cost per 1k inferences | Avg cost per 1k tokens |
| :--- | ---: | ---: | ---: | ---: |
| `2026-10` | $2,940.06 | $0.75 | $4.02 | $0.00206 |
| `2026-11` | $3,233.99 | $0.73 | $3.11 | $0.00196 |
| `2026-12` | $3,720.26 | $0.71 | $2.39 | $0.00190 |

## Month-over-Month Spend Classification

Each domain is judged on its own business driver (checkout: transactions, search-ai: AI inferences, analytics: active tenants). Unit cost = domain total cost (dedicated + allocated shared) ÷ driver volume.

- **GOOD SPEND (Healthy Scale):** spend rises and unit cost is flat or falls (`<= 0%`).
- **BAD SPEND (Efficiency Drift):** spend rises and unit cost rises by more than `+10%`.
- **OPTIMIZED:** spend falls while business volume holds or grows.
- **NORMAL (Within Tolerance):** anything else.

| Month | Domain | Driver | Spend MoM | Volume MoM | Unit Cost MoM | Classification |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `2026-11` | `analytics` | ActiveTenants | -9.8% | +0.0% | -9.8% | **OPTIMIZED** |
| `2026-11` | `checkout` | ProcessedTransactions | +7.1% | +15.0% | -6.8% | **GOOD SPEND (Healthy Scale)** |
| `2026-11` | `search-ai` | AiInferences | +23.2% | +75.0% | -29.6% | **GOOD SPEND (Healthy Scale)** |
| `2026-12` | `analytics` | ActiveTenants | +21.6% | +2.5% | +18.7% | **BAD SPEND (Efficiency Drift)** |
| `2026-12` | `checkout` | ProcessedTransactions | +6.5% | +15.9% | -8.1% | **GOOD SPEND (Healthy Scale)** |
| `2026-12` | `search-ai` | AiInferences | +21.1% | +71.4% | -29.4% | **GOOD SPEND (Healthy Scale)** |

## Unit Costs by Product Domain

| Month | Domain | Total cost | Per active tenant | Per 1k transactions | AI per 1k inferences | Per 1k tokens |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `2026-10` | `analytics` | $558.74 | $13.97 | $0.93 | n/a | n/a |
| `2026-10` | `checkout` | $1,270.10 | $10.58 | $0.53 | $4.80 | $0.00320 |
| `2026-10` | `search-ai` | $1,111.22 | $13.07 | $1.23 | $3.44 | $0.00150 |
| `2026-11` | `analytics` | $504.00 | $12.60 | $0.87 | n/a | n/a |
| `2026-11` | `checkout` | $1,360.80 | $10.80 | $0.49 | $3.38 | $0.00319 |
| `2026-11` | `search-ai` | $1,369.19 | $14.57 | $1.24 | $2.92 | $0.00148 |
| `2026-12` | `analytics` | $613.06 | $14.95 | $1.02 | n/a | n/a |
| `2026-12` | `checkout` | $1,449.46 | $10.90 | $0.45 | $2.44 | $0.00317 |
| `2026-12` | `search-ai` | $1,657.74 | $15.35 | $1.14 | $2.36 | $0.00148 |

## Latest Period (2026-12) Showback & Shared Kubernetes Allocation

The shared pool (control plane, ingress, observability) is split in proportion to each domain's dedicated Kubernetes node cost.

| Product Domain | Dedicated ($) | Allocated Shared Pool ($) | Total ($) |
| :--- | ---: | ---: | ---: |
| `analytics` | $555.03 | $58.03 | **$613.06** |
| `checkout` | $1,367.69 | $81.77 | **$1,449.46** |
| `search-ai` | $1,581.24 | $76.50 | **$1,657.74** |

## Reconciliation

- Reconciliation [OK] 2026-10: dedicated $2,736.96 + allocated shared pool $203.10 = $2,940.06; FOCUS effective total $2,940.06 (billed $3,150.30)
- Reconciliation [OK] 2026-11: dedicated $3,024.79 + allocated shared pool $209.20 = $3,233.99; FOCUS effective total $3,233.99 (billed $3,445.62)
- Reconciliation [OK] 2026-12: dedicated $3,503.96 + allocated shared pool $216.30 = $3,720.26; FOCUS effective total $3,720.26 (billed $3,950.12)

## Token Cost Model vs. FOCUS EffectiveCost

Modelled from raw token counts (`token-usage-3m.csv`) x per-token Decimal rates (`token-pricing.json`, tariff 2026-q4-lab-1); sample data, not invoice-verified. **Memo only: modelled cost is shown beside FOCUS and is never added to showback or totals.** Variance = FOCUS EffectiveCost - modelled cost. A model with any unmeasured token type has no total and no variance.

| Month | Domain | Application | Provider / Model | Tariff | Modelled | FOCUS effective | Variance | Cached input | Reasoning cost | Status |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| `2026-10` | `checkout` | checkout-assistant | Azure / `gpt-4.1-mini-assistant` | 2026-q4-lab-1 | $432.00 | $432.00 | +$0.00 | 29.0% | 0.0% | `OK` |
| `2026-10` | `search-ai` | search-assistant | AWS / `claude-haiku-class` | 2026-q4-lab-1 | $412.80 | $412.80 | +$0.00 | 22.2% | 0.0% | `OK` |
| `2026-11` | `checkout` | checkout-assistant | Azure / `gpt-4.1-mini-assistant` | 2026-q4-lab-1 | $507.00 | $507.00 | +$0.00 | 20.0% | 0.0% | `OK` |
| `2026-11` | `search-ai` | search-assistant | AWS / `claude-haiku-class` | 2026-q4-lab-1 | $612.80 | $613.20 | +$0.40 | 13.5% | 0.0% | `OK` |
| `2026-12` | `checkout` | checkout-assistant | Azure / `gpt-4.1-mini-assistant` | 2026-q4-lab-1 | $585.50 | $585.60 | +$0.10 | 20.0% | 0.0% | `OK` |
| `2026-12` | `search-ai` | search-assistant | AWS / `claude-haiku-class` | 2026-q4-lab-1 | n/a | $849.60 | n/a | n/a | n/a | `INCOMPLETE_TOKEN_DATA` |
