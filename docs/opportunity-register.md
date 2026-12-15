# FinOps Opportunity Register (Template & Lab Baseline)

This register tracks identified cloud cost optimisation opportunities, estimated savings, engineering effort, operational risk, and realised results.

> **Governance Principle:** Recommendations are delivered as peer-reviewed Infrastructure-as-Code Pull Requests with `Infracost` diff evidence. All production changes and commitment purchases (Reserved Instances / Savings Plans) require explicit client sign-off.

## Summary Metrics (Current Cycle)
- **Total Identified Monthly Savings:** `$1,420.00 / mo` (`$17,040.00 / yr` annualized)
- **Approved & In-Progress:** `$540.00 / mo`
- **Realised to Date:** `$430.00 / mo`

> **Ledger Reconciliation Note:** The figures above represent the illustrative advisory baseline for this template register. Verified, merged Pull Requests with `Infracost` diff provenance are recorded separately in [`cost-avoidance-ledger.json`](cost-avoidance-ledger.json) and [`cost-avoidance-summary.md`](cost-avoidance-summary.md) via `scripts/evaluate_pr_diff.py` and `scripts/record_cost_avoidance.py`.

---

## Active & Historical Opportunities

| ID | Cloud / Scope | Opportunity Description | Est. Monthly Savings | Est. Annual Savings | Implementation Effort | Risk Level | Status | PR / Evidence |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **OPT-001** | Azure (`dev-app`) | Rightsize over-provisioned non-prod VMs from `Standard_D4s_v5` to `Standard_B2ls_v2` based on 30-day P95 CPU < 12% | `$190.00` | `$2,280.00` | Low (1 PR, ~30 min) | Low | **Realised** | `Infracost` diff + Non-prod soak test |
| **OPT-002** | Azure (`shared-net`) | Remove 14 unattached Managed Disks (Premium SSD) and orphaned Public IPs post-migration | `$240.00` | `$2,880.00` | Low (1 PR, ~45 min) | Low | **Realised** | Snapshot backup taken before `destroy` |
| **OPT-003** | Azure (`finops-data`) | Enforce blob lifecycle policy (Cool tier + Delete after 90d) on FOCUS cost export storage | `$180.00` | `$2,160.00` | Low (1 PR, ~30 min) | Low | **Approved** | Awaiting client Change Window |
| **OPT-004** | AWS (`eks-prod`) | Rightsize Kubernetes worker node requests/limits and enable Karpenter consolidation for off-peak scaling | `$360.00` | `$4,320.00` | Medium (2 PRs, ~4 hrs) | Medium | **In Review** | Kubecost + P99 latency baseline |
| **OPT-005** | Multi-Cloud (`prod`) | Purchase 1-Year No-Upfront Compute Savings Plan covering 70% steady-state baseline across Azure & AWS | `$450.00` | `$5,400.00` | Low (Commercial sign-off) | Low | **Identified** | Coverage model ready for client CFO/FinOps |
| **OPT-006** | Azure (`dev-storage`) | Rightsize managed disk SKU from `Premium_LRS` to `StandardSSD_LRS` for non-prod data disks based on 30-day P95 IOPS < 150 | `$85.00` | `$1,020.00` | Low (1 PR, ~20 min) | Low | **Approved** | Azure Monitor disk IOPS telemetry |

---

## Automated Remediation PRs (Pull Request-as-a-Service)

Rightsizing entries phrased as "Rightsize ... from `<old>` to `<new>`" (VM `size` or managed disk `storage_account_type`) can be turned into a deterministic Terraform change by `scripts/generate_remediation_pr.py`. It reads this table, rewrites only the target top-level attribute, and refuses to write if any tag (`Environment`, `Owner`, `CostCenter`) or DORA/NIS2 attribute would change. It is idempotent and never commits: a human still opens, reviews and merges the PR.

    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --dry-run
    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --output-patch opt-001.patch
    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --apply

