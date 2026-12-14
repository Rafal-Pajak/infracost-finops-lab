# Architecture Overview

This document describes the architecture of the **Multi-Cloud Shift-Left FinOps & DevSecOps Lab**. The project is a demonstration repository. It defines Terraform for AWS, Azure, and GCP, and checks that infrastructure against cost and security policy **before** it is deployed.

## 1. Goals

| Goal | How it is met |
|---|---|
| Know what infrastructure will cost before it is deployed | Infracost prices each Terraform project. |
| Stop cost overruns in CI | OPA/Rego rules deny resources above $80/month and projects above $200/month. |
| Enforce security and tagging standards | Checkov built-in checks plus custom checks (tags, DORA/NIS2 resilience). |
| Catch problems early | Pre-commit hooks run locally, and a GitHub Actions workflow runs on push and pull request. |
| Make costs attributable | Mandatory tags or labels (`Environment`, `Owner`, `CostCenter`, plus `SiteID` and `ServiceTier` in the Azure example). |

## 2. Repository Layout

```
infracost-lab/
├── .github/
│   ├── pull_request_template.md  FinOps PR cost-gate & client sign-off template
│   ├── dependabot.yml            Weekly github-actions + pip update PRs
│   └── workflows/
│       ├── codeql.yml            CodeQL Python SAST (push/PR to main + weekly)
│       ├── cost-avoidance.yml    Non-blocking cost avoidance ledger recorder
│       ├── finops-gate.yml       CI gate (Checkov + Infracost + pinned OPA + PR diff)
│       ├── focus-showback.yml    Scheduled & push FOCUS showback + Job Summary
│       ├── remediation-pr.yml    Remediation generator tests + manual dry-run patch
│       └── unit-economics.yml    Scheduled & push AI/K8s unit economics + Job Summary
├── .vscode/
│   └── mcp.json              Shared read-only MCP server configuration
├── docs/
│   ├── architecture.md           Shift-left FinOps & DevSecOps architecture overview
│   ├── audit-p0-1.md             Baseline revision audit (historical snapshot)
│   ├── cost-avoidance-ledger.json  Verified cost avoidance entries
│   └── opportunity-register.md   Cloud optimisation tracking & realised savings log
├── aws/                      Root module: AWS production workload (eu-central-1)
│   ├── main.tf
│   └── infracost-usage.yml   Usage estimates (NAT gateway data processed)
├── azure/                    Root module: Azure production workload (West Europe)
│   ├── main.tf               Network, VM, Key Vault + private endpoint
│   └── budgets.tf            Action group and subscription budget (€40/month)
├── gcp/                      Root module: GCP production VM (europe-west3)
│   └── main.tf
├── examples/
│   ├── ai-k8s-unit-economics/    AI & shared Kubernetes unit economics engine
│   └── azure-multisite-finops/   Reference: FOCUS cost-export storage (UK South)
│       ├── main.tf
│       └── README.md
├── finops_core/              Canonical CostRecord contract & FOCUS/Infracost adapters
├── policies/
│   ├── finops_guardrails.rego    OPA cost guardrails (deny / allow)
│   ├── ai_k8s_guardrails.rego    AI/K8s approval thresholds
│   └── pr_diff_guardrails.rego   PR baseline vs. proposed delta guardrails
├── custom_checks/            Checkov extensions (Python + YAML)
├── scripts/                  Unified test runner, PR diff gate, cost avoidance & remediation
├── tools/                    Read-only FinOps MCP server & local requirements
├── infracost.yml             Maps the three cloud directories to Infracost projects
├── .checkov.yaml             Checkov configuration
├── .pre-commit-config.yaml   Local gates
└── CONTRIBUTING.md           Local setup, test suites & MCP instructions
```

Each cloud directory is a standalone Terraform root configuration. The repository does not use `module` blocks or a shared `modules/` directory.

## 3. Component Diagram

```mermaid
flowchart LR
    Dev[Developer] -->|git commit| PC[pre-commit hooks]
    Dev -->|git push / PR| GH[GitHub Actions<br/>finops-gate.yml]

    PC --> CK1[Checkov<br/>.checkov.yaml]
    PC --> IC1[Infracost scan]
    PC --> OPA1[OPA eval<br/>finops_guardrails.rego]

    GH --> CK2[Checkov action]
    GH --> IC2[Infracost breakdown<br/>infracost.yml]
    IC2 --> JSON[(infracost-out.json)]
    JSON --> OPA2[OPA eval<br/>deny + allow]

    CK1 & CK2 -.loads.-> CUS[custom_checks/]
    CUS --> C1[CKV_DORA_001<br/>RDS encryption and backups]
    CUS --> C2[CKV_DORA_002<br/>Key Vault resilience]
    CUS --> C3[Tag checks<br/>AWS / Azure / GCP]

    OPA2 -->|pass| OK[Merge / deploy allowed]
    OPA2 -->|deny| FAIL[Build fails]
    CK2 -->|fail| FAIL
```

