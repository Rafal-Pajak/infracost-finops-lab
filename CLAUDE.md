# CLAUDE.md

Multi-cloud shift-left FinOps & DevSecOps lab (AWS, Azure, GCP). Cost estimation with Infracost, security/tagging checks with Checkov, and budget guardrails with OPA. See `README.md` for the overview.

## Infracost Agent Skills

Official Infracost skills from https://github.com/infracost/agent-skills (commit `af760a1`, Apache-2.0) are installed in `.claude/skills/`:

| Skill | Path | Purpose |
| --- | --- | --- |
| `infracost-scan` | `.claude/skills/scan/SKILL.md` | Estimate costs for an IaC project, find savings, flag FinOps/tagging policy violations |
| `infracost-price-lookup` | `.claude/skills/price-lookup/SKILL.md` | Price a resource by generating sample Terraform, no existing code needed |
| `iac-generation` | `.claude/skills/iac-generation/SKILL.md` | Cost-optimization and tagging compliance for IaC being written (Terraform, Terragrunt, CloudFormation, Pulumi, CDK) |
| `fix-findings` | `.claude/skills/fix-findings/SKILL.md` | Apply Infracost FinOps findings locally or have Infracost Agents draft a PR/ticket |

- `.claude/BINDINGS.md` is the capability-to-command map the skills link to (`../../BINDINGS.md`). Keep it next to `.claude/skills/`, or the links break.
- `.claude/LICENSE-infracost-agent-skills` is the upstream license.
- The skills need the Infracost CLI and a free Infracost account (https://dashboard.infracost.io). The upstream Claude Code plugin also starts an `infracost mcp` server; that upstream server is not configured here, so the skills run through the CLI. The repository does ship its own read-only FinOps MCP server (`tools/finops_mcp_server.py`, wired in `.vscode/mcp.json`), which is unrelated to the Infracost skills and never used by CI.
- To update: re-clone `infracost/agent-skills`, copy `plugins/infracost/skills/*` and `plugins/infracost/BINDINGS.md` again, and update the commit hash above.
