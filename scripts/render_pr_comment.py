#!/usr/bin/env python3
"""Render the sticky PR comment (Markdown) from PolicyDecision/v1 evidence (stdlib only).

``--evidence-json`` (output of ``validate_policy_results.py``) is the single source of truth for the
verdict, errors, violations and policy coverage. ``--diff-json`` (output of ``evaluate_pr_diff.py``)
may only supply cost delta numbers, and only after its SHA-256 matches
``input_sha256["infracost.pr_diff"]`` recorded in the evidence.

When the evidence is missing or invalid, or the diff cannot be verified, the comment says the decision
is UNAVAILABLE and the exit code is 1 (fail closed). An OPA ALLOW is never presented as an overall CI pass.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from evaluate_pr_diff import render_markdown as render_cost_summary
from validate_policy_results import evaluate_set

MARKER = "<!-- finops-pr-diff-bot -->"
MAX_COMMENT_CHARS = 60000  # GitHub's hard limit is 65536
SCHEMA = "PolicyDecision/v1"
PR_DIFF_INPUT = "infracost.pr_diff"
VERDICTS = ("ALLOW", "WARN", "DENY", "ERROR")
_ICON = {"ALLOW": "✅", "WARN": "⚠️", "DENY": "⛔", "ERROR": "❌", "UNAVAILABLE": "❌"}
_VERDICT_TEXT = {
    "ALLOW": "No blocking violations in the evaluated OPA policy sets. "
             "This is **not** an overall CI pass: unit tests, Checkov and audit probes are separate gates.",
    "WARN": "No blocking violations, but warnings were raised. "
            "This is **not** an overall CI pass: unit tests, Checkov and audit probes are separate gates.",
    "DENY": "**This PR is blocked by the FinOps policy gate.**",
    "ERROR": "**Policy evaluation failed, so this PR is blocked.** Known violations are still listed below.",
}
_SHA256 = re.compile(r"[0-9a-f]{64}")


class EvidenceError(ValueError):
    """Evidence or diff is missing, invalid, or does not match what the evidence recorded."""


class OpaResultError(ValueError):
    """A single raw OPA result is missing or does not have the expected shape."""


def opa_status(opa_result):
    """Classify one raw ``opa eval`` deny/warn result as (status, deny, warn).

    Delegates to the validator so there is one implementation of the OPA contract. The renderer's
    verdict itself comes only from the PolicyDecision/v1 evidence.
    """
    try:
        return evaluate_set({"id": "opa-result", "contract": "allow_deny_warn"}, opa_result)
    except ValueError as exc:
        raise OpaResultError(str(exc)) from exc


def _str_list(value):
    return isinstance(value, list) and all(isinstance(m, str) for m in value)


def validate_evidence(ev):
    """Reject anything that is not a complete, internally consistent PolicyDecision/v1 object."""
    if not isinstance(ev, dict) or ev.get("schema") != SCHEMA:
        raise EvidenceError(f"policy evidence is not {SCHEMA}")
    verdict = ev.get("verdict")
    if verdict not in VERDICTS:
        raise EvidenceError(f"policy evidence has unknown verdict {verdict!r}")
    policy_results = ev.get("policy_results")
    if not isinstance(policy_results, dict) or not policy_results or not all(
            isinstance(v, str) for v in policy_results.values()):
        raise EvidenceError("policy evidence has no valid policy_results")
    violations = ev.get("violations")
    if not isinstance(violations, list) or not all(
            isinstance(v, dict) and all(isinstance(v.get(k), str) for k in ("rule_id", "severity", "reason"))
            for v in violations):
        raise EvidenceError("policy evidence has invalid violations")
    if not _str_list(ev.get("errors")):
        raise EvidenceError("policy evidence has invalid errors")
    if not isinstance(ev.get("evaluation_complete"), bool):
        raise EvidenceError("policy evidence has invalid evaluation_complete")
    for key in ("policies_expected", "policies_evaluated"):
        if not isinstance(ev.get(key), int) or isinstance(ev.get(key), bool):
            raise EvidenceError(f"policy evidence has invalid {key}")
    if not isinstance(ev.get("input_sha256"), dict):
        raise EvidenceError("policy evidence has no input_sha256 map")
    complete, errors = ev["evaluation_complete"], ev["errors"]
    if verdict in ("ALLOW", "WARN") and (errors or not complete):
        raise EvidenceError(f"verdict {verdict} contradicts errors or incomplete coverage")
    if verdict == "ALLOW" and violations:
        raise EvidenceError("verdict ALLOW contradicts recorded violations")
    if verdict == "WARN" and any(v["severity"] == "HIGH" for v in violations):
        raise EvidenceError("verdict WARN contradicts HIGH-severity violations")
    if verdict == "ERROR" and not errors:
        raise EvidenceError("verdict ERROR without any recorded error")
    return ev


def load_evidence(path):
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise EvidenceError(f"policy evidence unreadable ({exc.strerror or type(exc).__name__})") from exc
    try:
        ev = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise EvidenceError("policy evidence is not valid JSON") from exc
    return validate_evidence(ev)


def load_verified_diff(path, evidence):
    """Return the parsed PR diff only if its bytes hash to the value the evidence recorded."""
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise EvidenceError(f"PR diff unreadable ({exc.strerror or type(exc).__name__})") from exc
    expected = evidence["input_sha256"].get(PR_DIFF_INPUT)
    if not isinstance(expected, str) or not _SHA256.fullmatch(expected):
        raise EvidenceError(f"evidence records no SHA-256 for {PR_DIFF_INPUT}; cost numbers cannot be verified")
    if hashlib.sha256(raw).hexdigest() != expected:
        raise EvidenceError(f"PR diff SHA-256 does not match evidence input_sha256[{PR_DIFF_INPUT}]")
    try:
        diff = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise EvidenceError("PR diff is not valid JSON") from exc
    if not isinstance(diff, dict):
        raise EvidenceError("PR diff JSON must be an object")
    return diff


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
    lines += ["", "_Attribution only; the verdict above comes solely from the policy evidence._", ""]
    return lines


def _bullet(message):
    return "- " + " ".join(str(message).split())


def _provenance_line(ev):
    return (f"_Evidence: head `{ev.get('head_sha') or 'unknown'}`, evaluated `{ev.get('evaluated_sha') or 'unknown'}`, "
            f"run `{ev.get('workflow_run_id') or 'unknown'}` (attempt {ev.get('run_attempt') or 'unknown'}), "
            f"evaluated at {ev.get('evaluated_at_utc') or 'unknown'}._")


def render_comment(evidence, diff=None, run_url=None):
    """Comment for validated evidence. ``diff`` must already be verified with ``load_verified_diff``."""
    verdict = evidence["verdict"]
    lines = [MARKER, f"## {_ICON[verdict]} FinOps Policy Decision: {verdict}", "", _VERDICT_TEXT[verdict], "",
             _provenance_line(evidence), ""]

    policy_results = evidence["policy_results"]
    complete = evidence["evaluation_complete"]
    lines += ["### Policy coverage", "",
              f"Required policy sets evaluated: {evidence['policies_evaluated']}/{evidence['policies_expected']}"
              f" ({'complete' if complete else 'INCOMPLETE'})", "",
              "| Policy set | Result |", "| :--- | :--- |"]
    lines += [f"| `{k}` | {v} |" for k, v in sorted(policy_results.items())]
    if "TEST_ONLY" in policy_results.values():
        lines += ["", "_TEST_ONLY sets were not evaluated against this revision (no trusted input)._"]
    lines.append("")
    if evidence["errors"]:
        lines += ["### Errors", ""] + [_bullet(e) for e in evidence["errors"]] + [""]
    if evidence["violations"]:
        lines += ["### Violations", ""]
        for v in evidence["violations"]:
            resource = f" `{v['resource']}`" if v.get("resource") else ""
            lines.append(_bullet(f"[{v['severity']}] `{v['rule_id']}`{resource} {v['reason']}"))
        lines.append("")

    if diff is not None:
        lines += render_attribution(diff)
        summary = render_cost_summary(diff)
        heading = "## PR FinOps Cost Diff Summary"
        if summary.startswith(heading):
            summary = summary[len(heading):].lstrip("\n")
        lines += ["### Cost summary", "", summary.rstrip("\n"), ""]
    else:
        lines += ["### Cost delta", "", "Not shown: no verified PR diff was supplied.", ""]
    if run_url:
        lines += [f"[Workflow run]({run_url})", ""]
    return _finish(lines)


def render_unavailable(reason, run_url=None):
    """Fail-closed comment used when the evidence or the diff cannot be trusted."""
    lines = [MARKER, f"## {_ICON['UNAVAILABLE']} FinOps Policy Decision: UNAVAILABLE", "",
             "**Decision unavailable: the policy evidence is missing or invalid, so this PR is blocked (fail closed).**",
             "", _bullet(reason), ""]
    if run_url:
        lines += [f"[Workflow run]({run_url})", ""]
    return _finish(lines)


def _finish(lines):
    body = "\n".join(lines)
    if len(body) > MAX_COMMENT_CHARS:
        body = body[:MAX_COMMENT_CHARS].rstrip() + "\n\n_…comment truncated; see the workflow Job Summary for the full report._\n"
    return body if body.endswith("\n") else body + "\n"


def build_parser():
    p = argparse.ArgumentParser(description="Render the sticky PR policy decision comment.")
    p.add_argument("--evidence-json", type=Path, required=True,
                   help="PolicyDecision/v1 output of validate_policy_results.py (verdict source of truth)")
    p.add_argument("--diff-json", type=Path,
                   help="Output of evaluate_pr_diff.py; used for cost numbers only if its SHA-256 is verified")
    p.add_argument("--output-md", type=Path, required=True, help="Comment Markdown output path")
    p.add_argument("--run-url", help="Optional link to the workflow run")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        evidence = load_evidence(args.evidence_json)
        diff = load_verified_diff(args.diff_json, evidence) if args.diff_json else None
        body = render_comment(evidence, diff, args.run_url)
        code = 0
    except EvidenceError as exc:
        print(f"error: {exc}", file=sys.stderr)
        body, code = render_unavailable(str(exc), args.run_url), 1
    except (KeyError, TypeError, ValueError) as exc:
        reason = f"cost diff could not be rendered ({type(exc).__name__})"
        print(f"error: {reason}", file=sys.stderr)
        body, code = render_unavailable(reason, args.run_url), 1
    args.output_md.write_text(body, encoding="utf-8")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