### 3.1 End-to-End Flow: PR Gate to Showback and Authoring

The component diagram above stops at the merge decision. The full path continues into the run-time cost layer and the local authoring surface:

```mermaid
flowchart LR
    PR["Terraform PR<br/>aws/ · azure/ · gcp/"] --> IC["Infracost breakdown<br/>baseline vs. proposed"]
    PR --> CK["Checkov<br/>DORA/NIS2 + FinOps tags"]
    IC --> EVAL["scripts/evaluate_pr_diff.py<br/>currency · completeness · deltas"]
    EVAL --> OPA["OPA Rego<br/>pr_diff_guardrails.rego"]
    CK --> GATE{"Gate verdict"}
    OPA --> GATE
    GATE -->|ALLOW| COMMENT["Sticky PR comment<br/>scripts/render_pr_comment.py"]
    GATE -->|WARN| COMMENT
    GATE -->|DENY| BLOCK["Merge blocked<br/>finops-approved-delta required"]
    COMMENT --> LEDGER["Cost Avoidance Ledger<br/>docs/cost-avoidance-ledger.json"]
    LEDGER --> SHOWBACK["FOCUS 1.0 Showback<br/>focus-showback.yml"]
    SHOWBACK --> UNIT["AI & K8s Unit Economics<br/>unit-economics.yml"]
    LEDGER --> MCP["Read-only MCP server<br/>tools/finops_mcp_server.py"]
    SHOWBACK --> MCP
    MCP -.->|local authoring only| DEV[Developer]
```

| Stage | Workflow / entry point | Deterministic evidence |
|---|---|---|
| Cost estimate and delta | `finops-gate.yml` → `scripts/evaluate_pr_diff.py` | 20 `unittest` tests |
| Policy verdict | `policies/pr_diff_guardrails.rego` | 78 Rego tests in `policies/` |
| PR feedback | `scripts/render_pr_comment.py` | 26 `unittest` tests |
| Avoidance recording | `cost-avoidance.yml` → `scripts/record_cost_avoidance.py` | 43 `unittest` tests |
| Showback and unit economics | `focus-showback.yml`, `unit-economics.yml` | 39 + 39 `unittest` tests |
| Local authoring | `tools/finops_mcp_server.py` via `.vscode/mcp.json` | 21 + 5 `unittest` tests |

The rationale behind each stage is recorded in [Design Decisions & Trade-offs (ADR-lite)](design-decisions.md).

## 4. Enforcement Pipeline

The same three gates run in two places. The local hooks give fast feedback, and the CI workflow is the authoritative check.

| Gate | Pre-commit (`.pre-commit-config.yaml`) | CI (`finops-gate.yml`) |
|---|---|---|
| Security and tagging | `checkov` 3.4.14 in a pre-commit-managed environment (same version as the CI image), runs on `.tf` changes | `bridgecrewio/checkov-action@v12`, scans `.` |
| Cost estimate | `infracost scan .` | `infracost breakdown --config-file infracost.yml` |
| Policy | `opa eval` on `inspect --json` output, plus `opa test policies/ -v` | `opa eval` on the breakdown JSON, plus `opa test policies/ -v` |
| Docs & links | `scripts/check_markdown_links.py` on `.md` changes | `scripts/check_markdown_links.py` on every PR |
| PR cost diff | Not run locally | `scripts/evaluate_pr_diff.py` compares `baseline` vs. `proposed` breakdowns, then `opa eval` on `policies/pr_diff_guardrails.rego` |
| PR comment | Not run locally | `scripts/render_pr_comment.py` posts or updates the sticky `ALLOW`/`WARN`/`DENY` comment; forks fall back to the job summary |
| Cost avoidance | Not run locally | `cost-avoidance.yml` records verified entries from `pr-diff-eval` artifacts without auto-committing |
| Supply chain | Not run locally | `dependabot.yml` opens weekly update PRs; every `uses:` is pinned to a full commit SHA |
| Python SAST | Not run locally | `codeql.yml` runs `security-extended` on `finops_core/`, `scripts/`, `tools/` |
| Permissions | Local | `contents: read`, `pull-requests: write` |
| Trigger | Commit of `.tf` files | Push to `main`, PRs to `main`, manual dispatch |

