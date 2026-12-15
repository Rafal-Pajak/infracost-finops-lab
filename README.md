# Multi-Cloud FinOps Engineering & Governance Platform (`infracost-finops-lab`)

Reference repository demonstrating **FinOps Engineering and Cloud Governance** across **AWS, Azure, and GCP** — connecting architectural decisions, Infrastructure-as-Code (IaC) changes, deterministic policy gates, normalized cost analytics, and auditable governance workflows.

The repository combines implemented deterministic controls, working demonstrations on sample datasets, and a structured engineering roadmap. Presence of a module in this repository does not imply live production billing ingestion or full regulatory certification.

## End-to-End Flow

```mermaid
flowchart LR
    PR["Terraform PR<br/>aws/ · azure/ · gcp/"] --> GATE

    subgraph GATE["Shift-Left Gate — finops-gate.yml"]
        direction TB
        IC["Infracost breakdown<br/>baseline vs. proposed"]
        CK["Checkov<br/>DORA/NIS2 + FinOps tags"]
        OPA["OPA Rego<br/>finops · ai_k8s · pr_diff"]
        IC --> OPA
    end

    GATE --> COMMENT["Sticky PR comment<br/>ALLOW / WARN / DENY"]
    GATE -->|deny| BLOCK["Merge blocked"]
    COMMENT --> LEDGER["Cost Avoidance Ledger<br/>docs/cost-avoidance-ledger.json"]
    LEDGER --> SHOWBACK["FOCUS 1.0 Showback<br/>shared pools · MoM anomalies"]
    SHOWBACK --> UNIT["AI & K8s Unit Economics"]
    SHOWBACK --> MCP["Read-only MCP server<br/>tools/finops_mcp_server.py"]
    LEDGER --> MCP
```

Every arrow is backed by a deterministic, unit-tested component: `policies/` (78 Rego tests), `scripts/` (182 `unittest` tests) and `finops_core/` (10 `unittest` tests). The MCP server is a local authoring aid and is never imported by CI.

## Design Decisions & Trade-offs (ADR-lite)

| Decision | Why | Trade-off accepted |
| :--- | :--- | :--- |
| **`finops_core` uses the standard library only** | Exact integer-cent arithmetic and schema validation must be reproducible in any CI image, with no dependency drift or supply-chain surface | No `pydantic`/`pandas` ergonomics; adapters are written by hand |
| **MCP server is read-only** | An authoring assistant must never mutate policies, ledgers or Terraform state | No write tools; humans still apply every change |
| **Two-level PR delta thresholds ($30/$15 per resource, $50/$20 per project)** | A single expensive resource and a broad slow drift are different risks and need different escalation | Two threshold pairs to tune; `finops-approved-delta` label required for justified growth |
| **CI gates are deterministic and LLM-free** | DORA/NIS2 evidence must be reproducible and auditable | AI assistance stays in local `.claude/` authoring only |
| **Cost Avoidance and Realised Savings are tracked separately** | Prevented spend is not billed-spend reduction and must not be summed | Two ledgers and two reporting paths |

Full context and consequences per decision: [docs/design-decisions.md](docs/design-decisions.md).

## Baseline & Evidence-Based Interpretation

* **Audited Baseline Commit:** `b0f9befd02e8ae9c60d4709c9ffac217ed21be8f`
* **Detailed Audit Report:** [docs/audit-p0-1.md](docs/audit-p0-1.md) (environment, tool versions, executed commands, and raw verification outputs)

### Capability Matrix (`b0f9befd02e8ae9c60d4709c9ffac217ed21be8f`)

