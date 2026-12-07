# Multi-Cloud Shift-Left FinOps & DevSecOps Lab

End-to-end FinOps & Cloud Governance demonstration repository covering **AWS, Azure, and GCP**, designed around a three-layer operating model: **AI-Assisted Authoring**, **Deterministic Shift-Left CI/CD Gates**, and **Run-Time FOCUS 1.0 Showback & Anomaly Detection**.

## Business Value & Executive Governance

What does the business get out of this, and why continuous FinOps instead of a one-time audit? See [docs/business-value-and-tangible-benefits.md](docs/business-value-and-tangible-benefits.md) (ROI & KPIs, Good vs. Bad Spend, operating cadence). All documentation is indexed in [docs/README.md](docs/README.md).

## Three-Layer Operating Model

1. **Layer 1: AI-Assisted Authoring (Local `.claude/` Skills & Bindings)** — Accelerates Rego policy drafting, Terraform cost modeling, and FinOps query authoring during local development.
2. **Layer 2: Deterministic Shift-Left Gate (Pre-Commit & `finops-gate.yml`)** — Enforces Checkov custom DORA/NIS2 & tagging rules, Infracost multi-cloud cost breakdown, and pinned OPA `v1.1.0` policy guardrails (verified by 23 unit tests) before deployment.
3. **Layer 3: Run-Time FOCUS 1.0 Showback (`focus-showback.yml`)** — Processes FOCUS 1.0 billing exports using zero-dependency Python (`showback_report.py`, verified by 35 unit tests), dynamically allocates shared network pools, detects Month-over-Month anomalies, and publishes reports to GitHub Actions Job Summary.

## Core Components

### 1. Shift-Left Cost & Policy Enforcement (Pre-Deployment)
- **Infracost (`infracost.yml` & `infracost-usage.yml`)** – Multi-cloud IaC cost estimation across AWS, Azure, and GCP combining baseline resource pricing with usage-based modeling.
- **Checkov (`custom_checks/` & `.checkov.yaml`)** – Security and DORA/NIS2 resilience checks alongside mandatory FinOps cost-allocation tags (`Environment`, `Owner`, `CostCenter`).
- **Open Policy Agent (`policies/finops_guardrails.rego`)** – Deterministic budget guardrails enforced at both single-resource (`$80/mo`) and project (`$200/mo`) thresholds, verified by 23 Rego unit tests (`policies/finops_guardrails_test.rego`).
- **Azure Consumption Budgets (`azure/budgets.tf`)** – Runtime subscription-level budget alerts (`€40/mo` actual/forecasted thresholds) complementing pre-deployment USD guardrails.

### 2. Run-Time FOCUS 1.0 Showback & Anomaly Detection (`examples/azure-multisite-finops/`)
- **Zero-Dependency Showback Engine (`showback_report.py`)** – Standard-library Python processor ingesting FOCUS 1.0 billing data (`EffectiveCost`, `ChargeCategory=Usage`), dynamically discovering sites via `x_SiteID`, and proportionally allocating shared network infrastructure pools (`SHARED`) only to participating sites.
- **Automated Month-over-Month (MoM) Anomaly Classification** – Flags monthly spend spikes `> +20%` as `SPIKE / ANOMALY` and reductions `< -20%` as `OPTIMIZATION / SAVINGS`.
- **Cost reconciliation** – The shared pool is the sum of non-site rows (`SHARED` or empty `x_SiteID`) in the export, not a hard-coded value. The allocated table total is checked against the trend total and printed as a reconciliation line.
- **Automated Reporting (`focus-showback.yml`)** – Scheduled monthly and push-triggered GitHub Actions workflow running 35 `unittest` checks and publishing Mermaid trend charts and allocation tables directly to `$GITHUB_STEP_SUMMARY`.

### 2b. AI & Shared Kubernetes Unit Economics (`examples/ai-k8s-unit-economics/`)
- **Unit economics report (`unit_economics_report.py`)** – Standard-library Python that reads a FOCUS 1.0 export and telemetry, allocates the shared Kubernetes control-plane pool by dedicated node cost, and reports cost per 1k transactions and AI token cost per domain. See [examples/ai-k8s-unit-economics/](examples/ai-k8s-unit-economics/) for the sample data, summary and tests.

### 2c. Automated Remediation PRs (`scripts/generate_remediation_pr.py`)
- **Pull Request-as-a-Service** – Standard-library Python that parses [`docs/opportunity-register.md`](docs/opportunity-register.md) and generates a deterministic, idempotent Terraform rightsizing change (`--dry-run`, `--apply`, `--output-patch`). It preserves the mandatory FinOps tags and DORA/NIS2 attributes, and refuses to write otherwise. The manual `remediation-pr.yml` workflow publishes the dry-run diff to the job summary. Nothing is committed automatically.

### 3. AI-Assisted Authoring Layer (`.claude/`)
- Local agent bindings and domain skills (`.claude/BINDINGS.md`, `.claude/skills/`) accelerate Rego policy drafting and FinOps workflows during development, while CI/CD enforcement remains **100% deterministic and independent of LLMs**.

## Quality Gates & Test Matrix

| Layer | Tool / Suite | Command | Coverage |
| :--- | :--- | :--- | :--- |
| **IaC Security & Tagging** | Checkov + Custom Checks | `checkov -d . --external-checks-dir custom_checks --config-file .checkov.yaml` | DORA/NIS2 resilience & FinOps tags |
| **Policy Guardrails** | OPA `v1.1.0` (`opa test`) | `opa test policies/ -v` | **23/23 unit tests** (v2/breakdown schemas, boundaries, deduplication, warn bands) |
| **FOCUS Showback Engine** | Python `unittest` (stdlib) | `python3 -m unittest discover -s examples/azure-multisite-finops -v` | **35/35 unit tests** (dynamic site discovery, shared pool split, cost reconciliation, MoM and granular site/resource anomalies) |
| **Cost Avoidance Ledger** | Python `unittest` (stdlib) | `python3 -m unittest discover -s scripts -v` | Ledger upsert, Infracost JSON parsing, CLI, seed-summary consistency |
| **Remediation PR Generator** | Python `unittest` (stdlib) | `python3 -m unittest discover -s scripts -v` | Register parsing, dry-run diff, idempotent apply, tag and DORA/NIS2 preservation, edge cases |
| **AI & K8s Unit Economics** | Python `unittest` (stdlib) | `python3 -m unittest discover -s examples/ai-k8s-unit-economics -v` | Shared pool allocation, FOCUS reconciliation, unit costs, AI token cost |

## Repository Structure

    .claude/                         # AI-assisted authoring skills & bindings
    .github/workflows/
      finops-gate.yml                # Shift-Left CI gate (Checkov + Infracost + pinned OPA)
      focus-showback.yml             # Scheduled & push FOCUS 1.0 showback + Job Summary
      remediation-pr.yml             # Remediation generator tests + manual dry-run diff
    aws/                             # AWS Terraform workloads
    azure/                           # Azure Terraform workloads & Consumption Budgets
    gcp/                             # GCP Terraform workloads
    custom_checks/                   # Custom Python Checkov rules (DORA/NIS2 & FinOps tags)
    policies/                        # OPA Rego guardrails & unit test suite
    examples/azure-multisite-finops/ # FOCUS 1.0 showback engine, sample CSV, summary & tests
    examples/ai-k8s-unit-economics/  # AI & shared Kubernetes unit economics report, sample data & tests
    CONTRIBUTING.md                  # Local development & verification workflow
    README.md
