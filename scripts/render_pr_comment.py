#!/usr/bin/env python3
"""Render the sticky PR comment (Markdown) for the PR Cost Diff Gate (stdlib only).

Inputs: the diff payload from ``evaluate_pr_diff.py`` and the ``opa eval`` JSON result for
``data.infracost.pr_diff``. The ALLOW / WARN / DENY status is derived *only* from the ``deny`` and
``warn`` arrays returned by OPA; no cost thresholds are evaluated here.
"""
import argparse
import json
import sys
from pathlib import Path

from evaluate_pr_diff import render_markdown

MARKER = "<!-- finops-pr-diff-bot -->"
MAX_COMMENT_CHARS = 60000  # GitHub's hard limit is 65536
_STATUS_ICON = {"ALLOW": "✅", "WARN": "⚠️", "DENY": "⛔"}
_SUMMARY_HEADING = "## PR FinOps Cost Diff Summary"


class OpaResultError(ValueError):
    """The OPA result is missing or does not have the expected shape."""


def extract_opa_value(opa_result):
    """Return the ``data.infracost.pr_diff`` object from raw ``opa eval --format json`` output.

    Also accepts an already-unwrapped object such as ``{"deny": [...], "warn": [...]}``.
    """
    if not isinstance(opa_result, dict):
        raise OpaResultError("OPA result must be a JSON object")
    if "result" in opa_result:
        try:
            value = opa_result["result"][0]["expressions"][0]["value"]
        except (IndexError, KeyError, TypeError) as exc:
            raise OpaResultError("OPA result has no evaluated expression value (undefined query?)") from exc
    else:
        value = opa_result
    if not isinstance(value, dict):
        raise OpaResultError("OPA expression value must be an object with 'deny' and 'warn'")
    if not any(k in value for k in ("allow", "deny", "warn")):
        raise OpaResultError("OPA result has none of 'allow', 'deny' or 'warn'; refusing to assume ALLOW")
    return value


def _messages(value, key):
    """Return the sorted string array ``key``; a missing or mistyped array is a contract error."""
    if key not in value:
        raise OpaResultError(f"OPA result is incomplete: required '{key}' array is missing")
    items = value[key]
    if not isinstance(items, list) or not all(isinstance(m, str) for m in items):
        raise OpaResultError(f"OPA '{key}' must be an array of strings")
    return sorted(items)


def opa_status(opa_result):
    """Return (status, deny_messages, warn_messages); status comes solely from OPA's deny/warn.

    A complete response has both ``deny`` and ``warn`` arrays (empty is fine). ``allow`` may be
    absent only when ``deny`` is non-empty (OPA leaves an undefined rule out). Anything else, e.g.
    ``{"allow": false}``, ``{"warn": []}`` or ``{"deny": []}``, is an incomplete/contradictory
    response and raises OpaResultError (reported as ERROR), never ALLOW.
    """
    value = extract_opa_value(opa_result)
    deny, warn = _messages(value, "deny"), _messages(value, "warn")
    allow = value.get("allow")
    if "allow" in value and not isinstance(allow, bool):
        raise OpaResultError("OPA 'allow' must be a boolean")
    if deny and allow is True:
        raise OpaResultError("OPA result is contradictory: allow=true with deny reasons")
    if not deny and allow is not True:
        raise OpaResultError("OPA result is incomplete: no deny reason and allow is not true")
    status = "DENY" if deny else "WARN" if warn else "ALLOW"
    return status, deny, warn


# Display-only attribution bands. Verdicts are NEVER derived from these; they only explain which
# OPA threshold (policies/pr_diff_guardrails.rego) a complete estimate crossed.
RESOURCE_BANDS = ((30.0, "$30/mo (DENY)"), (15.0, "$15/mo (WARN)"))
PROJECT_BANDS = ((50.0, "$50/mo (DENY)"), (25.0, "$25/mo (WARN)"))
ANNUAL_HEADER = "Annualized Extrapolation (12 mo, not a budget)"


def _band(delta, bands):
    for limit, label in bands:
        if delta > limit:
            return f"> {label}"
    return None


def _status(item):
    return item.get("estimate_status", "complete")  # older payloads have no status


