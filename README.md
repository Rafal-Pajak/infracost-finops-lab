# Multi-Cloud Shift-Left FinOps & DevSecOps Lab

Demonstration repository combining cloud cost estimation and automated FinOps/Security policy enforcement prior to infrastructure deployment (AWS, Azure, GCP):

- **Infracost (`infracost.yml`)** – IaC cost estimation (baseline fixed costs + usage modeling via `infracost-usage.yml`).
- **Checkov (`custom_checks/`)** – Security & DORA/NIS2 resilience validation plus mandatory cost-allocation tags/labels (`Environment`, `Owner`, `CostCenter`).
- **Open Policy Agent (`policies/finops_guardrails.rego`)** – Hard budget guardrails at resource ($80/mo) and project ($150/mo) levels.
- **Pre-commit & GitHub Actions** – Automated shift-left checks locally on commit and in CI/CD pipelines.
