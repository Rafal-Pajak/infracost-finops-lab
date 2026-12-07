#!/usr/bin/env python3
"""FOCUS 6-month showback & trend report (Python standard library only).

Usage:
    python3 showback_report.py [--csv PATH] [--output PATH]
"""
import argparse
import csv
from collections import defaultdict
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CSV_PATH = BASE_DIR / "sample-focus-export-6m.csv"
DEFAULT_MD_PATH = BASE_DIR / "showback-summary.md"

NETWORK_SERVICE = "Virtual Network"
NON_SITE_IDS = frozenset({"", "SHARED"})  # Shared-pool / unallocated rows, never a site
SPIKE_THRESHOLD = 0.20      # MoM increase above +20%  -> SPIKE / ANOMALY
SAVINGS_THRESHOLD = 0.20    # MoM decrease below -20%  -> OPTIMIZATION / SAVINGS
GRANULAR_SPIKE_THRESHOLD = 0.25  # Site / resource MoM increase above +25% ...
GRANULAR_MIN_DELTA = 15.00       # ... and above this absolute $ increase -> granular alert
Y_AXIS_STEP = 50            # Mermaid Y-axis upper bound is rounded to this step

LABEL_SPIKE = "SPIKE / ANOMALY"
LABEL_SAVINGS = "OPTIMIZATION / SAVINGS"
LABEL_NORMAL = "NORMAL"

LEVEL_SITE = "Site"
LEVEL_RESOURCE = "Resource"


def parse_rows(csv_path):
    """Return new, typed record dicts for Usage rows. CSV row dicts are never modified."""
    records = []
    with open(csv_path, mode="r", encoding="utf-8", newline="") as f:
        for raw in csv.DictReader(f):
            if raw.get("ChargeCategory", "Usage") != "Usage":
                continue
            records.append({
                "month": raw["BillingPeriodStart"][:7],
                "site": raw["x_SiteID"].strip(),
                "service": raw["ServiceName"],
                "resource": raw["ResourceId"].strip(),
                "effective": float(raw["EffectiveCost"]),
                "billed": float(raw["BilledCost"]),
            })
    return records


def is_site(site_id):
    return site_id.upper() not in NON_SITE_IDS


def allocate_shared_pool(site_net, sites, pool, site_direct=None):
    """Split `pool` across `sites`. The shares sum to exactly `pool` (to the cent).

    Weight basis, in order of preference:
      1. Virtual Network cost per site (`site_net`),
      2. direct cost per site (`site_direct`), if no site has network cost,
      3. an equal split, if neither basis has any cost.
    Cents are distributed with the largest-remainder method, so no money is lost to rounding.
    """
    sites = list(sites)
    if not sites:
        if round(pool, 2) > 0:
            raise ValueError("Shared pool has cost but there are no sites to allocate it to")
        return {}

    weights = [site_net.get(s, 0.0) for s in sites]
    if sum(weights) <= 0 and site_direct is not None:
        weights = [site_direct.get(s, 0.0) for s in sites]
    if sum(weights) <= 0:
        weights = [1.0] * len(sites)

    total_weight = sum(weights)
    cents = round(pool * 100)
    raw = [cents * w / total_weight for w in weights]
    shares = [int(x) for x in raw]
    leftover = cents - sum(shares)
    by_fraction = sorted(range(len(sites)), key=lambda i: raw[i] - shares[i], reverse=True)
    for i in by_fraction[:leftover]:
        shares[i] += 1
    return {s: shares[i] / 100 for i, s in enumerate(sites)}


def classify_mom(prev_total, cur_total):
    """Return (pct_change, label). pct is None when there is no baseline."""
    if prev_total <= 0:
        return None, LABEL_NORMAL
    pct = round((cur_total - prev_total) / prev_total, 6)
    if pct > SPIKE_THRESHOLD:
        return pct, LABEL_SPIKE
    if pct < -SAVINGS_THRESHOLD:
        return pct, LABEL_SAVINGS
    return pct, LABEL_NORMAL


def classify_granular(prev_total, cur_total,
                      pct_threshold=GRANULAR_SPIKE_THRESHOLD, min_delta=GRANULAR_MIN_DELTA):
    """Return (pct_change, delta, is_alert) for one site or resource line.

    An alert needs BOTH a relative jump above `pct_threshold` AND an absolute increase above
    `min_delta`, so tiny lines doubling in cost do not raise noise. No baseline -> no alert.
    """
    if prev_total <= 0:
        return None, round(cur_total - prev_total, 2), False
    delta = round(cur_total - prev_total, 2)
    pct = round((cur_total - prev_total) / prev_total, 6)
    return pct, delta, pct > pct_threshold and delta > min_delta


