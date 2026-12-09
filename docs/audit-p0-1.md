# Baseline Revision Audit — P0.1 (`b0f9befd02e8ae9c60d4709c9ffac217ed21be8f`)

## 1. Revision Identification & Audit Scope

* **Repository:** `infracost-finops-lab`
* **Audited Baseline Commit (SHA):** `b0f9befd02e8ae9c60d4709c9ffac217ed21be8f`
* **Commit Metadata:** `feat(finops): add automated remediation PR generator (Step 3) (#10)` (`2026-12-07T23:32:28+01:00`)
* **Audit Working Branch:** `docs/p0-1-capability-audit`
* **Audit Date:** 2026-12-09
* **Tracked Files in Revision (`git ls-files`):** 55
* **Root Python Dependency Files:** None (`requirements.txt`, `requirements-dev.txt`, `pyproject.toml`, `setup.py`, and `Pipfile` are absent; all Python modules rely exclusively on the standard library).

## 2. Execution Environment & Tool Versions

| Component | Version / Path | Notes |
| :--- | :--- | :--- |
| **OS / WSL** | WSL `2.6.3.0`, kernel `6.6.87.2-microsoft-standard-WSL2` (`x86_64`) | Windows `10.0.26300.9974` |
| **Python** | `Python 3.14.4` (`/home/rafal/projects/infracost-lab/.venv/bin/python3`) | Active `.venv` |
| **Python Test Runner** | `python3 -m unittest` (stdlib) | `pytest` is not installed in `.venv` and is not required by CI |
| **Terraform** | `v1.17.2` (`linux_amd64`) | Used for `init -backend=false` and `validate` |
| **Infracost** | `2.22.1` | Pinned in CI via `infracost/actions/setup@v3` |
| **OPA** | `1.22.4` (Rego `v1`, Go `go1.27.4`) | Pinned to `v1.1.0` in CI (`finops-gate.yml`) |
| **Checkov** | `3.4.5` | Executed in CI via `bridgecrewio/checkov-action@v12` |

## 3. Executed Verification Commands & Results

### 3.1. Python Unit Tests (`unittest`)

    python3 -m unittest discover -s examples/azure-multisite-finops -v
    # Result: Ran 35 tests in 0.018s — OK

    python3 -m unittest discover -s examples/ai-k8s-unit-economics -v
    # Result: Ran 35 tests in 0.013s — OK

    python3 -m unittest discover -s scripts -p "test_*.py" -v
    # Result: Ran 43 tests in 0.034s — OK

* **Python Test Summary:** **113/113 tests passed** (0 errors, 0 skipped).
* **Technical Note:** Running `python3 -m unittest discover -s examples -p "test_*.py"` from the parent `examples/` directory returns `0 tests` because the example subdirectories do not contain `__init__.py` files. Discovering tests per subdirectory (matching the GitHub Actions workflows) executes all 70 example tests.

### 3.2. Policy-as-Code Tests (`OPA / Rego`)

    opa test policies/ -v
    # Result: PASS: 46/46

* `policies/finops_guardrails_test.rego`: 23 tests (`data.infracost_test.*`) — PASS.
* `policies/ai_k8s_guardrails_test.rego`: 23 tests (`data.infracost.ai_k8s_test.*`) — PASS.

### 3.3. Terraform Configuration Validation (`terraform validate`)

    for tfdir in aws azure gcp examples/azure-multisite-finops; do
      terraform -chdir="$tfdir" init -backend=false -input=false >/dev/null && terraform -chdir="$tfdir" validate
    done

* `aws/`: `Success! The configuration is valid.`
* `azure/`: `Success! The configuration is valid.`
* `gcp/`: `Success! The configuration is valid.`
* `examples/azure-multisite-finops/`: `Success! The configuration is valid.`

### 3.4. Static Security & Tagging Analysis (`Checkov`)

    checkov --config-file .checkov.yaml --external-checks-dir custom_checks --quiet --compact

* **Terraform scan results:** `Passed checks: 87, Failed checks: 0, Skipped checks: 3`
* **GitHub Actions scan results:** `Passed checks: 178, Failed checks: 0, Skipped checks: 2`

### 3.5. GitHub Actions Workflow Inspection (`.github/workflows/`)