**Policy decision logic** (`policies/finops_guardrails.rego`):

- `deny` collects violations:
  - Rule 1A and 1B: any resource with a monthly cost above $80. Rule 1A reads the local Infracost v2 format, and Rule 1B reads the v0.10.x format used in CI.
  - Rule 2: any project with a monthly cost above $200.
  - Rule 5 (warn only): any project with a monthly cost above $160 and up to $200.
- `allow` is true only when `deny` is empty.
- CI runs `opa eval --fail` on `allow`, so a non-empty `deny` set fails the build.

**PR delta logic** (`policies/pr_diff_guardrails.rego`):

- `deny` when the monthly project delta exceeds $50, or a single added/modified resource grows by more than $30/month, unless the `finops-approved-delta` label is present.
- `warn` for a project delta of $20–$50 and a single-resource delta of $15–$30.
- Incomplete or usage-unestimated resources stay blocking and are excluded from threshold attribution.

## 5. Infrastructure Components

### 5.1 AWS: `aws/` (production, `eu-central-1`)

```mermaid
flowchart TB
    subgraph AWS["AWS eu-central-1"]
        IAM[IAM role + instance profile<br/>app-server-ec2-role]
        EC2[EC2 t3.medium<br/>app-server-01<br/>IMDSv2 required, encrypted gp3]
        NAT[NAT Gateway<br/>main-nat-gw]
        RDS[(RDS PostgreSQL 15.4<br/>db.t4g.micro, Multi-AZ<br/>KMS encrypted, 7-day backups)]
        PG[DB parameter group<br/>force_ssl, statement logging]
    end
    IAM --> EC2
    EC2 -->|outbound| NAT
    EC2 -->|SQL| RDS
    PG --> RDS
```

Key properties:
- EC2 enforces IMDSv2 (`http_tokens = required`), uses an encrypted gp3 root volume, and has detailed monitoring enabled.
- RDS is Multi-AZ, storage-encrypted with a customer KMS key, has `deletion_protection`, IAM database authentication, Performance Insights, and CloudWatch log exports for `postgresql` and `upgrade`.
- The parameter group sets `rds.force_ssl = 1`.
- Cost driver: the NAT gateway is priced on 500 GB/month of processed data (`infracost-usage.yml`).

### 5.2 Azure: `azure/` (production, West Europe)

```mermaid
flowchart TB
    subgraph RG["rg-finops-prod-weu"]
        subgraph VNET["vnet-finops-prod-weu 10.10.0.0/16"]
            subgraph SNET["snet-app-01 10.10.1.0/24 + NSG (deny inbound from Internet)"]
                NIC[NIC nic-app-01]
                VM[Linux VM vm-app-prod-01<br/>Standard_B2ls_v2, Ubuntu 22.04<br/>SSH key only, no extensions]
                PE[Private endpoint<br/>pe-kv-finops-dora-01]
            end
        end
        KV[(Key Vault kv-finops-dora-prod-01<br/>Standard, RBAC, purge protection<br/>90-day soft delete, public access off)]
        KEY[TLS RSA 4096 key]
    end
    NIC --> VM
    KEY -->|public key| VM
    PE -->|vault| KV

    subgraph BUD["Cost controls (budgets.tf)"]
        AG[Action group<br/>ag-finops-budget-alerts]
        BG[Subscription budget<br/>€40/month, filter Environment = prod or lab<br/>alerts at 50% and 80% actual]
    end
    BG --> AG
```

Key properties:
- The NSG denies inbound traffic from the Internet, and the subnet has no public IP.
- The VM uses SSH key authentication only. The key is generated by Terraform (`tls_private_key`), which means the private key is stored in Terraform state.
- Key Vault is reachable only through its private endpoint. Access uses Azure RBAC. Purge protection is enabled, and the default network action is `Deny` with `AzureServices` bypass. These settings satisfy `CKV_DORA_002`.
- The budget is a subscription-level control. It is a runtime alert, not a deployment block.

### 5.3 GCP: `gcp/` (production, `europe-west3`)