def detect_granular_alerts(months, site_totals, resource_totals, account_labels):
    """Scan every month-over-month transition for site-level and resource-level spikes.

    `site_totals[month][site]` and `resource_totals[month][(site, service, resource)]` hold
    effective cost. `account_labels[month]` is the account-wide classification, reported so a
    reader can see which alerts were hidden by a NORMAL account total.
    """
    alerts = []
    for prev, cur in zip(months, months[1:]):
        for level, data in ((LEVEL_SITE, site_totals), (LEVEL_RESOURCE, resource_totals)):
            for key in sorted(set(data[prev]) & set(data[cur])):
                pct, delta, is_alert = classify_granular(data[prev][key], data[cur][key])
                if not is_alert:
                    continue
                if level == LEVEL_SITE:
                    site, name = key, key
                else:
                    site, service, resource = key
                    name = f"{resource} ({service})"
                alerts.append({
                    "month": cur, "prev": prev, "level": level, "site": site, "name": name,
                    "prev_cost": data[prev][key], "cur_cost": data[cur][key],
                    "delta": delta, "pct": pct,
                    "account_label": account_labels.get(cur, LABEL_NORMAL),
                })
    return alerts


def y_axis_upper_bound(max_value, step=Y_AXIS_STEP):
    """Smallest multiple of `step` that is strictly greater than max_value."""
    return (int(max_value // step) + 1) * step


def build_report(csv_path=DEFAULT_CSV_PATH):
    records = parse_rows(csv_path)
    if not records:
        raise ValueError(f"No Usage rows found in {csv_path}")

    totals = defaultdict(float)
    billed = defaultdict(float)
    shared = defaultdict(float)  # Non-site rows (SHARED / empty x_SiteID) = the shared pool
    site_direct = defaultdict(lambda: defaultdict(float))
    site_net = defaultdict(lambda: defaultdict(float))
    resource_cost = defaultdict(lambda: defaultdict(float))
    sites = set()
    for r in records:
        m = r["month"]
        totals[m] += r["effective"]
        billed[m] += r["billed"]
        resource_cost[m][(r["site"], r["service"], r["resource"])] += r["effective"]
        if not is_site(r["site"]):
            shared[m] += r["effective"]
            continue
        sites.add(r["site"])
        site_direct[m][r["site"]] += r["effective"]
        if r["service"] == NETWORK_SERVICE:
            site_net[m][r["site"]] += r["effective"]

    months = sorted(totals)
    latest = months[-1]
    sites = sorted(sites)
    latest_direct = {s: site_direct[latest].get(s, 0.0) for s in sites}
    latest_shared = allocate_shared_pool(
        site_net[latest], sites, shared[latest], site_direct=site_direct[latest]
    )
    table_total = round(sum(latest_direct.values()) + sum(latest_shared.values()), 2)
    trend_total = round(totals[latest], 2)

    mom = []
    for prev, cur in zip(months, months[1:]):
        pct, label = classify_mom(totals[prev], totals[cur])
        mom.append({
            "month": cur,
            "prev": prev,
            "pct": pct,
            "label": label,
            "amortized": billed[cur] - totals[cur],
        })

    granular_alerts = detect_granular_alerts(
        months,
        {m: dict(site_direct[m]) for m in months},
        {m: dict(resource_cost[m]) for m in months},
        {e["month"]: e["label"] for e in mom},
    )

    max_total = max(totals.values())
    return {
        "granular_alerts": granular_alerts,
        "source": Path(csv_path).name,
        "months": months,
        "totals": dict(totals),
        "latest": latest,
        "sites": sites,
        "latest_direct": latest_direct,
        "latest_shared": latest_shared,
        "shared_pool": shared[latest],
        "table_total": table_total,
        "trend_total": trend_total,
        "reconciled": table_total == trend_total,
        "mom": mom,
        "mom_by_month": {e["month"]: e for e in mom},
        "max_total": max_total,
        "y_max": y_axis_upper_bound(max_total),
    }


def month_note(entry):
    if entry is None:  # First month has no baseline
        return ""
    pct = entry["pct"]
    pct_txt = "n/a" if pct is None else f"{pct * 100:+.1f}%"
    tag = {LABEL_SPIKE: "[!] ", LABEL_SAVINGS: "[OK] "}.get(entry["label"], "")
    note = f"  {tag}{entry['label']} ({pct_txt} MoM)"
    if entry["amortized"] > 0.005:
        note += f" | amortized -${entry['amortized']:.2f}"
    return note


def reconciliation_line(report):
    status = "OK" if report["reconciled"] else "MISMATCH"
    return (
        f"Reconciliation [{status}]: allocated total ${report['table_total']:.2f} "
        f"= {report['latest']} trend total ${report['trend_total']:.2f} "
        f"(shared pool ${report['shared_pool']:.2f} from non-site rows)"
    )


def print_terminal(report):
    max_total = report["max_total"] or 1.0
    print("\n=== 6-MONTH FOCUS EFFECTIVE COST TREND (ASCII) ===")
    for m in report["months"]:
        val = report["totals"][m]
        bar = "█" * int((val / max_total) * 32)
        print(f"  {m} | {bar:<32} ${val:>6.2f}{month_note(report['mom_by_month'].get(m))}")

    latest = report["latest"]
    print(f"\n=== {latest} SHOWBACK & SHARED NETWORK ALLOCATION (EFFECTIVE COST) ===")
    print(f"{'Site ID':<14} {'Direct ($)':>12} {'Shared Net ($)':>16} {'Total ($)':>12}")
    print("-" * 58)
    for s in report["sites"]:
        d = report["latest_direct"][s]
        sh = report["latest_shared"][s]
        print(f"{s:<14} {d:>12.2f} {sh:>16.2f} {d + sh:>12.2f}")
    print(reconciliation_line(report))

    print("\n=== GRANULAR SITE & RESOURCE ALERTS ===")
    if not report["granular_alerts"]:
        print("  none")
    for a in report["granular_alerts"]:
        print(f"  [!] {a['month']} {a['level']:<8} {a['name']}: ${a['prev_cost']:.2f} -> "
              f"${a['cur_cost']:.2f} (+${a['delta']:.2f}, {a['pct'] * 100:+.1f}%) "
              f"| account-wide {a['account_label']}")


def render_markdown(report):
    months = report["months"]
    months_str = ", ".join(f'"{m}"' for m in months)
    values_str = ", ".join(f"{report['totals'][m]:.2f}" for m in months)
    latest = report["latest"]

    lines = [
        "# FOCUS 6-Month Showback & Trend Summary",
        "",
        f"*Auto-generated from `{report['source']}` (`EffectiveCost`, `ChargeCategory=Usage`) by `showback_report.py`.*",
        "",
        "```mermaid",
        "xychart-beta",
        '    title "6-Month Cloud Effective Cost Trend (USD)"',
        f"    x-axis [{months_str}]",
        f'    y-axis "Effective Cost (USD)" 0 --> {report["y_max"]}',
        f"    bar [{values_str}]",
        f"    line [{values_str}]",
        "```",
        "",
        "## Month-over-Month Anomalies",
        "",
        "| Month | Prior Month | MoM Change | Classification |",
        "| :--- | :--- | ---: | :--- |",
    ]
    for e in report["mom"]:
        pct_txt = "n/a" if e["pct"] is None else f"{e['pct'] * 100:+.1f}%"
        lines.append(f"| `{e['month']}` | `{e['prev']}` | {pct_txt} | **{e['label']}** |")

    lines += [
        "",
        "## Granular Site & Resource Alerts",
        "",
        f"*Flags any site or resource line rising more than {GRANULAR_SPIKE_THRESHOLD * 100:.0f}% "
        f"MoM with an increase above ${GRANULAR_MIN_DELTA:.2f}, even when the account-wide total "
        f"stays within ±{SPIKE_THRESHOLD * 100:.0f}%.*",
        "",
    ]
    if report["granular_alerts"]:
        lines += [
            "| Month | Level | Site | Site / Resource | Prior ($) | Current ($) | Delta ($) | MoM Change | Account-wide Class |",
            "| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |",
        ]
        for a in report["granular_alerts"]:
            lines.append(
                f"| `{a['month']}` | {a['level']} | `{a['site']}` | `{a['name']}` | "
                f"${a['prev_cost']:.2f} | ${a['cur_cost']:.2f} | +${a['delta']:.2f} | "
                f"{a['pct'] * 100:+.1f}% | {a['account_label']} |"
            )
    else:
        lines.append("No granular site or resource alerts in this period.")
    lines += [
        "",
        f"## Latest Period ({latest}) Showback Allocation",
        "",
        "| Site ID | Direct Effective Cost ($) | Shared Network Pool ($) | Total Allocated ($) |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for s in report["sites"]:
        d = report["latest_direct"][s]
        sh = report["latest_shared"][s]
        lines.append(f"| `{s}` | ${d:.2f} | ${sh:.2f} | **${d + sh:.2f}** |")
    lines += ["", f"*{reconciliation_line(report)}.*"]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="FOCUS 6-month showback & trend report.")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV_PATH, help="FOCUS CSV export")
    parser.add_argument("--output", type=Path, default=DEFAULT_MD_PATH, help="Markdown report path")
    args = parser.parse_args(argv)

    report = build_report(args.csv)
    print_terminal(report)
    args.output.write_text(render_markdown(report), encoding="utf-8")
    print(f"\n[OK] Updated Mermaid Markdown report: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