| Area | Status | Input Data | Evidence & Scope |
| :--- | :--- | :--- | :--- |
| **Multicloud IaC** | `Implemented` | Declarative HCL (`aws/`, `azure/`, `gcp/`) | Verified via `terraform validate` across 4 root modules (`aws`, `azure`, `gcp`, `examples/azure-multisite-finops`) |
| **IaC Cost Estimation** | `Implemented` | Terraform + usage models (`infracost.yml`) | `finops-gate.yml` runs `infracost breakdown` and feeds JSON output to OPA |
| **PR Cost Diff Gate** | `Implemented` | `baseline` vs. `proposed` Infracost JSON | `finops-gate.yml` runs `scripts/evaluate_pr_diff.py` and evaluates `policies/pr_diff_guardrails.rego`; `scripts/render_pr_comment.py` posts the sticky `ALLOW`/`WARN`/`DENY` comment |
| **Policy as Code (FinOps & AI/K8s)** | `Implemented` | Infracost JSON output | `opa test policies/ -v` → **78/78 PASS** (`finops_guardrails.rego` + `ai_k8s_guardrails.rego`) |
| **Security & Resilience Controls** | `Implemented` | Terraform & GitHub Actions YAML | `checkov` with `custom_checks/` (DORA/NIS2 & tagging) → **97 TF + 250 GHA checks PASS**, 0 failed |
| **Supply Chain & SAST** | `Implemented` | `.github/dependabot.yml`, `.github/workflows/codeql.yml` | Dependabot tracks SHA-pinned actions and `tools/requirements-mcp.txt`; CodeQL runs `security-extended` on `finops_core/`, `scripts/`, `tools/` |
| **FOCUS Showback Engine** | `Partial` | Sample CSV (`sample-focus-export-6m.csv`) | `showback_report.py` → **39/39 `unittest` PASS**; shared pool allocation & MoM anomaly detection on sample data |
| **AI & K8s Unit Economics** | `Partial` | Sample CSVs (`sample-ai-k8s-focus-3m.csv`, telemetry) | `unit_economics_report.py` → **39/39 `unittest` PASS**; cost per 1k transactions & AI token cost on sample data |
| **Scheduled Reporting** | `Partial` | Committed sample datasets | `focus-showback.yml` & `unit-economics.yml` publish reports to `$GITHUB_STEP_SUMMARY` and artifacts |
| **Cost Avoidance Ledger** | `Partial` | CLI inputs or Infracost JSON | `record_cost_avoidance.py` → **43/43 `unittest` PASS**; tracks avoided spend separately from realised savings |
| **Remediation Patch Generator** | `Partial` | `docs/opportunity-register.md` + local TF | `generate_remediation_pr.py` → **36/36 `unittest` PASS**; deterministic Azure VM & managed disk SKU rightsizing (`--dry-run` / `--apply`) |
| **Automated PR Creation** | `Planned` | Not yet implemented | `remediation-pr.yml` publishes a manual `--dry-run` patch artifact; it does not commit or open PRs |
| **Runtime Inventory & Forecasting** | `Planned` | Not yet implemented | Planned on top of the completed data contracts (`P0.3`) and PR diff gates (`P0.4`) |
| **AI-Assisted Authoring** | `Implemented` | Local `.claude/` skills & bindings | Accelerates local authoring only; CI/CD enforcement remains 100% deterministic and LLM-free |
| **MCP Governance Server** | `Implemented` | Local `stdio` MCP server (`tools/`) | Read-only tools/resources over tagging policy and the cost-avoidance ledger; path confinement, secret filtering and AST read-only guards (21 + 5 `unittest` PASS) |

### Interpretive Boundaries

1. Reports executed against committed sample CSV files demonstrate calculation logic and reconciliation, not live cloud billing ingestion.
2. Shared pool allocation proportional to another cost metric is an approximation model and should not be presented as direct telemetry metering without instrumentation.
3. Pre-deployment IaC cost estimates (`Infracost`) are distinct from actual billed cloud spend.
4. `Cost Avoidance` (prevented spend from blocked or revised designs) and `Realised Savings` (post-deployment billing reductions) are tracked separately and must not be summed unconditionally.
5. Technical Checkov controls mapped to DORA/NIS2 support operational resilience governance but do not constitute a declaration of full regulatory compliance.

## Business Value & Executive Governance

What does the business get out of this, and why continuous FinOps instead of a one-time audit? See [docs/business-value-and-tangible-benefits.md](docs/business-value-and-tangible-benefits.md) (ROI & KPIs, Good vs. Bad Spend, operating cadence). All documentation is indexed in [docs/README.md](docs/README.md).

## Three-Layer Operating Model

1. **Layer 1: AI-Assisted Authoring (Local `.claude/` Skills & Bindings)** — Accelerates Rego policy drafting, Terraform cost modeling, and FinOps query authoring during local development while keeping CI/CD deterministic.
2. **Layer 2: Deterministic Shift-Left Gate (Pre-Commit & `finops-gate.yml`)** — Enforces Checkov custom DORA/NIS2 & tagging rules, Infracost multi-cloud cost breakdown, and pinned OPA `v1.1.0` policy guardrails (**78 unit tests**) before deployment.
3. **Layer 3: Run-Time FOCUS Showback & Unit Economics (`focus-showback.yml`, `unit-economics.yml`)** — Processes sample FOCUS billing exports and business telemetry using zero-dependency Python (`unittest` verified), dynamically allocates shared pools, detects Month-over-Month anomalies, and publishes reports to GitHub Actions Job Summary.

