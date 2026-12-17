#!/usr/bin/env python3
"""Read-only local MCP server for FinOps & Governance authoring in VS Code.

Local authoring aid only. Never imported by CI, workflows, policies or showback code.
Exposes read-only tools/resources; all logic lives in ``finops_readonly`` (stdlib, tested).
Errors are raised (MCP ``isError``) instead of being returned as data.
"""

from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver import MCPServer

import finops_readonly as ro

REPO_ROOT = Path(__file__).resolve().parent.parent

mcp = MCPServer("infracost-finops-readonly")


@mcp.tool()
def list_repo_files(subdir: str = "") -> str:
    """List repository files (newline-separated, max 200; secrets/state/.git/.venv omitted)."""
    return "\n".join(ro.list_files(REPO_ROOT, subdir))


@mcp.tool()
def read_tagging_policy() -> str:
    """Read .checkov.yaml and the YAML custom checks (FinOps tags/labels). Read-only."""
    return ro.tagging_policy(REPO_ROOT)


@mcp.tool()
def read_cost_avoidance_ledger() -> str:
    """Read docs/cost-avoidance-ledger.json and summary. Read-only. Not realised savings."""
    return ro.cost_avoidance_ledger(REPO_ROOT)


@mcp.resource("finops://policy/tagging")
def resource_tagging_policy() -> str:
    """MCP Resource exposing FinOps tagging rules."""
    return ro.tagging_policy(REPO_ROOT)


@mcp.resource("finops://ledger/cost-avoidance")
def resource_cost_avoidance_ledger() -> str:
    """MCP Resource exposing the cost-avoidance ledger."""
    return ro.cost_avoidance_ledger(REPO_ROOT)



@mcp.tool()
def get_remediation_plan(opportunity_id: str) -> str:
    """Return a read-only RemediationIntent JSON plan for an opportunity (e.g. OPT-001).

    Hard-locks auto_merge=false and requires two Human-in-the-Loop approval gates.
    Never modifies repository files.
    """
    return ro.remediation_plan(REPO_ROOT, opportunity_id)


if __name__ == "__main__":
    mcp.run()