- One `google_compute_instance` (`gce-app-prod-01`, `e2-standard-2`, Debian 12) in `europe-west3-a`.
- Shielded VM with secure boot, vTPM, and integrity monitoring.
- OS Login enabled, and project-wide SSH keys blocked.
- Attached to the `default` network. The configuration does not define its own VPC or firewall rules.
- Labels use the lowercase keys `environment`, `owner`, and `cost_center`.

### 5.4 Reference: `examples/azure-multisite-finops/` (UK South)

A standalone reference for FinOps reporting, not connected to the Infracost project map or the CI configuration.

```mermaid
flowchart LR
    SUB[Azure subscription<br/>Cost Management] -->|daily ActualCost<br/>MonthToDate| EXP[Scheduled export<br/>export-focus-daily-multisite]
    EXP --> CONT[Container focus-cost-exports<br/>private]
    CONT --- ST[(Storage stfinopsfocusuk01<br/>GZRS, Cool tier, TLS 1.2<br/>no public access, no shared keys)]
    ST --- PE2[Private endpoint<br/>blob]
    PE2 --- SNET2[snet-finops-pe-01<br/>10.20.1.0/24 + NSG]
    ST -. lifecycle: delete after 90 days .-> CONT
```

- Tags include `SiteID`, `ServiceTier`, and `CostCenter`, intended for per-site chargeback.
- Exports are intended for Power BI ingestion, according to its README.

### 5.5 Subscription budget and tagging

- The Azure budget relies on the `Environment` tag: resources without it fall outside the budget filter. The Checkov tag checks in `custom_checks/` enforce the same tags.
- Tag and label keys differ between clouds: AWS and Azure use `Environment`, `Owner`, and `CostCenter`, while GCP uses lowercase `environment`, `owner`, and `cost_center`. The custom check files reflect these differences.

## 6. Security and Resilience Controls

| Control | Where | Mechanism |
|---|---|---|
| DORA Art. 9/12, NIS2: RDS encryption and backup retention ≥ 7 days | `custom_checks/dora_nis2_resilience.py` (`CKV_DORA_001`) | Custom Checkov check |
| DORA Art. 9/11, NIS2: Key Vault purge protection, soft delete ≥ 7 days, default deny | `custom_checks/dora_nis2_resilience.py` (`CKV_DORA_002`) | Custom Checkov check |
| Cost tag enforcement | `custom_checks/finops_tags*.yaml`, `finops_labels_gcp.yaml` | Custom Checkov YAML checks |
| Checkov skip list | `.checkov.yaml` skips `CKV_GCP_38`. Inline skips in the example for `CKV_AZURE_33`, `CKV2_AZURE_1`, and `CKV2_AZURE_21`, each with a justification. | Checkov configuration and inline annotations |
| Private networking | Azure Key Vault and the FOCUS storage account, both via private endpoints | Terraform |
| Identity and transport | IMDSv2 on AWS EC2, TLS 1.2 minimum on Azure storage, `force_ssl` on RDS | Terraform |

### 6.1 Supply Chain and SAST

| Control | Where | Mechanism |
|---|---|---|
| Action pinning | `.github/workflows/*.yml` | Every `uses:` references a full 40-character commit SHA with a trailing `# vN` comment; Checkov `CKV_GHA_*` rules fail the gate on a floating tag |
| Dependency updates | `.github/dependabot.yml` | Weekly `github-actions` updates for `/` (rewrites the SHA and its version comment) and `pip` updates for `/tools` (`tools/requirements-mcp.txt`) |
| Python SAST | `.github/workflows/codeql.yml` | CodeQL `security-extended` on `finops_core/`, `scripts/` and `tools/`, on push/PR to `main` and a weekly schedule; results upload to the code-scanning dashboard |

Checkov covers IaC and workflow configuration; CodeQL covers the repository's own Python. The two are complementary and neither replaces the other.

## 7. Cost Model

- **Infracost projects** (`infracost.yml`): `aws-prod-eu-central-1`, `azure-prod-westeurope`, `gcp-prod-europe-west3`.
- **Usage estimates**: only AWS has a usage file, which models 500 GB/month through the NAT gateway. Other resources use Infracost defaults.
- **Guardrails**:

| Level | Limit | Enforced by |
|---|---|---|
| Per resource | $80/month | OPA `deny` (rules 1A and 1B) |
| Per project | $200/month | OPA `deny` (rule 2); warn above $160 (rule 5) |
| Azure subscription | €40/month, with alerts at 50% and 80% | Azure Consumption Budget (runtime alert only) |

## 8. Known Limitations and Observations

These are things a reviewer should be aware of. The repository is a lab, so some are intentional.

