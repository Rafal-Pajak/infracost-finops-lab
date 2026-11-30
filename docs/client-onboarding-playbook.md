# FinOps-as-a-Service: 30-Day Client Onboarding Playbook

A practical 30-day plan to bring new client accounts under continuous FinOps governance without slowing down delivery or risking production SLAs.

> **Operating Boundaries:** All infrastructure changes are proposed via peer-reviewed Pull Requests (`Infracost` + `Checkov`/`OPA` validated) and tested in `non-prod` first. Production changes and commercial commitments (Reserved Instances / Savings Plans) require explicit client approval.

---

## Phase 1: Visibility & Billing Foundation (Days 1–7)
**Objective:** Build a reliable multi-cloud cost baseline and map technical resources to business owners.

1. **Billing Data Ingestion (`FOCUS` Standard):**
   - Configure automated daily `FOCUS` (FinOps Open Cost and Usage Specification) exports in Parquet format to dedicated, lifecycle-managed storage (`examples/azure-multisite-finops`).
   - Verify multi-currency and multi-country billing hierarchy mapping (`Billing Account` -> `Billing Profile` -> `Invoice Section` in Azure MCA; AWS Organizations / Linked Accounts).
2. **Tagging & Allocation Baseline:**
   - Audit existing tag coverage against core allocation keys: `Environment`, `Owner`, `CostCenter`, and `Service` (plus `SiteID` / `ServiceTier` where applicable).
   - Separate **shared platform costs** (Transit Gateways, Firewalls, Shared AKS/EKS clusters) from direct application workloads to define showback/chargeback rules.
3. **Shift-Left Guardrails Audit:**
   - Review existing CI/CD pipelines for IaC cost checks (`Infracost`) and policy enforcement (`OPA/Rego`, `Checkov`).

**Deliverable:** Baseline Spend & Tagging Coverage Report + live `FOCUS` export pipeline.

---

## Phase 2: Zero-Risk Quick Wins & Hygiene (Days 8–15)
**Objective:** Remove obvious waste without touching active workloads, building early trust with client SRE and Platform teams.

1. **Orphaned & Idle Resource Cleanup:**
   - Identify unattached managed disks, idle load balancers, obsolete snapshots, and unassociated static public IPs.
   - Take point-in-time snapshots before proposing cleanup via IaC Pull Requests.
2. **Non-Production Scheduling:**
   - Set up automated off-hours shutdown schedules (nights and weekends) for `dev` and `qa` compute and database tiers where safe.
3. **Storage Tiering & Retention:**
   - Apply automated blob/object lifecycle policies (`Hot` -> `Cool` -> `Archive` -> `Expire`) on telemetry, backup, and billing export buckets.

**Deliverable:** First batch of `OPT-XXX` items logged in `docs/opportunity-register.md` and submitted as Draft PRs.

---

## Phase 3: Workload Rightsizing & Commitment Strategy (Days 16–30)
**Objective:** Reduce active production run-rate using telemetry-based sizing and right-sized commitments.

1. **Telemetry-Driven Rightsizing:**
   - Analyze 30-day CPU, Memory, Disk IOPS, and Network throughput (`P95` / `P99` percentiles) to spot over-provisioned VMs, databases, and Kubernetes node pools.
   - Validate target SKUs (e.g., moving legacy `D-series` to `B2ls_v2`, Graviton, or AMD equivalents) in `non-prod` load tests before raising production PRs.
2. **Steady-State Commitment Modeling:**
   - Separate volatile burst traffic from predictable 24/7 baseline compute.
   - Model 1-Year No-Upfront `Savings Plans` or `Reserved Instances` targeting 65–75% baseline coverage, keeping headroom for future architectural changes.
3. **Governance Handover & Cadence:**
   - Enable automated PR cost-gates (`.github/pull_request_template.md`) for ongoing engineering changes.
   - Run bi-weekly FinOps reviews tracking *Identified -> Approved -> Realised* savings with client Finance and Engineering leads.

**Deliverable:** 30-Day Executive FinOps Review, Commitment Coverage Proposal (for client sign-off), and active `Shift-Left` PR workflow.