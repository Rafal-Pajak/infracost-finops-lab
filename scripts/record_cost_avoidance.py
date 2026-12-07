#!/usr/bin/env python3
"""Record cost avoidance (spend prevented by a shift-left gate). Standard library only.

A PR that was blocked or redesigned by a guardrail has a baseline (blocked) monthly estimate and
a revised one. The difference is cost avoidance. It is tracked in a ledger separate from realised
savings, because it never appears on the invoice.

Usage:
    # Manual entry
    python3 scripts/record_cost_avoidance.py --pr 42 --resource aws_nat_gateway.main \
        --baseline-monthly 140 --revised-monthly 60 --reason "Redesigned below $80/mo limit"

    # From Infracost JSON breakdowns (revised file is optional: resources missing from it
    # count as removed, revised = 0)
    python3 scripts/record_cost_avoidance.py --pr 42 --baseline-json blocked.json \
        --revised-json revised.json --reason "Blocked by OPA guardrail"

Re-recording the same (pr, resource) updates the existing entry instead of adding a duplicate.
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEDGER = ROOT / "docs" / "cost-avoidance-ledger.json"
DEFAULT_SUMMARY = ROOT / "docs" / "cost-avoidance-summary.md"
LEDGER_VERSION = 1
MONTHS_PER_YEAR = 12


def _cost(value):
    """Return a float for an Infracost cost value, or None when it is missing or not numeric."""
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def parse_infracost_json(path):
    """Return {resource name: monthly cost} from an Infracost JSON breakdown.

    Reads `projects[].breakdown.resources[]` (CLI breakdown output), falling back to
    `projects[].resources[]`. Subresources are not summed separately: Infracost already rolls
    their cost into the parent's `monthlyCost`. Resources without a cost are skipped.
    """
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    costs = {}
    for project in data.get("projects", []):
        resources = (project.get("breakdown") or {}).get("resources") or project.get("resources") or []
        for res in resources:
            name = res.get("name")
            cost = _cost(res.get("monthlyCost", res.get("monthly_cost")))
            if name and cost is not None:
                costs[name] = costs.get(name, 0.0) + cost
    return costs


def make_entry(pr, resource, baseline, revised, reason, recorded=None, **extra):
    if baseline < 0 or revised < 0:
        raise ValueError("Monthly costs cannot be negative")
    avoided = round(baseline - revised, 2)
    if avoided <= 0:
        raise ValueError(
            f"No cost avoided for {resource}: baseline ${baseline:.2f} is not above revised ${revised:.2f}"
        )
    entry = {
        "pr": str(pr),
        "resource": resource,
        "baseline_monthly": round(baseline, 2),
        "revised_monthly": round(revised, 2),
        "avoided_monthly": avoided,
        "avoided_annual": round(avoided * MONTHS_PER_YEAR, 2),
        "reason": reason,
        "recorded": recorded or date.today().isoformat(),
    }
    entry.update(extra)
    return entry


def entries_from_json(pr, baseline_json, revised_json, reason, recorded=None):
    """Build entries for every resource whose cost fell between the two breakdowns."""
    baseline = parse_infracost_json(baseline_json)
    revised = parse_infracost_json(revised_json) if revised_json else {}
    return [
        make_entry(pr, name, cost, revised.get(name, 0.0), reason, recorded)
        for name, cost in sorted(baseline.items())
        if cost - revised.get(name, 0.0) > 0
    ]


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
    """Insert the entry, or replace the one with the same (pr, resource). Returns 'added'/'updated'."""
    for i, existing in enumerate(ledger["entries"]):
        if existing["pr"] == entry["pr"] and existing["resource"] == entry["resource"]:
            ledger["entries"][i] = entry
            return "updated"
    ledger["entries"].append(entry)
    return "added"


def totals(ledger):
    monthly = round(sum(e["avoided_monthly"] for e in ledger["entries"]), 2)
    return {"monthly": monthly, "annual": round(monthly * MONTHS_PER_YEAR, 2),
            "count": len(ledger["entries"])}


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
        "| PR | Resource | Baseline ($/mo) | Revised ($/mo) | Avoided ($/mo) | Avoided ($/yr) | Reason | Recorded |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |",
    ]
    for e in ledger["entries"]:
        note = " *(illustrative seed)*" if e.get("illustrative") else ""
        lines.append(
            f"| `{e['pr']}` | `{e['resource']}` | ${e['baseline_monthly']:,.2f} | "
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
    p.add_argument("--pr", required=True, help="Pull request number or identifier")
    p.add_argument("--resource", help="Resource name (manual entry)")
    p.add_argument("--baseline-monthly", type=float, help="Blocked monthly estimate in USD")
    p.add_argument("--revised-monthly", type=float, help="Revised monthly estimate in USD")
    p.add_argument("--baseline-json", type=Path, help="Infracost JSON of the blocked change")
    p.add_argument("--revised-json", type=Path, help="Infracost JSON of the revised change")
    p.add_argument("--reason", required=True, help="Why the spend was avoided")
    p.add_argument("--date", help="Recorded date, YYYY-MM-DD (default: today)")
    p.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER)
    p.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY)
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    manual = args.resource is not None
    if manual == (args.baseline_json is not None):
        parser.error("use either --resource with --baseline-monthly/--revised-monthly, or --baseline-json")
    if manual and (args.baseline_monthly is None or args.revised_monthly is None):
        parser.error("--resource requires --baseline-monthly and --revised-monthly")
    try:
        if manual:
            entries = [make_entry(args.pr, args.resource, args.baseline_monthly,
                                  args.revised_monthly, args.reason, args.date)]
        else:
            entries = entries_from_json(args.pr, args.baseline_json, args.revised_json,
                                        args.reason, args.date)
        if not entries:
            print("No cost reduction between baseline and revised estimates; nothing recorded.")
            return 0
        ledger = load_ledger(args.ledger)
        for entry in entries:
            print(f"[{upsert(ledger, entry)}] PR {entry['pr']} {entry['resource']}: "
                  f"avoided ${entry['avoided_monthly']:.2f}/mo (${entry['avoided_annual']:.2f}/yr)")
        save(ledger, args.ledger, args.summary)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    t = totals(ledger)
    print(f"Ledger total: ${t['monthly']:.2f}/mo (${t['annual']:.2f}/yr), {t['count']} entries")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
