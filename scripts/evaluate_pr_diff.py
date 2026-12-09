#!/usr/bin/env python3
"""Evaluate Infracost baseline vs. proposed breakdown diff for PR FinOps gate (stdlib only)."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finops_core import SchemaValidationError, load_infracost_json  # noqa: E402


def _aggregate_records(records):
    """Return (total_cents, by_project_cents, by_resource_cents, currencies)."""
    total = 0
    by_project = {}
    by_resource = {}
    currencies = set()
    for r in records:
        currencies.add(r.currency)
        total += r.effective_cents
        proj = r.project or "default"
        by_project[proj] = by_project.get(proj, 0) + r.effective_cents
        key = (proj, r.resource_id)
        by_resource[key] = by_resource.get(key, 0) + r.effective_cents
    return total, by_project, by_resource, currencies


def evaluate_diff(baseline_path, proposed_path, *, approved_delta=False, incomplete_resources=0):
    """Compare baseline and proposed Infracost JSON files and build OPA evaluation payload."""
    base_records = load_infracost_json(baseline_path)
    prop_records = load_infracost_json(proposed_path)

    base_total, base_proj, base_res, base_curr = _aggregate_records(base_records)
    prop_total, prop_proj, prop_res, prop_curr = _aggregate_records(prop_records)

    all_currencies = sorted(base_curr | prop_curr)
    currency = all_currencies[0] if len(all_currencies) == 1 else "MIXED"

    delta_cents = prop_total - base_total
    delta_pct = None if base_total == 0 else round((delta_cents / base_total) * 100.0, 2)

    all_projects = sorted(set(base_proj) | set(prop_proj))
    project_diffs = []
    for proj in all_projects:
        b = base_proj.get(proj, 0)
        p = prop_proj.get(proj, 0)
        project_diffs.append({
            "project": proj,
            "baseline_monthly": round(b / 100.0, 2),
            "proposed_monthly": round(p / 100.0, 2),
            "delta_monthly": round((p - b) / 100.0, 2),
        })

    all_keys = sorted(set(base_res) | set(prop_res))
    resource_changes = []
    for proj, res_id in all_keys:
        b = base_res.get((proj, res_id), 0)
        p = prop_res.get((proj, res_id), 0)
        if b == p:
            continue
        if b == 0:
            change_type = "added"
        elif p == 0:
            change_type = "removed"
        else:
            change_type = "modified"
        resource_changes.append({
            "project": proj,
            "resource": res_id,
            "change_type": change_type,
            "baseline_monthly": round(b / 100.0, 2),
            "proposed_monthly": round(p / 100.0, 2),
            "delta_monthly": round((p - b) / 100.0, 2),
        })

    return {
        "currency": currency,
        "currencies_detected": all_currencies,
        "baseline_monthly": round(base_total / 100.0, 2),
        "proposed_monthly": round(prop_total / 100.0, 2),
        "delta_monthly": round(delta_cents / 100.0, 2),
        "delta_annual": round((delta_cents * 12) / 100.0, 2),
        "delta_pct": delta_pct,
        "approved_delta": bool(approved_delta),
        "incomplete_resources": int(incomplete_resources),
        "projects": project_diffs,
        "resource_changes": resource_changes,
    }


def render_markdown(diff):
    pct_str = "n/a" if diff["delta_pct"] is None else f"{diff['delta_pct']:+.2f}%"
    lines = [
        "## PR FinOps Cost Diff Summary",
        "",
        "| Metric | Value |",
        "| :--- | ---: |",
        f"| **Currency** | `{diff['currency']}` |",
        f"| **Baseline Monthly Cost** | `${diff['baseline_monthly']:,.2f}/mo` |",
        f"| **Proposed Monthly Cost** | `${diff['proposed_monthly']:,.2f}/mo` |",
        f"| **Monthly Delta (PR Impact)** | **`{diff['delta_monthly']:+,.2f} USD/mo`** ({pct_str}) |",
        f"| **Annualised Delta (12 mo)** | `{diff['delta_annual']:+,.2f} USD/yr` |",
        f"| **Incomplete Estimates** | `{diff['incomplete_resources']}` |",
        "",
        "### Breakdown by Project",
        "",
        "| Project | Baseline ($/mo) | Proposed ($/mo) | Delta ($/mo) |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for p in diff["projects"]:
        lines.append(
            f"| `{p['project']}` | ${p['baseline_monthly']:,.2f} | "
            f"${p['proposed_monthly']:,.2f} | `{p['delta_monthly']:+,.2f}` |"
        )

    lines += ["", "### Changed Resources", ""]
    if diff["resource_changes"]:
        lines += [
            "| Project | Resource | Change | Baseline ($/mo) | Proposed ($/mo) | Delta ($/mo) |",
            "| :--- | :--- | :--- | ---: | ---: | ---: |",
        ]
        for c in diff["resource_changes"]:
            lines.append(
                f"| `{c['project']}` | `{c['resource']}` | `{c['change_type']}` | "
                f"${c['baseline_monthly']:,.2f} | ${c['proposed_monthly']:,.2f} | "
                f"`{c['delta_monthly']:+,.2f}` |"
            )
    else:
        lines.append("No resource-level cost changes detected in this PR.")
    return "\n".join(lines) + "\n"


def build_parser():
    p = argparse.ArgumentParser(description="Compute baseline vs. proposed Infracost PR cost diff.")
    p.add_argument("--baseline-json", type=Path, required=True, help="Baseline Infracost JSON")
    p.add_argument("--proposed-json", type=Path, required=True, help="Proposed Infracost JSON")
    p.add_argument("--output-json", type=Path, required=True, help="Output JSON payload for OPA")
    p.add_argument("--output-md", type=Path, help="Optional Markdown summary output path")
    p.add_argument("--approved-delta", action="store_true", help="Mark PR delta as explicitly approved")
    p.add_argument("--incomplete-resources", type=int, default=0, help="Count of incomplete cost resources")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        diff = evaluate_diff(
            args.baseline_json,
            args.proposed_json,
            approved_delta=args.approved_delta,
            incomplete_resources=args.incomplete_resources,
        )
    except (SchemaValidationError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    args.output_json.write_text(json.dumps(diff, indent=2) + "\n", encoding="utf-8")
    md = render_markdown(diff)
    if args.output_md:
        args.output_md.write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
