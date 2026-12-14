# Contributing & Local Verification

All changes to Terraform modules, OPA policies, or the FOCUS 1.0 showback engine must pass local deterministic checks before pushing to `main`.

## 1. Prerequisites
- **Terraform** (`>= 1.6`)
- **Infracost CLI** (`INFRACOST_API_KEY` configured)
- **Open Policy Agent (`opa`)** — install `v1.1.0` to match the pin in `.github/workflows/finops-gate.yml` (the workflow downloads `opa_linux_amd64_static` from the OPA release page and verifies its SHA-256)
- **Python 3** (`>= 3.10`). The FinOps engines (`finops_core/`, `examples/`, `scripts/`) use the standard library only; the optional read-only MCP server in `tools/` is the single exception and pins `mcp==2.3.0` in `tools/requirements-mcp.txt`
- **pre-commit** (installs and pins Checkov 3.4.14 itself, matching the CI image; no manual `.venv` is needed for the Checkov hook)

## 2. Local Environment Setup

Create the virtual environment and install the optional MCP dependency (local authoring only — CI never installs it):

    python3 -m venv .venv
    .venv/bin/python -m pip install -r tools/requirements-mcp.txt

`.venv/` is git-ignored. The unified test runner shells out to the `checkov` executable, so **`.venv/bin` must be on `PATH`** (or `checkov` must be installed system-wide). Activate the environment first, or prefix the command:

    source .venv/bin/activate
    # or: PATH="$PWD/.venv/bin:$PATH" python3 scripts/run_tests.py -v

Without `checkov` on `PATH` the Checkov-backed tests raise `FileNotFoundError` and the suite reports errors instead of skipping.

## 3. Running Test Suites Locally

Run OPA policy unit tests (78 tests):

    opa test policies/ -v

Run FOCUS showback unit tests (39 tests):

    python3 -m unittest discover -s examples/azure-multisite-finops -v

Run the unified Python test suite across all modules (270 tests: `finops_core` 10, FOCUS showback 39, AI/K8s unit economics 39, `scripts` 182):

    REQUIRE_CHECKOV=1 python3 scripts/run_tests.py -v

`REQUIRE_CHECKOV=1` turns a *skipped* Checkov test into a hard failure. It does not install Checkov; the runner instead prepends the interpreter's own `bin` directory to `PATH` when `checkov` is not already resolvable, so `python3 scripts/run_tests.py` works from an unactivated `.venv` too. Keep `.venv/bin` on `PATH` as described in section 2 when you want the shell itself to resolve `checkov`.

Check Markdown links and heading anchors offline (no network, no rate limits):

    python3 scripts/check_markdown_links.py

The same command also runs the PR diff gate, PR comment renderer, cost avoidance, remediation generator, MCP server and VS Code MCP config tests. Preview a remediation for an Opportunity Register entry (never writes; use `--apply` to edit the `.tf` files, `--output-patch FILE` to save the diff):

    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --dry-run

See [Automated Remediation PRs](docs/opportunity-register.md#automated-remediation-prs-pull-request-as-a-service).

To exercise the PR cost diff gate locally, feed two Infracost JSON breakdowns to the evaluator and then to OPA:

    python3 scripts/evaluate_pr_diff.py \
      --baseline-json /tmp/infracost-baseline.json \
      --proposed-json /tmp/infracost-proposed.json \
      --output-json /tmp/pr-diff-eval.json \
      --output-md /tmp/pr-diff-eval.md
    opa eval --format json -i /tmp/pr-diff-eval.json -d policies/pr_diff_guardrails.rego "data.infracost.pr_diff"

To trigger the `Record Cost Avoidance` workflow manually, see [How to Test / Trigger Cost Avoidance in GitHub Actions](docs/cost-avoidance-summary.md#how-to-test--trigger-cost-avoidance-in-github-actions).

Regenerate the FOCUS showback summary after modifying `showback_report.py` or `sample-focus-export-6m.csv` (`--csv` defaults to the sample export; pass it explicitly to use another file):

    python3 examples/azure-multisite-finops/showback_report.py --csv examples/azure-multisite-finops/sample-focus-export-6m.csv --output examples/azure-multisite-finops/showback-summary.md

## 4. Pre-Commit Hooks

Install and run the automated local gate (Checkov + Infracost + OPA + Markdown links) across all files:

    pre-commit install
    pre-commit run --all-files

The hooks run `checkov` on `.tf` changes, the Infracost/OPA guardrail evaluation, `opa test policies/ -v` (78 Rego tests) on `policies/**/*.rego` changes, and `scripts/check_markdown_links.py` on `.md` changes, so policy and documentation breakage is caught before `git commit` reaches GitHub Actions.

## 5. Read-Only MCP Server (VS Code, optional)

`.vscode/mcp.json` starts `tools/finops_mcp_server.py` with `${workspaceFolder}/.venv/bin/python`, so the environment from section 2 must exist before the server can start. In VS Code open the Command Palette → **MCP: List Servers** → `infracost-finops-readonly` → **Start**. The server exposes read-only tools and resources only (tagging policy, cost-avoidance ledger, repository file listing) and is never imported by CI, workflows, policies or showback code.

## 6. AI-Assisted Authoring Guidelines
- `.claude/BINDINGS.md` and `.claude/skills/` provide local authoring assistance for Rego rules and FinOps workflows.
- Never introduce LLM runtime dependencies into `.github/workflows/`, `policies/`, or `examples/azure-multisite-finops/showback_report.py` — CI/CD gates must remain strictly deterministic.
