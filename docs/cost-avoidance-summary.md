# Cost Avoidance Summary

*Auto-generated from [`cost-avoidance-ledger.json`](cost-avoidance-ledger.json) by `scripts/record_cost_avoidance.py`. Do not edit by hand.*

Cost avoidance is spend that was prevented before it reached the cloud bill. It does **not** appear on the invoice, so it is reported separately from Realised savings in the [Opportunity Register](opportunity-register.md). Annualised = monthly × 12 (see [Business Value & Tangible Benefits](business-value-and-tangible-benefits.md), Section 3).

**Total avoided: `$0.00/mo` (`$0.00/yr`) across 0 recorded changes.**

Illustrative seed entries (excluded from the total above): `$137.18/mo` across 2.

| PR | Resource | Baseline ($/mo) | Revised ($/mo) | Avoided ($/mo) | Avoided ($/yr) | Reason | Recorded |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| `lab-seed-gcp` | `google_compute_instance.app_vm` | $73.22 | $0.00 | **$73.22** | $878.64 | Seed example: GCP VM estimate caught by the Infracost PR gate; change not shipped as proposed *(illustrative seed)* | 2026-12-07 |
| `lab-seed-aws` | `aws_nat_gateway.nat` | $63.96 | $0.00 | **$63.96** | $767.52 | Seed example: AWS NAT Gateway estimate caught by the Infracost PR gate; change not shipped as proposed *(illustrative seed)* | 2026-12-07 |
## How to Test / Trigger Cost Avoidance in GitHub Actions

The [`Record Cost Avoidance`](../.github/workflows/cost-avoidance.yml) workflow (`cost-avoidance.yml`) runs in two ways.

**1. Automatically on push and pull request.** When a change touches `scripts/**`, `docs/cost-avoidance-*` or the workflow file, the `test` job runs the script's unit tests (`python3 -m unittest discover -s scripts -v`). Nothing is recorded in this mode.

**2. Manually, to record avoided spend.** Go to **Actions → Record Cost Avoidance → Run workflow** (`workflow_dispatch`), pick the branch and fill in the inputs. The non-blocking `record` job then runs the script. It never commits.

Sample test inputs:

| Input | Value |
| :--- | :--- |
| `pr` | `45` |
| `resource` | `azurerm_kubernetes_cluster.aks_prod` |
| `baseline-monthly` | `420.00` |
| `revised-monthly` | `240.00` |
| `reason` | `Blocked oversized D8s_v3 node pool via OPA budget policy` |

These inputs avoid `$180.00/mo` (`$2,160.00/yr`). The run is a test: its output lives only in the run, so no sample entry is added to the ledger.

Where to look afterwards:

- **Job Summary:** open the run, then the **Summary** page. The `record` job renders the full summary table there.
- **Ledger artifact:** at the bottom of the same Summary page, under **Artifacts**, download `cost-avoidance-ledger`. It holds the updated `cost-avoidance-ledger.json` and `cost-avoidance-summary.md`.
- **Keeping the entry:** copy both files from the artifact into `docs/` and commit them in the PR. To try it locally first, pass `--ledger` and `--summary` paths in `/tmp` so the real ledger stays untouched.