## Core Components

### 1. Shift-Left Cost & Policy Enforcement (Pre-Deployment)
* **Infracost (`infracost.yml` & `aws/infracost-usage.yml`)** – Multi-cloud IaC cost estimation across AWS, Azure, and GCP combining baseline resource pricing with usage-based modeling.
* **Checkov (`custom_checks/` & `.checkov.yaml`)** – Security and DORA/NIS2 resilience checks alongside mandatory FinOps cost-allocation tags (`Environment`, `Owner`, `CostCenter`).
* **Open Policy Agent (`policies/finops_guardrails.rego` & `policies/ai_k8s_guardrails.rego`)** – Deterministic budget and tagging guardrails enforced at resource and project levels, verified by **78 Rego unit tests**.
* **Azure Consumption Budgets (`azure/budgets.tf`)** – Subscription-level budget alerts (`€40/mo` actual/forecasted thresholds) complementing pre-deployment USD guardrails.

### 2. FOCUS Showback & Anomaly Detection (`examples/azure-multisite-finops/`)
* **Zero-Dependency Showback Engine (`showback_report.py`)** – Standard-library Python processor ingesting sample FOCUS billing data (`EffectiveCost`, `ChargeCategory=Usage`), discovering sites via `x_SiteID`, and proportionally allocating shared network infrastructure pools (`SHARED`) only to participating sites.
* **Automated Month-over-Month (MoM) Anomaly Classification** – Flags monthly spend spikes `> +20%` as `SPIKE / ANOMALY` and reductions `< -20%` as `OPTIMIZATION / SAVINGS`, alongside granular resource-level anomaly checks.
* **Cost Reconciliation** – Derives the shared pool dynamically from non-site rows and reconciles allocated table totals against trend totals.

### 3. AI & Shared Kubernetes Unit Economics (`examples/ai-k8s-unit-economics/`)
* **Unit Economics Report (`unit_economics_report.py`)** – Standard-library Python combining sample FOCUS billing data and business telemetry to allocate shared Kubernetes control-plane pools by dedicated node cost, calculate cost per 1k transactions and AI token cost per domain, and classify MoM spend efficiency (`GOOD SPEND`, `BAD SPEND`, `OPTIMIZED`).

### 4. Cost Avoidance & Deterministic Remediation (`scripts/`)
* **Cost Avoidance Ledger (`scripts/record_cost_avoidance.py`)** – Records monthly and annualised avoided spend from blocked or revised changes into `docs/cost-avoidance-ledger.json` and `docs/cost-avoidance-summary.md` via non-blocking `cost-avoidance.yml`.
* **Deterministic Remediation Generator (`scripts/generate_remediation_pr.py`)** – Parses [`docs/opportunity-register.md`](docs/opportunity-register.md) and generates idempotent Terraform rightsizing diffs (`--dry-run`, `--apply`, `--output-patch`) while preserving mandatory FinOps tags and DORA/NIS2 attributes. Exposed via manual `remediation-pr.yml` dry-run workflow.

## Quality Gates & Verification Matrix