1. **Placeholder identifiers.** The AWS AMI, NAT allocation and subnet IDs, and KMS ARNs (`123456789012`) are placeholders. `terraform plan` will not succeed against a real account without changes.
2. **Missing network definitions.** The AWS NAT gateway references an existing subnet and EIP by ID, and the GCP VM uses the `default` network. Neither has its network defined in this repository.
3. **Secrets in state.** The Azure VM SSH private key is created by `tls_private_key`, so it is stored in Terraform state. A remote, encrypted backend is needed for real use. No backend is configured in any root module.
4. **Provider version pins.** AWS uses `~> 5.0`, Azure uses `~> 3.100` (AzureRM 3.x), and GCP uses `~> 5.0`. Only the AWS and GCP constraints are for the same major version family.
5. **Example and README mismatch.** The Azure example README describes a hub-and-spoke network with VPN and ExpressRoute, but the code contains a single VNet and no gateways.
6. **Deletion behavior.** The AWS RDS instance sets `deletion_protection = true` but also `skip_final_snapshot = true`. A deletion would proceed without a final snapshot once protection is removed.
7. **Azure VM has no public IP and no inbound allow rule.** Admin access requires another path, such as a bastion or VPN, which is not defined here.
8. **Hard-coded values.** Regions, CIDR ranges, the budget date window, and the Azure alert email (`finops-alerts@example.com`) are hard-coded.

## 9. Extending the Architecture

- **New cloud resource:** add it to the relevant root directory, tag it with the required keys, and confirm that Checkov and the OPA rules still pass.
- **New project:** add an entry to `infracost.yml`, and add a usage file if the cost depends on consumption.
- **New policy:** add a rule to `policies/finops_guardrails.rego` and keep the `deny` and `allow` structure. Test both Infracost formats.
- **New check:** add a Python class under `custom_checks/` that extends `BaseResourceCheck`, or add a YAML check for simple attribute tests.
- **Shared code:** if the three clouds need common logic, move it into a `modules/` directory and reference it with `source`. This is not done today.
- **Local MCP tooling:** `tools/finops_mcp_server.py` exposes read-only tools and resources (tagging policy, cost-avoidance ledger, repository file listing) over `stdio`, configured in `.vscode/mcp.json`. It is a local authoring aid only: CI, workflows, policies and showback code never import it, and `tools/requirements-mcp.txt` is not installed by any pipeline.

## 10. End-to-End FinOps Operating Model: Shift-Left to Run-Time Allocation

Resource tags cover dedicated workloads, while shared multi-tenant services require usage-based splitting after deployment. The operating model covers both stages:

### 10.1 Pre-Deployment (Shift-Left Governance)

- **Cost and policy checks:** `Infracost` prices Terraform changes in CI/CD, `OPA/Rego` (`policies/finops_guardrails.rego`) blocks resources over $80/month and projects over $200/month, and `Checkov` checks DORA/NIS2 resilience baselines.
- **Tag validation:** Required cost tags (`Environment`, `Owner`, `CostCenter`, plus `SiteID` and `ServiceTier` for multi-site workloads) are checked before deployment.

### 10.2 Post-Deployment (FOCUS Exports and Shared Cost Allocation)

Dedicated workload costs are exported in **FOCUS** format (`examples/azure-multisite-finops/main.tf`). Shared platform services are split across business units and sites based on consumption metrics:

1. **Shared cost pools and metrics:**
   - **API Management (APIM):** Gateway HTTP requests per consumer subscription or `X-Business-Unit` header.
   - **Shared networking (Virtual WAN / ExpressRoute / Azure Firewall):** Processed bytes and network egress per spoke VNet or site.
   - **Shared compute (AKS):** Namespace and pod CPU/memory usage ratios (from `OpenCost` or `Kubecost`).
   - **Central monitoring (Log Analytics):** Daily data ingestion (GB) per workspace table or solution.

2. **Normalization and automation:**
   - Where shared platforms serve workloads with different resource profiles, raw usage metrics are normalized and combined with agreed business weights.
   - Scheduled **Azure Functions** (using **Managed Identity**) pull aggregated metrics from **Azure Monitor**, check for unusual spikes against historical baselines before publishing, and calculate the split percentages.

3. **Reporting and reconciliation:**
   - The split percentages are joined with **FOCUS cost exports** in **Power BI** (or written to Azure Cost Management Allocation Rules via REST API) for monthly showback/chargeback.
   - Weight changes, spike overrides, and monthly reconciliations are logged for audit purposes.