* `finops-gate.yml`: Executes Checkov (with `custom_checks`), `opa test policies/ -v`, and `infracost breakdown --config-file infracost.yml`, evaluating output against `finops_guardrails.rego` and `ai_k8s_guardrails.rego`. Does not yet perform a `baseline` vs. `proposed` comparison (`infracost diff`).
* `focus-showback.yml`: Scheduled (`0 6 1 * *`), push/PR-triggered, and manually dispatchable. Runs 35 unit tests and generates the report from the committed static dataset (`examples/azure-multisite-finops/sample-focus-export-6m.csv`).
* `unit-economics.yml`: Scheduled (`0 6 2 * *`), push/PR-triggered, and manually dispatchable. Runs 35 unit tests and generates the report from committed sample datasets (`sample-ai-k8s-focus-3m.csv` and `business-telemetry-3m.csv`).
* `remediation-pr.yml`: Runs 27 unit tests on changes under `scripts/**` and exposes a manual `workflow_dispatch` dry-run for a given `OPT-<number>`, publishing the unified diff as a job summary and artifact. Does not create commits or open Pull Requests.
* `cost-avoidance.yml`: Non-blocking workflow (`workflow_call` / `workflow_dispatch`) running 16 ledger unit tests and publishing updated `docs/cost-avoidance-ledger.json` and `docs/cost-avoidance-summary.md` files as artifacts without auto-committing.

## 4. Detailed Evidence Matrix (`b0f9befd`)

| Area | Status | Input Data | Verified Evidence & Scope | Known Limitations |
| :--- | :--- | :--- | :--- | :--- |
| **Multicloud IaC** | `Implemented` | Declarative HCL configurations | 4 root modules passed `terraform validate` (`aws/`, `azure/`, `gcp/`, `examples/azure-multisite-finops/`) | Demonstration workloads without production remote state backends |
| **IaC Cost Estimation** | `Implemented` | Terraform + usage models (`infracost.yml`, `aws/infracost-usage.yml`) | `finops-gate.yml` executes `infracost breakdown` and passes JSON to OPA | Estimates rely on modeled usage and public pricing, not actual cloud invoices |
| **PR Cost Diff Gate** | `Planned` | None | Workflow inspection confirms `infracost breakdown` only | Lacks `baseline` vs. `proposed` PR cost delta, currency checks, and incomplete-estimate handling |
| **Policy as Code (FinOps & AI/K8s)** | `Implemented` | Infracost JSON output | `opa test policies/ -v` → **46/46 PASS** (`finops_guardrails.rego`, `ai_k8s_guardrails.rego`) | Input contract needs alignment for upcoming PR diff evaluation (`P0.4`) |
| **Security & Resilience Controls** | `Implemented` | `.tf` files and `.github/workflows/*.yml` | `checkov` with `custom_checks/` (`dora_nis2_resilience.py`, `finops_tags*.yaml`) → **87 TF + 178 GHA PASS**, 0 failed | Selected technical controls; does not constitute a declaration of full DORA/NIS2 compliance |
| **FOCUS Showback Engine** | `Partial` | Sample CSV (`sample-focus-export-6m.csv`) | `showback_report.py` + `test_showback_report.py` → **35/35 PASS**; shared pool split and MoM anomaly detection | No automated ingestion from live AWS/Azure/GCP billing exports; no formal FOCUS schema validation |
| **Unit Economics (AI & K8s)** | `Partial` | Sample CSVs (`sample-ai-k8s-focus-3m.csv`, `business-telemetry-3m.csv`) | `unit_economics_report.py` + `test_unit_economics_report.py` → **35/35 PASS**; cost per 1k transactions and AI token cost | No live telemetry connectors (Prometheus, OpenTelemetry, or LLM proxy metering) |
| **Scheduled Reporting** | `Partial` | Committed sample files | `focus-showback.yml` and `unit-economics.yml` publish reports to `$GITHUB_STEP_SUMMARY` and artifacts | Scheduled runs operate on static repository datasets |
| **Cost Avoidance Ledger** | `Partial` | CLI arguments or Infracost JSON | `record_cost_avoidance.py` + `test_record_cost_avoidance.py` → **16/16 PASS**; `cost-avoidance.yml` workflow | Needs explicit separation between governance decision status and verified post-deployment `Realised Savings` |
| **Remediation Patch Generator** | `Partial` | `docs/opportunity-register.md` + local Terraform | `generate_remediation_pr.py` + `test_generate_remediation_pr.py` → **27/27 PASS**; deterministic Azure VM rightsizing | Scoped to a single Azure VM pattern; requires manual local `--apply` |
| **Automated PR Creation** | `Planned` | Not applicable | `remediation-pr.yml` runs in `--dry-run` mode and uploads a `.patch` artifact | Does not create branches, commits, or Pull Requests |
| **Runtime Inventory & Custodian** | `Planned` | Not applicable | No live resource inventory readers or Cloud Custodian policies present | Scheduled after foundational data contracts (`P0.3`) and PR diff gates (`P0.4`) |
| **Forecasting** | `Planned` | Not applicable | No spend forecasting modules present | Scheduled after establishing the shared normalized cost layer |
| **AI-Assisted Engineering** | `Implemented` | Local `.claude/` definitions | `.claude/BINDINGS.md`, 4 domain skills under `.claude/skills/`, and `CLAUDE.md` | Local authoring aid only; CI/CD enforcement remains 100% deterministic and LLM-free |
