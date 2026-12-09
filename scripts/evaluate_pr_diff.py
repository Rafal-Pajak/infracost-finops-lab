#!/usr/bin/env python3
"""Evaluate Infracost baseline vs. proposed breakdown diff for PR FinOps gate (stdlib only)."""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finops_core import SchemaValidationError, analyze_infracost_json  # noqa: E402

APPROVAL_LABEL = "finops-approved-delta"
APPROVED_DELTA_ENV = "FINOPS_APPROVED_DELTA"
_TRUTHY = frozenset({"1", "true", "yes", "y", "on"})
_FALSY = frozenset({"", "0", "false", "no", "n", "off"})


def _truthy(value):
    """Parse an env-style boolean; unknown values are not an approval (fail closed)."""
    text = str(value).strip().lower()
    if text in _TRUTHY:
        return True
    if text not in _FALSY:
        print(f"warning: ignoring unrecognised boolean value {value!r}", file=sys.stderr)
    return False


def _label_names(labels):
    names = []
    for label in labels if isinstance(labels, list) else []:
        if isinstance(label, str):
            names.append(label)
        elif isinstance(label, dict) and isinstance(label.get("name"), str):
            names.append(label["name"])
    return names


def pr_metadata_has_approval(metadata_path, label=APPROVAL_LABEL):
    """True if PR metadata JSON (GitHub event payload or {"labels": [...]}) carries the approval label."""
    try:
        data = json.loads(Path(metadata_path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SchemaValidationError(f"Malformed PR metadata JSON in '{metadata_path}': {exc}") from exc
    if not isinstance(data, dict):
        return False
    pr = data.get("pull_request")
    labels = pr.get("labels") if isinstance(pr, dict) else data.get("labels")
    return label in _label_names(labels)


def resolve_approved_delta(flag=False, env=None, metadata_path=None):
    """Delta is approved by --approved-delta, FINOPS_APPROVED_DELTA, or the PR approval label."""
    env = os.environ if env is None else env
    if flag or _truthy(env.get(APPROVED_DELTA_ENV, "")):
        return True
    return bool(metadata_path) and pr_metadata_has_approval(metadata_path)


def _load_baseline(path):
    """Return analysis for the baseline, or None when it is missing, empty, or has no projects."""
    path = Path(path)
    if not path.is_file() or not path.read_text(encoding="utf-8").strip():
        return None
    analysis = analyze_infracost_json(path)
    return analysis if analysis.project_count > 0 else None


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


_STATUS_RANK = {"complete": 0, "usage_unestimated": 1, "incomplete": 2}


def _merge_status(*statuses):
    """Worst status wins across baseline/proposed; a missing status counts as complete."""
    found = [s for s in statuses if s]
    return max(found, key=_STATUS_RANK.__getitem__) if found else "complete"


def evaluate_diff(baseline_path, proposed_path, *, approved_delta=False, incomplete_resources=0):
    """Compare baseline and proposed Infracost JSON files and build OPA evaluation payload."""
    baseline = _load_baseline(baseline_path)
    proposed = analyze_infracost_json(proposed_path)
    has_baseline = baseline is not None
    base_records = baseline.records if has_baseline else []
    prop_records = proposed.records
    incomplete_baseline = baseline.incomplete_resources if has_baseline else 0
    incomplete_total = max(proposed.incomplete_resources, incomplete_baseline, int(incomplete_resources))

    base_total, base_proj, base_res, base_curr = _aggregate_records(base_records)
    prop_total, prop_proj, prop_res, prop_curr = _aggregate_records(prop_records)

    all_currencies = sorted(base_curr | prop_curr)
    currency = all_currencies[0] if len(all_currencies) == 1 else "MIXED"

    delta_cents = prop_total - base_total
    delta_pct = None if (not has_baseline or base_total == 0) else round((delta_cents / base_total) * 100.0, 2)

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

    base_status = baseline.resource_status if has_baseline else {}
    prop_status = proposed.resource_status
    all_keys = sorted(set(base_res) | set(prop_res) | {
        k for k, v in {**base_status, **prop_status}.items()
        if _merge_status(base_status.get(k), prop_status.get(k)) != "complete"
    })
    resource_changes = []
    for proj, res_id in all_keys:
        b = base_res.get((proj, res_id), 0)
        p = prop_res.get((proj, res_id), 0)
        status = _merge_status(base_status.get((proj, res_id)), prop_status.get((proj, res_id)))
        if b == p and status == "complete":
            continue
        in_base, in_prop = (proj, res_id) in base_status, (proj, res_id) in prop_status
        if b == p == 0:  # unpriced resource: classify by presence
            change_type = "removed" if in_base and not in_prop else "added" if in_prop and not in_base else "modified"
        elif b == 0:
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
            "estimate_status": status,
        })

    return {
        "currency": currency,
        "currencies_detected": all_currencies,
        "baseline_monthly": round(base_total / 100.0, 2),
        "proposed_monthly": round(prop_total / 100.0, 2),
        "delta_monthly": round(delta_cents / 100.0, 2),
        "delta_annual": round((delta_cents * 12) / 100.0, 2),
        "delta_pct": delta_pct,
        "has_baseline": has_baseline,
        "approved_delta": bool(approved_delta),
        "incomplete_resources": incomplete_total,
        "incomplete_detail": {
            "baseline": incomplete_baseline,
            "proposed": proposed.incomplete_resources,
            "manual": int(incomplete_resources),
        },
        "projects": project_diffs,
        "resource_changes": resource_changes,
    }


def render_markdown(diff):
    pct_str = "n/a" if diff["delta_pct"] is None else f"{diff['delta_pct']:+.2f}%"
    if diff["has_baseline"]:
        baseline_str = f"`${diff['baseline_monthly']:,.2f}/mo`"
    else:
        baseline_str = "**no baseline** (delta = full proposed cost)"
    lines = [
        "## PR FinOps Cost Diff Summary",
        "",
        "| Metric | Value |",
        "| :--- | ---: |",
        f"| **Currency** | `{diff['currency']}` |",
        f"| **Baseline Monthly Cost** | {baseline_str} |",
        f"| **Proposed Monthly Cost** | `${diff['proposed_monthly']:,.2f}/mo` |",
        f"| **Monthly Delta (PR Impact)** | **`{diff['delta_monthly']:+,.2f} USD/mo`** ({pct_str}) |",
        f"| **Annualised Delta (12 mo)** | `{diff['delta_annual']:+,.2f} USD/yr` |",
        f"| **Incomplete Estimates** | `{diff['incomplete_resources']}` |",
        f"| **Delta Approved** | `{'yes' if diff['approved_delta'] else 'no'}` |",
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
    p.add_argument(
        "--approved-delta", action="store_true",
        help=f"Mark PR delta as explicitly approved (also: env {APPROVED_DELTA_ENV}=true)",
    )
    p.add_argument(
        "--pr-metadata-json", type=Path,
        help=f"PR metadata / GitHub event JSON; label '{APPROVAL_LABEL}' approves the delta",
    )
    p.add_argument(
        "--incomplete-resources", type=int, default=0,
        help="Manual floor for incomplete resources (detected counts are used when higher)",
    )
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        approved = resolve_approved_delta(args.approved_delta, metadata_path=args.pr_metadata_json)
        diff = evaluate_diff(
            args.baseline_json,
            args.proposed_json,
            approved_delta=approved,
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