Entries without a deterministic rule (for example OPT-005, a commercial commitment) exit with `not automatable`. OPT-001 is already **Realised** in `azure/main.tf`, so it reports "Nothing to change". Once a generated remediation PR is evaluated by `Infracost` (`scripts/evaluate_pr_diff.py`) and merged, its verified cost delta is appended to [`cost-avoidance-ledger.json`](cost-avoidance-ledger.json) using `scripts/record_cost_avoidance.py`. The manual [Remediation PR Generator workflow](../.github/workflows/remediation-pr.yml) publishes the dry-run diff to the job summary. See [CONTRIBUTING.md](../CONTRIBUTING.md#3-running-test-suites-locally) for the tests.

---

## Status Lifecycle Definitions
1. **Identified:** Opportunity quantified via billing exports (`FOCUS`) or telemetry (`Azure Monitor` / `Cost Explorer`); pending technical review.
2. **In Review:** Draft Pull Request created with `Infracost` cost delta, `Checkov`/`OPA` validation, and non-prod test plan.
3. **Approved:** Client stakeholder signed off on technical risk and change window (or commercial commitment).
4. **Realised:** Change promoted to production; post-deployment billing variance verified against baseline.
5. **Declined / Deferred:** Rejected due to performance/SLA constraints or upcoming architectural migration (rationale recorded).
## Phase P4 — Runtime Kubernetes Guardrails & Telemetry-Safe FinOps (Parked)

### OPT-007: Kubernetes Front-Door Resource & Autoscaling Guardrails
* **Status:** `Planned`
* **Target Layer:** Shift-Left Policy-as-Code (`policies/ai_k8s_guardrails.rego`, `custom_checks/`)
* **Problem:** Workloads deployed without `ResourceQuota`, `LimitRange`, or explicit container `requests` cause unbounded cluster reservations, while overlapping HPA and VPA rules on the same CPU/memory metric create scaling oscillation.
* **Proposed Control:**
  * Require `ResourceQuota` and `LimitRange` definitions for new Kubernetes namespaces/projects.
  * Deny deployments missing explicit `cpu` and `memory` requests.
  * Flag/deny conflicting `HorizontalPodAutoscaler` and `VerticalPodAutoscaler` definitions targeting the same resource metric on a single workload.
* **Governance Boundary:** Deterministic CI gate (`ALLOW` / `WARN` / `DENY`); no runtime cluster mutation.

### OPT-008: Telemetry-Safe Rightsizing (`P95/P99` + `THROTTLED` Guard) & Reserved-vs-Used Attribution
* **Status:** `Planned`
* **Target Layer:** Unit Economics & Remediation (`examples/ai-k8s-unit-economics/unit_economics_report.py`, `scripts/generate_remediation_pr.py`)
* **Problem:** Rightsizing based on average utilization breaks workloads during traffic peaks or masks CPU throttling (where low apparent usage is caused by tight CPU caps), while utilization percentages alone fail to drive budget accountability.
* **Proposed Control:**
  * Introduce optional telemetry fields (`p95_usage`, `p99_usage`, `cpu_throttled_pct`) into the unit economics contract.
  * Size recommendations to `P99 + safety buffer` (20% CPU, 25% memory) and emit `HEAL / SCALE_UP` or `NO_RECOMMENDATION` instead of downsizing when `cpu_throttled_pct` exceeds threshold.
  * Quantify the `Reserved (Requested) vs. Used` gap in monetary terms per `Owner` / `CostCenter`.
* **Governance Boundary:** Human approval required before any patch is applied; deterministic arithmetic only.

### OPT-009: Zero-Telemetry Sprawl (`ZOMBIE`) Detection in FOCUS Showback
* **Status:** `Planned`
* **Target Layer:** FOCUS Showback Engine (`examples/azure-multisite-finops/showback_report.py`)
* **Problem:** Abandoned projects, unattached volumes, and idle environments continue incurring fixed charges (`EffectiveCost > 0`) despite zero business activity.
* **Proposed Control:**
  * Cross-reference FOCUS billing rows (`EffectiveCost > 0`) against business/workload telemetry over consecutive billing periods.
  * Classify resources with sustained zero activity as `ZOMBIE / SPRAWL` and route an audit summary to the tagged `Owner` for confirmation.
* **Governance Boundary:** Read-only reporting and owner review workflow; never auto-deletes infrastructure.
