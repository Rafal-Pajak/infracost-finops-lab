# Contributing & Local Verification

All changes to Terraform modules, OPA policies, or the FOCUS 1.0 showback engine must pass local deterministic checks before pushing to `main`.

## 1. Prerequisites
- **Terraform** (`>= 1.6`)
- **Infracost CLI** (`INFRACOST_API_KEY` configured)
- **Open Policy Agent (`opa`)** (`v1.1.0` recommended to match `.github/workflows/finops-gate.yml`)
- **Python 3** (`>= 3.10`, standard library only — no third-party `pip` packages required)
- **pre-commit** (installs and pins Checkov 3.4.14 itself, matching the CI image; no manual `.venv` is needed for the Checkov hook)

## 2. Running Test Suites Locally

Run OPA policy unit tests (78 tests):

    opa test policies/ -v

Run FOCUS showback unit tests (39 tests):

    python3 -m unittest discover -s examples/azure-multisite-finops -v

Run the unified Python test suite across all modules (217 tests; set `REQUIRE_CHECKOV=1` to fail if `checkov` is not installed):

    REQUIRE_CHECKOV=1 python3 scripts/run_tests.py -v

The same command also runs the remediation PR generator tests (`scripts/test_generate_remediation_pr.py`). Preview a remediation for an Opportunity Register entry (never writes; use `--apply` to edit the `.tf` files, `--output-patch FILE` to save the diff):

    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --dry-run

See [Automated Remediation PRs](docs/opportunity-register.md#automated-remediation-prs-pull-request-as-a-service).

To trigger the `Record Cost Avoidance` workflow manually, see [How to Test / Trigger Cost Avoidance in GitHub Actions](docs/cost-avoidance-summary.md#how-to-test--trigger-cost-avoidance-in-github-actions).

Regenerate the FOCUS showback summary after modifying `showback_report.py` or `sample-focus-export-6m.csv` (`--csv` defaults to the sample export; pass it explicitly to use another file):

    python3 examples/azure-multisite-finops/showback_report.py --csv examples/azure-multisite-finops/sample-focus-export-6m.csv --output examples/azure-multisite-finops/showback-summary.md

## 3. Pre-Commit Hooks

Install and run the automated local gate (Checkov + Infracost + OPA) across all files:

    pre-commit install
    pre-commit run --all-files

## 4. AI-Assisted Authoring Guidelines
- `.claude/BINDINGS.md` and `.claude/skills/` provide local authoring assistance for Rego rules and FinOps workflows.
- Never introduce LLM runtime dependencies into `.github/workflows/`, `policies/`, or `examples/azure-multisite-finops/showback_report.py` — CI/CD gates must remain strictly deterministic.
