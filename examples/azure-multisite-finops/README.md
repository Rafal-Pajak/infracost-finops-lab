# Azure Multi-Site FinOps & FOCUS 1.0 Run-Time Showback

This module demonstrates the **closed-loop FinOps lifecycle** across four enterprise locations (`SITE-GDN-04` hub, `SITE-KRK-01`, `SITE-WAW-02`, and `SITE-LDN-03`), bridging **Shift-Left** infrastructure governance with **Run-Time** FOCUS 1.0 cost allocation.

## Architecture & Files

- **`main.tf`** — Provisioning of multi-site Azure resource groups, DORA/NIS2-compliant Key Vaults, mandatory FinOps tags (`CostCenter`, `SiteID`, `Environment`, `ServiceTier`), and native **FOCUS 1.0 Cost Management Export** (`azurerm_subscription_cost_management_export`).
- **`sample-focus-export-6m.csv`** — 6-month (Jul–Dec 2026) FOCUS 1.0 compliant dataset featuring canonical columns (`BillingPeriodStart`, `ProviderName`, `ServiceName`, `ResourceId`, `ChargeCategory`, `BilledCost`, `EffectiveCost`) and custom `x_*` allocation dimensions.
- **`showback_report.py`** — Zero-dependency Python engine that ingests FOCUS exports, separates cash `BilledCost` from amortized `EffectiveCost` (Savings Plan tracking), detects account-wide and granular site/resource spend anomalies, allocates shared platform networking pools (`$60/mo`), and renders both an ASCII terminal chart and a Mermaid Markdown report.
- **`showback-summary.md`** — Auto-generated Docs-as-Code report containing a Mermaid `xychart-beta` spend trend and the latest monthly showback breakdown.
- **`executive-brief.md`** — One-page C-level / CFO readout of the latest period: budget vs. actuals, site comparison, realised vs. identified savings (see [Opportunity Register](../../docs/opportunity-register.md)) and decisions required.

Run `python3 examples/azure-multisite-finops/showback_report.py` to regenerate the terminal chart and [`showback-summary.md`](./showback-summary.md).
