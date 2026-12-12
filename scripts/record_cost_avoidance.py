#!/usr/bin/env python3
"""Record cost avoidance (spend prevented by a shift-left gate). Standard library only.

A PR that was blocked or redesigned by a guardrail has a baseline (blocked) monthly estimate and
a revised one. The difference is cost avoidance. It is tracked in a ledger separate from realised
savings, because it never appears on the invoice.

Usage:
    # Manual entry
    python3 scripts/record_cost_avoidance.py --pr 42 --resource aws_nat_gateway.main \
        --baseline-monthly 140 --revised-monthly 60 --reason "Redesigned below $80/mo limit"

    # From two pr-diff-eval.json artifacts (output of evaluate_pr_diff.py): the blocked run and
    # the revised run of the same PR. Provenance flags are mandatory.
    python3 scripts/record_cost_avoidance.py --pr 42 --blocked-eval blocked-eval.json \
        --revised-eval revised-eval.json --blocked-sha 1a2b3c4 --revised-sha 5d6e7f8 \
        --approved-by alice --reason "Blocked by OPA guardrail"

Re-recording the same (pr, project, resource) updates the existing entry instead of adding a duplicate.
"""
import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEDGER = ROOT / "docs" / "cost-avoidance-ledger.json"
DEFAULT_SUMMARY = ROOT / "docs" / "cost-avoidance-summary.md"
LEDGER_VERSION = 1
MONTHS_PER_YEAR = 12

PR_NUMBER_RE = re.compile(r"^[1-9][0-9]*$")
RUN_ID_RE = re.compile(r"^[1-9][0-9]*$")
GIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def validate_pr_number(value, *, allow_seed=False):
    text = str(value).strip()
    if allow_seed and text.startswith("lab-seed-"):
        return text
    if not PR_NUMBER_RE.match(text):
        raise ValueError(f"Invalid PR number {value!r}: expected a positive integer (e.g. 42)")
    return text


def validate_git_sha(value, label):
    if value is None or not GIT_SHA_RE.match(str(value).strip()):
        raise ValueError(
            f"Invalid {label} {value!r}: expected 7 to 40 hexadecimal characters"
        )
    return str(value).strip().lower()


def validate_run_id(value, label):
    text = str(value).strip()
    if not RUN_ID_RE.match(text):
        raise ValueError(
            f"Invalid {label} {value!r}: expected a positive integer GitHub Actions run ID"
        )
    return text


def validate_iso_date(value):
    if value is None:
        return date.today().isoformat()
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError as exc:
        raise ValueError(f"Invalid date {value!r}: expected YYYY-MM-DD") from exc


def make_entry(pr, resource, baseline, revised, reason, recorded=None, **extra):
    is_illustrative = bool(extra.get("illustrative"))
    pr_str = validate_pr_number(pr, allow_seed=is_illustrative)
    if not str(resource or "").strip():
        raise ValueError("Resource name cannot be empty")
    if not str(reason or "").strip():
        raise ValueError("Reason cannot be empty")
    if baseline < 0 or revised < 0:
        raise ValueError("Monthly costs cannot be negative")
    avoided = round(baseline - revised, 2)
    if avoided <= 0:
        raise ValueError(
            f"No cost avoided for {resource}: baseline ${baseline:.2f} is not above revised ${revised:.2f}"
        )
    if "blocked_sha" in extra and extra["blocked_sha"] is not None:
        extra["blocked_sha"] = validate_git_sha(extra["blocked_sha"], "blocked_sha")
    if "revised_sha" in extra and extra["revised_sha"] is not None:
        extra["revised_sha"] = validate_git_sha(extra["revised_sha"], "revised_sha")
    if "blocked_run_id" in extra and extra["blocked_run_id"] is not None:
        extra["blocked_run_id"] = validate_run_id(extra["blocked_run_id"], "blocked_run_id")
    if "revised_run_id" in extra and extra["revised_run_id"] is not None:
        extra["revised_run_id"] = validate_run_id(extra["revised_run_id"], "revised_run_id")

    entry = {
        "pr": pr_str,
        "resource": resource,
        "baseline_monthly": round(baseline, 2),
        "revised_monthly": round(revised, 2),
        "avoided_monthly": avoided,
        "avoided_annual": round(avoided * MONTHS_PER_YEAR, 2),
        "reason": reason,
        "recorded": validate_iso_date(recorded),
    }
    entry.update(extra)
    return entry


