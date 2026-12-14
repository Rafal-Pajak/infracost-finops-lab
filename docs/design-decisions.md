# Design Decisions & Trade-offs (ADR-lite)

Short architecture decision records for the choices a reviewer is most likely to question. Each entry states the context, the decision, and the consequences accepted. Status is `Accepted` unless noted.

The summary table lives in [README.md](../README.md#design-decisions--trade-offs-adr-lite); this page holds the full rationale.

---

## ADR-001: `finops_core` uses the Python standard library only

* **Status:** Accepted
* **Context:** `finops_core` is the canonical `CostRecord` contract shared by the FOCUS and Infracost adapters. It performs money arithmetic and schema validation that every downstream report depends on.
* **Decision:** No third-party runtime dependency. Amounts are stored as integer cents, currency is validated against an explicit allowlist, and adapters are hand-written.
* **Consequences:**
  * The contract runs unchanged in any CI image and in the `python3` shipped with the runner; there is no dependency drift and no supply-chain surface.
  * No `pydantic` validation ergonomics and no `pandas` convenience; adapter code is more verbose.
  * Floating-point money bugs are avoided by construction, at the cost of explicit rounding rules in the adapters.
* **Evidence:** `finops_core/` (10 `unittest` tests), `README.md` capability matrix.

## ADR-002: The MCP server is read-only

* **Status:** Accepted
* **Context:** `.vscode/mcp.json` exposes repository context to a local AI assistant. An assistant with write access could silently mutate policies, ledgers or Terraform.
* **Decision:** `tools/finops_mcp_server.py` exposes only read-only tools and resources (tagging policy, cost-avoidance ledger, repository file listing). Path confinement is symlink-safe, secrets and state files are filtered, and an AST guard rejects write-capable code.
* **Consequences:**
  * The blast radius of a misbehaving assistant is limited to reading already-committed content.
  * No write tools exist, so every change still goes through a human-authored PR.
  * The server is a local authoring aid only: CI, workflows, policies and showback code never import it, and `tools/requirements-mcp.txt` is not installed by any pipeline.
* **Evidence:** `tools/finops_readonly.py`, `scripts/test_finops_mcp_server.py` (21 tests), `scripts/test_vscode_mcp_config.py` (5 tests).

## ADR-003: Two-level PR delta thresholds with an explicit approval label

* **Status:** Accepted
* **Context:** A single expensive resource and a broad slow drift are different risks. A flat project-level threshold hides both: one large resource can pass under a project cap, and many small additions can pass unnoticed.
* **Decision:** `policies/pr_diff_guardrails.rego` evaluates two independent levels:
  * per resource: `deny` above $30/month, `warn` for $15–$30;
  * per project: `deny` above $50/month, `warn` for $20–$50.
  Justified growth is unblocked only by the `finops-approved-delta` label. Incomplete or usage-unestimated resources stay blocking and are excluded from threshold attribution.
* **Consequences:**
  * Two threshold pairs to tune and document, and a label that must be applied deliberately.
  * A reviewer sees which level triggered the verdict, because the sticky comment attributes every threshold.
  * The absolute $80/resource and $200/project caps in `finops_guardrails.rego` remain independent of these deltas.
* **Evidence:** `policies/pr_diff_guardrails.rego`, `policies/pr_diff_guardrails_test.rego`, `scripts/render_pr_comment.py`.

## ADR-004: CI gates stay deterministic and LLM-free

* **Status:** Accepted
* **Context:** The repository maps technical controls to DORA/NIS2 expectations. Evidence has to be reproducible by a third party, months later, from the same commit.
* **Decision:** Every gate in `.github/workflows/` is deterministic: Checkov, Infracost, pinned OPA, and stdlib Python. AI assistance is confined to local authoring under `.claude/`.
* **Consequences:**
  * A failing gate can always be reproduced locally with the documented commands.
  * No model version, prompt or provider outage can change a verdict.
  * Authoring convenience is lower than a fully agentic pipeline; the trade is deliberate.
* **Evidence:** `.github/workflows/`, `CONTRIBUTING.md`, `CLAUDE.md`.

## ADR-005: Cost Avoidance and Realised Savings are separate ledgers

* **Status:** Accepted
* **Context:** Prevented spend (a blocked or revised PR) and billed-spend reduction (post-deployment invoices) are different measurements with different provenance.
* **Decision:** `scripts/record_cost_avoidance.py` writes only verified avoidance entries, keyed by `(pr, project, resource)` and floored at the pre-change baseline. Entries require `--blocked-sha`, `--revised-sha` and `--approved-by`. Illustrative seed entries are excluded from totals. Realised savings stay in `docs/opportunity-register.md`.
* **Consequences:**
  * The two numbers are never summed into a single headline figure.
  * Recording requires artifact provenance, so a manual claim cannot silently enter the ledger.
  * Reporting has two paths and two audiences (engineering and finance).
* **Evidence:** `docs/cost-avoidance-ledger.json`, `docs/cost-avoidance-summary.md`, `scripts/test_record_cost_avoidance.py` (43 tests).

## ADR-006: Remediation is generated, never auto-committed

* **Status:** Accepted
* **Context:** Deterministic Terraform rewrites are safe to compute but still change production-shaped infrastructure.
* **Decision:** `scripts/generate_remediation_pr.py` defaults to `--dry-run`, is idempotent, rewrites only the target attribute, and refuses to write when any FinOps tag or DORA/NIS2 attribute would change. `remediation-pr.yml` publishes a patch artifact and never commits or opens a PR.
* **Consequences:**
  * A human always reviews and merges the diff.
  * Automation stops at the patch boundary, so no bot identity needs write access to `main`.
  * The generator is scoped to explicit rules (VM `size`, managed disk `storage_account_type`); anything else exits with `not automatable`.
* **Evidence:** `scripts/generate_remediation_pr.py`, `scripts/test_generate_remediation_pr.py` (36 tests), `.github/workflows/remediation-pr.yml`.

---

## Related documents

* [Architecture Overview](architecture.md) — component and end-to-end diagrams, enforcement pipeline.
* [Baseline Revision Audit (P0.1)](audit-p0-1.md) — historical snapshot of commit `b0f9befd`.
* [CONTRIBUTING.md](../CONTRIBUTING.md) — local setup, test suites and MCP instructions.