| Layer | Tool / Suite | Command | Verified Result (`b0f9befd`) |
| :--- | :--- | :--- | :--- |
| **IaC Configuration** | Terraform `v1.17.2` | `terraform -chdir=<dir> validate` | **4/4 root modules VALID** (`aws`, `azure`, `gcp`, `examples/azure-multisite-finops`) |
| **IaC Security & Tagging** | Checkov `3.4.14` + Custom Checks | `checkov --config-file .checkov.yaml --external-checks-dir custom_checks --quiet --compact` | **97 TF + 250 GHA passed**, 0 failed |
| **Supply Chain & SAST** | Dependabot + CodeQL `v3` | `dependabot.yml` (weekly), `codeql.yml` (push/PR/weekly) | Actions pinned to full commit SHAs; CodeQL `security-extended` on `finops_core/`, `scripts/`, `tools/` |
| **Policy Guardrails** | OPA (`opa test`) | `opa test policies/ -v` | **78/78 unit tests PASS** |
| **Canonical Cost Contract (`finops_core`)** | Python `unittest` (stdlib) | `python3 -m unittest discover -s finops_core -v` | **10/10 unit tests PASS** (`CostRecord`, currency & schema validation) |
| **Unified Python Suite** | Python `unittest` (stdlib) | `REQUIRE_CHECKOV=1 python3 scripts/run_tests.py -v` | **270/270 unit tests PASS** (`finops_core`, multi-site Azure showback, AI K8s unit economics, CLI scripts, read-only MCP server, Markdown link lint, and Checkov custom policies; 0 skipped) |
| **FOCUS Showback Engine** | Python `unittest` (stdlib) | `python3 -m unittest discover -s examples/azure-multisite-finops -v` | **39/39 unit tests PASS** (incl. negative credits & normalization) |
| **AI & K8s Unit Economics** | Python `unittest` (stdlib) | `python3 -m unittest discover -s examples/ai-k8s-unit-economics -v` | **39/39 unit tests PASS** (incl. zero-denominator & credit edge cases) |
| **Scripts & Tooling (Avoidance, Remediation & MCP)** | Python `unittest` (stdlib) | `python3 -m unittest discover -s scripts -v` | **182/182 unit tests PASS** (incl. VM/disk SKU remediation, schema fallback, path confinement & AST/block safety, checkov PATH fallback, Markdown link lint) |
| **Docs & Link Lint** | Python `unittest` (stdlib) | `python3 scripts/check_markdown_links.py` | **0 broken links / anchors** across 21 Markdown files; runs in `finops-gate.yml` and pre-commit |

## Controlled Roadmap (Phase P0)

Platform evolution is governed through small, independently verified Pull Requests:

