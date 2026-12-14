# Documentation Index

## Business Value & Executive Governance

Start here if you are a C-Level sponsor, VP Engineering, Finance/FP&A lead, or Product Manager.

| Document | What it answers |
| :--- | :--- |
| [Business Value & Tangible Benefits](business-value-and-tangible-benefits.md) | What does the business get from FinOps? Hard ROI and KPIs, Good vs. Bad Spend, unit economics, the operating cadence, and why continuous FinOps beats a one-time audit. |
| [Executive Brief (FOCUS 1.0 readout)](../examples/azure-multisite-finops/executive-brief.md) | One-page CFO summary: budget vs. actuals, site-by-site comparison, savings status and the decisions required. |
| [Opportunity Register](opportunity-register.md) | Which savings are Identified vs. Realised, and what is their status? |
| [Cost Avoidance Summary](cost-avoidance-summary.md) | Live proof of Cost Avoidance measurement: spend prevented by blocked or revised PRs, recorded by `scripts/record_cost_avoidance.py`. |
| [Cost Avoidance Ledger](cost-avoidance-ledger.json) | Machine-readable ledger of verified avoidance entries with PR, project, resource and SHA provenance. |

## Operating & Technical Documentation

| Document | What it covers |
| :--- | :--- |
| [Architecture Overview](architecture.md) | Shift-left FinOps and DevSecOps architecture, repository layout, policy and CI design. |
| [Design Decisions & Trade-offs (ADR-lite)](design-decisions.md) | Why `finops_core` has zero dependencies, why the MCP server is read-only, why PR deltas use two threshold levels, and other accepted trade-offs. |
| [Baseline Revision Audit (P0.1)](audit-p0-1.md) | Historical snapshot of commit `b0f9befd`: environment, tool versions, executed commands and raw verification output. |
| [Client Onboarding Playbook](client-onboarding-playbook.md) | 30-day plan to bring a new client under continuous FinOps governance. |
| [FOCUS Showback Example](../examples/azure-multisite-finops/README.md) | Run-time FOCUS 1.0 showback, shared-pool allocation and anomaly detection. |
| [AI & K8s Unit Economics Example](../examples/ai-k8s-unit-economics/) | Shared Kubernetes control-plane allocation, cost per 1k transactions and AI token cost per domain, with FOCUS reconciliation. |