def load_eval(path, label):
    """Load a pr-diff-eval.json artifact and check it can back a cost avoidance claim."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("resource_changes"), list):
        raise ValueError(f"{label} eval {path} has no 'resource_changes' list")
    if data.get("has_baseline") is not True:
        raise ValueError(f"{label} eval {path} has no baseline (has_baseline is not true)")
    if data.get("currency") in (None, "MIXED"):
        raise ValueError(f"{label} eval {path} has unusable currency {data.get('currency')!r}")
    return data


def entries_from_evals(pr, blocked_path, revised_path, reason, recorded=None, **extra):
    """Compare the blocked and revised evals. Returns (entries, skipped).

    skipped is a list of (project, resource, reason) for resources that cannot be claimed.
    The avoided amount is floored at the pre-change baseline: only spend above what already
    existed counts as avoided.
    """
    validate_pr_number(pr)
    if "blocked_sha" in extra and extra["blocked_sha"] is not None:
        extra["blocked_sha"] = validate_git_sha(extra["blocked_sha"], "blocked_sha")
    if "revised_sha" in extra and extra["revised_sha"] is not None:
        extra["revised_sha"] = validate_git_sha(extra["revised_sha"], "revised_sha")
    if "blocked_run_id" in extra and extra["blocked_run_id"] is not None:
        extra["blocked_run_id"] = validate_run_id(extra["blocked_run_id"], "blocked_run_id")
    if "revised_run_id" in extra and extra["revised_run_id"] is not None:
        extra["revised_run_id"] = validate_run_id(extra["revised_run_id"], "revised_run_id")

    blocked = load_eval(blocked_path, "blocked")
    revised = load_eval(revised_path, "revised")
    if blocked["currency"] != revised["currency"]:
        raise ValueError(f"Currency mismatch: blocked {blocked['currency']} vs revised {revised['currency']}")
    if blocked.get("baseline_monthly") != revised.get("baseline_monthly"):
        raise ValueError(
            f"Baseline mismatch: blocked {blocked.get('baseline_monthly')} vs revised "
            f"{revised.get('baseline_monthly')}; evals are not of the same base"
        )
    rev_by_key = {(r["project"], r["resource"]): r for r in revised["resource_changes"]}
    blocked_keys = {(c["project"], c["resource"]) for c in blocked["resource_changes"]}
    entries, skipped = [], []
    for c in blocked["resource_changes"]:
        key = (c["project"], c["resource"])
        status = c.get("estimate_status")
        if status == "complete" and c["delta_monthly"] <= 0:
            continue
        if status != "complete":
            skipped.append((*key, f"blocked_{status}"))
            continue
        r = rev_by_key.get(key)
        if r is None:
            revised_cost = c["baseline_monthly"]  # reverted to baseline
        elif r.get("estimate_status") != "complete":
            skipped.append((*key, f"revised_{r.get('estimate_status')}"))
            continue
        elif r["baseline_monthly"] != c["baseline_monthly"]:
            skipped.append((*key, "baseline_mismatch"))
            continue
        else:
            revised_cost = r["proposed_monthly"]
        effective = max(revised_cost, c["baseline_monthly"])
        if c["proposed_monthly"] - effective <= 0:
            skipped.append((*key, "no_reduction"))
            continue
        entries.append(make_entry(
            pr, c["resource"], c["proposed_monthly"], effective, reason, recorded,
            project=c["project"], source="pr_diff_eval",
            pre_change_monthly=c["baseline_monthly"],
            below_baseline_excluded=round(max(0.0, c["baseline_monthly"] - revised_cost), 2),
            **extra))
    for r in revised["resource_changes"]:
        key = (r["project"], r["resource"])
        if key not in blocked_keys and r.get("estimate_status") != "complete":
            skipped.append((*key, f"revised_{r.get('estimate_status')}"))
    return entries, skipped


def load_ledger(path):
    path = Path(path)
    if not path.exists():
        return {"version": LEDGER_VERSION, "entries": []}
    with open(path, encoding="utf-8") as f:
        ledger = json.load(f)
    if not isinstance(ledger.get("entries"), list):
        raise ValueError(f"{path} is not a cost avoidance ledger (missing 'entries' list)")
    return ledger


def upsert(ledger, entry):
    """Insert the entry, or replace the one with the same (pr, project, resource). Returns 'added'/'updated'."""
    key = (entry["pr"], entry.get("project"), entry["resource"])
    for i, existing in enumerate(ledger["entries"]):
        if (existing["pr"], existing.get("project"), existing["resource"]) == key:
            ledger["entries"][i] = entry
            return "updated"
    ledger["entries"].append(entry)
    return "added"


def totals(ledger):
    """Sums over real entries; entries flagged `illustrative` are reported separately."""
    real = [e for e in ledger["entries"] if not e.get("illustrative")]
    illustrative = [e for e in ledger["entries"] if e.get("illustrative")]
    monthly = round(sum(e["avoided_monthly"] for e in real), 2)
    return {"monthly": monthly, "annual": round(monthly * MONTHS_PER_YEAR, 2), "count": len(real),
            "illustrative_monthly": round(sum(e["avoided_monthly"] for e in illustrative), 2),
            "illustrative_count": len(illustrative)}


HOW_TO_TRIGGER = """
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
"""


def render_summary(ledger):
    t = totals(ledger)
    lines = [
        "# Cost Avoidance Summary",
        "",
        "*Auto-generated from [`cost-avoidance-ledger.json`](cost-avoidance-ledger.json) by "
        "`scripts/record_cost_avoidance.py`. Do not edit by hand.*",
        "",
        "Cost avoidance is spend that was prevented before it reached the cloud bill. It does **not** "
        "appear on the invoice, so it is reported separately from Realised savings in the "
        "[Opportunity Register](opportunity-register.md). Annualised = monthly × 12 "
        "(see [Business Value & Tangible Benefits](business-value-and-tangible-benefits.md), Section 3).",
        "",
        f"**Total avoided: `${t['monthly']:,.2f}/mo` (`${t['annual']:,.2f}/yr`) across {t['count']} "
        f"recorded change{'s' if t['count'] != 1 else ''}.**",
        "",
        f"Illustrative seed entries (excluded from the total above): "
        f"`${t['illustrative_monthly']:,.2f}/mo` across {t['illustrative_count']}.",
        "",
        "| PR | Resource | Baseline ($/mo) | Revised ($/mo) | Avoided ($/mo) | Avoided ($/yr) | Reason | Recorded |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |",
    ]
    def proj(e):
        return f" (`{e['project']}`)" if e.get("project") else ""

    for e in ledger["entries"]:
        note = " *(illustrative seed)*" if e.get("illustrative") else ""
        lines.append(
            f"| `{e['pr']}` | `{e['resource']}`{proj(e)} | ${e['baseline_monthly']:,.2f} | "
            f"${e['revised_monthly']:,.2f} | **${e['avoided_monthly']:,.2f}** | "
            f"${e['avoided_annual']:,.2f} | {e['reason'].replace('|', '/')}{note} | {e['recorded']} |"
        )
    if not ledger["entries"]:
        lines.append("| | | | | | | No entries recorded yet. | |")
    return "\n".join(lines) + HOW_TO_TRIGGER


def save(ledger, ledger_path, summary_path):
    Path(ledger_path).write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    Path(summary_path).write_text(render_summary(ledger), encoding="utf-8")


def build_parser():
    p = argparse.ArgumentParser(description="Record cost avoidance from a blocked or revised PR.")
    p.add_argument("--pr", required=True, help="Pull request number (positive integer)")
    p.add_argument("--resource", help="Resource name (manual entry)")
    p.add_argument("--baseline-monthly", type=float, help="Blocked monthly estimate in USD")
    p.add_argument("--revised-monthly", type=float, help="Revised monthly estimate in USD")
    p.add_argument("--blocked-eval", type=Path, help="pr-diff-eval.json of the blocked change")
    p.add_argument("--revised-eval", type=Path, help="pr-diff-eval.json of the revised change")
    p.add_argument("--blocked-sha", help="Commit SHA of the blocked change (7-40 hex chars)")
    p.add_argument("--revised-sha", help="Commit SHA of the revised change (7-40 hex chars)")
    p.add_argument("--blocked-run-id", help="GitHub Actions run ID for the blocked eval")
    p.add_argument("--revised-run-id", help="GitHub Actions run ID for the revised eval")
    p.add_argument("--approved-by", help="Who approved the avoidance claim")
    p.add_argument("--reason", required=True, help="Why the spend was avoided")
    p.add_argument("--date", help="Recorded date, YYYY-MM-DD (default: today)")
    p.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    p.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY)
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    manual = args.resource is not None
    artifacts = args.blocked_eval is not None or args.revised_eval is not None
    if manual == artifacts:
        parser.error("use either --resource with --baseline-monthly/--revised-monthly, "
                     "or --blocked-eval with --revised-eval")
    if manual and (args.baseline_monthly is None or args.revised_monthly is None):
        parser.error("--resource requires --baseline-monthly and --revised-monthly")
    if manual and (args.blocked_run_id or args.revised_run_id):
        parser.error("--blocked-run-id/--revised-run-id cannot be used in manual mode")
    if artifacts:
        missing = [f for f, v in (("--blocked-eval", args.blocked_eval), ("--revised-eval", args.revised_eval),
                                  ("--blocked-sha", args.blocked_sha), ("--revised-sha", args.revised_sha),
                                  ("--approved-by", args.approved_by)) if not v]
        if missing:
            parser.error("artifact mode requires " + ", ".join(missing))
        if bool(args.blocked_run_id) != bool(args.revised_run_id):
            parser.error("--blocked-run-id and --revised-run-id must be provided together")
    try:
        skipped = []
        if manual:
            entries = [make_entry(args.pr, args.resource, args.baseline_monthly,
                                  args.revised_monthly, args.reason, args.date, source="manual")]
        else:
            extra = {
                "blocked_sha": args.blocked_sha,
                "revised_sha": args.revised_sha,
                "approved_by": args.approved_by,
            }
            if args.blocked_run_id:
                extra["blocked_run_id"] = args.blocked_run_id
                extra["revised_run_id"] = args.revised_run_id
            entries, skipped = entries_from_evals(
                args.pr, args.blocked_eval, args.revised_eval, args.reason, args.date, **extra
            )
        for project, resource, why in skipped:
            print(f"[skipped] {project}/{resource}: {why}")
        if not entries:
            print("No cost reduction between baseline and revised estimates; nothing recorded.")
            return 0
        ledger = load_ledger(args.ledger)
        for entry in entries:
            print(f"[{upsert(ledger, entry)}] PR {entry['pr']} {entry['project'] + '/' if entry.get('project') else ''}{entry['resource']}: "
                  f"avoided ${entry['avoided_monthly']:.2f}/mo (${entry['avoided_annual']:.2f}/yr)")
        save(ledger, args.ledger, args.summary)
    except (ValueError, KeyError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    t = totals(ledger)
    print(f"Ledger total: ${t['monthly']:.2f}/mo (${t['annual']:.2f}/yr), {t['count']} entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