def _attribution_rows(diff):
    rows, excluded = [], []
    for c in diff.get("resource_changes", []):
        if _status(c) != "complete":
            excluded.append(c)
            continue
        if c.get("change_type") not in ("added", "modified"):
            continue
        band = _band(c["delta_monthly"], RESOURCE_BANDS)
        if band:
            rows.append(("resource", c["project"], c["resource"], c["delta_monthly"], band))
    blocked_projects = {c["project"] for c in excluded}
    for p in diff.get("projects", []):
        band = _band(p["delta_monthly"], PROJECT_BANDS)
        if band:
            rows.append(("project", p["project"], "*(project total)*", p["delta_monthly"], band,
                         "incomplete" if p["project"] in blocked_projects else "complete"))
    return rows, excluded


def render_attribution(diff):
    """Markdown section attributing crossed thresholds; excluded resources listed separately."""
    rows, excluded = _attribution_rows(diff)
    lines = ["### Threshold Attribution & Estimate Status", ""]
    if rows:
        lines += [f"| Scope | Project | Resource | Delta ($/mo) | Threshold Exceeded | Estimate Status | {ANNUAL_HEADER} |",
                  "| :--- | :--- | :--- | ---: | :--- | :--- | ---: |"]
        for row in rows:
            scope, proj, res, delta, band = row[:5]
            status = row[5] if len(row) > 5 else "complete"
            lines.append(f"| {scope} | `{proj}` | {res if scope == 'project' else f'`{res}`'} | `{delta:+,.2f}` | "
                         f"{band} | `{status}` | `{delta * 12:+,.2f} USD/yr` |")
    else:
        lines.append("No per-resource or per-project threshold exceeded by resources with a complete estimate.")
    if excluded:
        lines += ["", "**Excluded from threshold calculations until data is complete:**", "",
                  f"| Project | Resource | Estimate Status | Delta ($/mo) | {ANNUAL_HEADER} |",
                  "| :--- | :--- | :--- | ---: | ---: |"]
        for c in excluded:
            lines.append(f"| `{c['project']}` | `{c['resource']}` | `{_status(c)}` | "
                         f"`{c['delta_monthly']:+,.2f}` | `{c['delta_monthly'] * 12:+,.2f} USD/yr` |")
    lines += ["", "_Attribution only; the verdict above comes solely from OPA._", ""]
    return lines


def _bullet(message):
    return "- " + " ".join(message.split())


def render_comment(diff, opa_result, run_url=None):
    status, deny, warn = opa_status(opa_result)
    lines = [MARKER, f"## {_STATUS_ICON[status]} FinOps PR Cost Diff Gate: {status}", ""]
    if status == "DENY":
        lines.append("**This PR is blocked by the FinOps guardrails.**")
    elif status == "WARN":
        lines.append("**This PR passes the gate, but with warnings.**")
    else:
        lines.append("**All FinOps PR diff guardrails passed.**")
    lines.append("")
    if deny:
        lines += ["### Blocking reasons (deny)", ""] + [_bullet(m) for m in deny] + [""]
    if warn:
        lines += ["### Warnings", ""] + [_bullet(m) for m in warn] + [""]

    summary = render_markdown(diff)
    if summary.startswith(_SUMMARY_HEADING):
        summary = summary[len(_SUMMARY_HEADING):].lstrip("\n")
    lines += render_attribution(diff)
    lines += ["### Cost summary", "", summary.rstrip("\n"), ""]
    if run_url:
        lines += [f"[Workflow run]({run_url})", ""]
    body = "\n".join(lines)
    if len(body) > MAX_COMMENT_CHARS:
        body = body[:MAX_COMMENT_CHARS].rstrip() + "\n\n_…comment truncated; see the workflow Job Summary for the full report._\n"
    return body if body.endswith("\n") else body + "\n"


def build_parser():
    p = argparse.ArgumentParser(description="Render the sticky PR cost diff comment.")
    p.add_argument("--diff-json", type=Path, required=True, help="Output JSON of evaluate_pr_diff.py")
    p.add_argument("--opa-json", type=Path, required=True, help="`opa eval --format json` result")
    p.add_argument("--output-md", type=Path, required=True, help="Comment Markdown output path")
    p.add_argument("--run-url", help="Optional link to the workflow run")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        diff = json.loads(args.diff_json.read_text(encoding="utf-8"))
        opa_result = json.loads(args.opa_json.read_text(encoding="utf-8"))
        if not isinstance(diff, dict):
            raise ValueError("diff JSON must be an object")
        comment = render_comment(diff, opa_result, args.run_url)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    args.output_md.write_text(comment, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
