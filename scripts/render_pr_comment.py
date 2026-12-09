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
    return value


def _messages(value, key):
    items = value.get(key, [])  # an empty/undefined set is absent or [] in OPA JSON output
    if not isinstance(items, list) or not all(isinstance(m, str) for m in items):
        raise OpaResultError(f"OPA '{key}' must be an array of strings")
    return sorted(items)


def opa_status(opa_result):
    """Return (status, deny_messages, warn_messages); status comes solely from OPA's deny/warn."""
    value = extract_opa_value(opa_result)
    deny, warn = _messages(value, "deny"), _messages(value, "warn")
    status = "DENY" if deny else "WARN" if warn else "ALLOW"
    return status, deny, warn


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
