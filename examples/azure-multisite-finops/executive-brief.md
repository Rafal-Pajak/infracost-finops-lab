# Executive Brief: Cloud Cost Readout (FOCUS 1.0, December 2026)

**For:** CFO / C-Level. **Source:** `sample-focus-export-6m.csv` via `showback_report.py` (see [`showback-summary.md`](./showback-summary.md)). **Basis:** `EffectiveCost`, `ChargeCategory=Usage`.

> **Read this first:** The export is a lab sample, so these are illustrative numbers. It defines no approved budget, so the budget line below uses a stated reference. Business volumes (users, transactions) are not in the export.

## 30-Second Readout

- **December spend is `$276.50`.** It is down `15.6%` on November's `$327.55` and `3.5%` under the reference budget.
- **Every dollar is allocated.** The four sites plus the `$60.00` shared network pool reconcile exactly to `$276.50` (reconciliation `[OK]`).
- **Savings are mostly still on paper.** Of `$1,420/mo` identified, `$430/mo` (`30%`) is realised.
- **Two decisions are needed:** approve the Savings Plan, and mandate non-prod scheduling (below).

## 1. Budget vs. Actuals & Forecast

| Measure | Value | Variance vs. reference | Within the < 5% target? |
| :--- | ---: | ---: | :---: |
| **Reference budget** (Jul–Oct average, illustrative) | `$286.40` | n/a | n/a |
| **November actual** | `$327.55` | `+$41.15` (`+14.4%`) | No |
| **December actual** | `$276.50` | `-$9.90` (`-3.5%`) | **Yes** |
| **January forecast** (December run-rate held flat) | `$276.50` | `-3.5%` | Yes |
| **Annualised run-rate** | `$3,318.00` | n/a | n/a |

- **Cash vs. effective:** The cash charge (`BilledCost`) for December is `$284.60`. The Savings Plan benefit lowers the effective cost by `$8.10` to `$276.50`.
- **Forecast risk:** If November's network charge for `SITE-WAW-02` recurs (`$49.80` vs. `$19.50` in December), the month would reach about `$306.80` (`+7.1%` vs. reference, outside the target).
- **Watch item:** November's `+10.9%` total jump stayed below the `+20%` anomaly threshold and was classed `NORMAL`, although one site's network line (`vnet-waw-prod`) rose about 144% (`$20.40` to `$49.80`). `showback_report.py` now catches this automatically: its granular alerts (a site or resource line up more than `25%` MoM and more than `$15.00`) flag `vnet-waw-prod` and `SITE-WAW-02` for November (see [Granular Site & Resource Alerts](./showback-summary.md#granular-site--resource-alerts)).

## 2. Site-by-Site Comparison (December)

Shared network (`$60.00`: ExpressRoute `$36.00` + Azure Firewall `$24.00`) is split in proportion to each site's Virtual Network cost. `SITE-LDN-03` has no network line, so it carries no share.

| Site | Tier / Env | Direct | Shared network | **Total** | Share of spend | vs. Nov total |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `SITE-GDN-04` (hub) | `tier-1` / prod | `$73.65` | `$23.53` | **`$97.18`** | 35.1% | -0.8% |
| `SITE-KRK-01` | `tier-1` / prod | `$66.95` | `$17.51` | **`$84.46`** | 30.5% | +7.0% |
| `SITE-WAW-02` | `tier-1` / prod | `$60.60` | `$18.96` | **`$79.56`** | 28.8% | -35.4% |
| `SITE-LDN-03` | `tier-3` / non-prod | `$15.30` | `$0.00` | **`$15.30`** | 5.5% | -44.4% |
| **Total** | | `$216.50` | `$60.00` | **`$276.50`** | 100% | -15.6% |

- **Efficiency read:** Shared network adds about `21–24%` on top of each connected prod site's own cost. The non-prod site is `5.5%` of spend, as expected for `tier-3`.
- **Unit cost:** True unit costs (per user, per transaction) need business volumes per site, which this export does not contain. Supply them to turn this table into a unit-cost comparison.

## 3. Savings: Realised vs. Identified

Source: [Opportunity Register](../../docs/opportunity-register.md). Its scope (Azure, AWS and multi-cloud production) is broader than this sample export, so do not compare the two dollar totals directly.

| Status | Opportunities | Monthly | Annual |
| :--- | :--- | ---: | ---: |
| **Realised** | OPT-001, OPT-002 | `$430.00` | `$5,160.00` |
| **Approved** | OPT-003 | `$180.00` | `$2,160.00` |
| **In Review** | OPT-004 | `$360.00` | `$4,320.00` |
| **Identified** | OPT-005 | `$450.00` | `$5,400.00` |
| **Total identified** | | **`$1,420.00`** | **`$17,040.00`** |

Only `30%` of the identified value is realised. The largest remaining item, `OPT-005`, needs your decision.

## 4. Decisions Required

### Decision 1: Approve a 1-Year No-Upfront Compute Savings Plan (`OPT-005`)

| | |
| :--- | :--- |
| **Ask** | Commercial sign-off to cover about 70% of the steady-state compute baseline across Azure and AWS |
| **Estimated benefit** | `$450/mo`, `$5,400/yr` (Opportunity Register) |
| **Payback period** | Immediate in cash terms, as there is no upfront payment. The exposure is the 12-month commitment. |
| **Break-even** | The export shows a `15%` effective discount on `vm-gdn-core-01` (`$54.00` billed, `$45.90` effective). At that discount, savings hold while committed usage stays above about `85%` utilisation. The 70% coverage target leaves headroom. |
| **Required** | Explicit client CFO / FinOps approval, per the register's governance principle |

### Decision 2: Enforce non-prod scheduling

| | |
| :--- | :--- |
| **Ask** | Mandate off-hours shutdown for all non-prod compute, written in Terraform and checked in CI |
| **Evidence** | The `SITE-LDN-03` non-prod VM fell from `$22.80` to `$11.40` between November and December (`-$11.40/mo`, `$136.80/yr` if sustained). The cause is not confirmed in the data. |
| **Why a mandate** | Savings hold only if the schedule is codified. Without it they drift back as sites are added. |
| **Status** | Playbook Phase 2 item. A scheduling policy is **not yet** part of the repo's Checkov or OPA rules. |

## Learn More

[Business Value & Tangible Benefits](../../docs/business-value-and-tangible-benefits.md) · [Opportunity Register](../../docs/opportunity-register.md) · [Cost Avoidance Summary](../../docs/cost-avoidance-summary.md) · [Showback Summary](./showback-summary.md) · [Module README](./README.md)