* **P0.1 (Done):** Baseline commit audit (`b0f9befd`), evidence-backed Capability Matrix, and documentation alignment (`docs/audit-p0-1.md`).
* **P0.2 (Done):** Unified stdlib test runner (`scripts/run_tests.py`) and 16 boundary/regression tests across all Python engines (129/129 total).
* **P0.3 (Done):** Canonical `CostRecord` contract (`finops_core/`) with exact integer-cent math, USD currency enforcement, and schema-validated FOCUS 1.0 / Infracost JSON adapters (139/139 tests at PR merge).
* **P0.4 (Done):** Deterministic PR Cost Diff Gate (`scripts/evaluate_pr_diff.py` + `policies/pr_diff_guardrails.rego`) comparing `baseline` vs. `proposed` Infracost breakdowns with currency/completeness checks (143/143 Python + 56/56 OPA tests at PR merge).
* **P1.0 (Done):** PR Diff Gate hardening — isolated test discovery (`scripts/run_tests.py`), incomplete estimate detection (`finops_core`), explicit `has_baseline` state, and `finops-approved-delta` label wiring (153/153 Python + 65/65 OPA tests).
* **P1.1 (Done):** Sticky PR Cost Diff Bot (`scripts/render_pr_comment.py` + least-privilege `publish-pr-comment` job) posting/updating `ALLOW`/`WARN`/`DENY` OPA verdicts directly on internal PRs while safely falling back to Job Summary on forks (171/171 Python + 65/65 OPA tests).
* **P1.2a (Done):** Single-resource delta guardrail in the PR Diff Gate — `deny` when one added/modified resource grows by more than $30/mo (unless `finops-approved-delta`; incomplete estimates stay blocking), `warn` for $15–$30/mo, independent of the $80/mo absolute cap (173/173 Python + 78/78 OPA tests).
* **P1.2b (Done):** PR comment threshold attribution (`Threshold Attribution & Estimate Status`: $15/$30 per resource, $25/$50 per project, annualized extrapolation labelled as not a budget) and explicit per-resource `estimate_status` (`complete` / `usage_unestimated` / `incomplete`) in `resource_changes`; unestimated resources are excluded from threshold attribution. Verdicts still come only from OPA (185/185 Python + 78/78 OPA tests).
* **P1.3 (Done):** Cost Avoidance Ledger contract (`scripts/record_cost_avoidance.py`) — entries are written only from two `pr-diff-eval.json` artifacts (blocked + revised) with mandatory `--blocked-sha`/`--revised-sha`/`--approved-by` provenance; avoidance is floored at the pre-change baseline, incomplete/unestimated/mismatched resources are reported as `[skipped]`, entries are keyed by `(pr, project, resource)`, and `illustrative` seed entries are excluded from totals (210/210 Python + 78/78 OPA tests at PR merge).
* **P0.5 (Done):** Auditable governance decision trail linking blocked (`DENY`) and revised (`ALLOW`) `finops-gate.yml` `pr-diff-eval` artifacts to verified `Cost Avoidance` entries in `cost-avoidance.yml` without auto-committing or double-counting.
* **P2.1 & P2.1b (Done):** Checkov custom rule coverage audit & expansion (`aws_db_instance`, `azurerm_storage_account`, `azurerm_key_vault`, `azurerm_virtual_network`, `azurerm_private_endpoint`, `azurerm_network_interface`, `azurerm_network_security_group` mandatory FinOps tags) with unit and HCL negative tests (expanded through PR #28–#29 to 219/219 Python + 78/78 OPA + 97 TF / 226 GHA Checkov checks).
* **P2.2 (Done):** Deterministic Azure Managed Disk SKU rightsizing (`storage_account_type` on `azurerm_managed_disk`) in `scripts/generate_remediation_pr.py` with SKU allowlist, nested `os_disk` isolation, and DORA/NIS2 + FinOps tag preservation (`OPT-006`, 224/224 Python + 78/78 OPA tests).
* **MCP Governance Server — B1 & B2 (Done):** Local `stdio` read-only MCP server (`tools/finops_mcp_server.py`, `tools/finops_readonly.py`) and shared `.vscode/mcp.json` configuration with symlink-safe path confinement, secret filtering, and AST read-only guards (270/270 Python + 78/78 OPA tests).
* **P3.1 (Done):** Supply-chain and SAST hardening — every workflow action pinned to a full commit SHA with a trailing version comment, `.github/dependabot.yml` (weekly `github-actions` + `pip` updates) and `.github/workflows/codeql.yml` (`security-extended` on `finops_core/`, `scripts/`, `tools/`; push/PR to `main` plus a weekly schedule). Checkov now reports **97 TF + 250 GHA** checks.

* **P4.1 (Planned — K8s Front-Door Guardrails):** Enforce `ResourceQuota`, `LimitRange`, explicit container `requests`, and HPA/VPA non-overlap checks in `policies/ai_k8s_guardrails.rego` and Checkov custom policies (`OPT-007`).
* **P4.2 (Planned — Telemetry-Safe Rightsizing & Idle Attribution):** Extend `unit_economics_report.py` and `generate_remediation_pr.py` with P95/P99 percentile sizing, `THROTTLED` / `NO_RECOMMENDATION` protection (`HEAL` vs. `CUT`), and monetary `Reserved vs. Used` waste attribution per `Owner` (`OPT-008`).
* **P4.3 (Planned — Zombie/Sprawl Detection):** Flag zero-telemetry, non-zero-cost resources (`ZOMBIE / SPRAWL`) in FOCUS showback exports for owner review without automatic deletion (`OPT-009`).

## Repository Structure

    .claude/                         # AI-assisted authoring skills & bindings
    .github/
      dependabot.yml                 # Weekly github-actions + pip update PRs
      workflows/
        codeql.yml                   # CodeQL Python SAST (push/PR to main + weekly)
        cost-avoidance.yml           # Non-blocking cost avoidance ledger recorder
        finops-gate.yml              # Shift-Left CI gate (Checkov + Infracost + pinned OPA + PR diff)
        focus-showback.yml           # Scheduled & push FOCUS showback + Job Summary
        remediation-pr.yml           # Remediation generator tests + manual dry-run patch
        unit-economics.yml           # Scheduled & push AI/K8s unit economics + Job Summary
    .vscode/
      mcp.json                       # Shared read-only MCP server configuration
      settings.json                  # Local interpreter settings (not tracked)
    aws/                             # AWS Terraform workloads
    azure/                           # Azure Terraform workloads & Consumption Budgets
    gcp/                             # GCP Terraform workloads
    custom_checks/                   # Custom Checkov rules (DORA/NIS2 & FinOps tags)
    docs/                            # Architecture, audit reports, ledgers & playbooks
    examples/
      ai-k8s-unit-economics/         # AI & shared Kubernetes unit economics engine & sample data
      azure-multisite-finops/        # FOCUS showback engine, sample export, summary & tests
    finops_core/                     # Canonical CostRecord contract & FOCUS/Infracost adapters
    policies/                        # OPA Rego guardrails & 78 unit tests
    scripts/                         # Unified test runner, PR diff gate, cost avoidance & remediation
    tools/                           # Read-only FinOps MCP server & local requirements
    infracost.yml                    # Multi-cloud Infracost project configuration
    CONTRIBUTING.md                  # Local development & verification workflow
    README.md
