import csv
from collections import defaultdict
from pathlib import Path

BASE_DIR = Path(__file__).parent
CSV_PATH = BASE_DIR / "sample-focus-export-6m.csv"
MD_REPORT_PATH = BASE_DIR / "showback-summary.md"
SHARED_NETWORK_POOL = 60.00  # Monthly shared ExpressRoute / Firewall pool ($)

def generate_showback():
    monthly_site_costs = defaultdict(lambda: defaultdict(float))
    monthly_totals = defaultdict(float)
    monthly_billed = defaultdict(float)
    rows = []

    with open(CSV_PATH, mode="r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("ChargeCategory", "Usage") != "Usage":
                continue
            eff_cost = float(row["EffectiveCost"])
            bil_cost = float(row["BilledCost"])
            month = row["BillingPeriodStart"][:7]
            site = row["x_SiteID"]
            row["EffectiveCost"] = eff_cost
            row["BilledCost"] = bil_cost
            row["Month"] = month
            rows.append(row)
            monthly_site_costs[month][site] += eff_cost
            monthly_totals[month] += eff_cost
            monthly_billed[month] += bil_cost

    months = sorted(monthly_totals.keys())
    latest_month = months[-1]
    sites = ["SITE-GDN-04", "SITE-KRK-01", "SITE-WAW-02", "SITE-LDN-03"]
    max_spend = max(monthly_totals.values()) or 1.0

    # 1. Terminal ASCII Bar Chart (Amortized EffectiveCost)
    print("\n=== 6-MONTH FOCUS EFFECTIVE COST TREND (ASCII) ===")
    for m in months:
        val = monthly_totals[m]
        bar = "█" * int((val / max_spend) * 32)
        note = "  [!] Network egress spike (WAW)" if m == "2026-11" else ""
        if m == "2026-12":
            savings = monthly_billed[m] - val
            note = f"  [OK] Post-remediation & Savings Plan (-${savings:.2f} amortized)"
        print(f"  {m} | {bar:<32} ${val:>6.2f}{note}")

    # 2. Latest Month Showback & Shared Pool Allocation
    site_direct = {s: monthly_site_costs[latest_month][s] for s in sites}
    site_net = defaultdict(float)
    for r in rows:
        if r["Month"] == latest_month and r["ServiceName"] == "Virtual Network":
            site_net[r["x_SiteID"]] += r["EffectiveCost"]

    total_net = sum(site_net.values()) or 1.0
    site_shared = {s: SHARED_NETWORK_POOL * (site_net[s] / total_net) for s in sites}

    print(f"\n=== {latest_month} SHOWBACK & SHARED NETWORK ALLOCATION (EFFECTIVE COST) ===")
    print(f"{'Site ID':<14} {'Direct ($)':>12} {'Shared Net ($)':>16} {'Total ($)':>12}")
    print("-" * 58)
    for s in sites:
        print(f"{s:<14} {site_direct[s]:>12.2f} {site_shared[s]:>16.2f} {site_direct[s] + site_shared[s]:>12.2f}")

    # 3. Generate Docs-as-Code Mermaid Markdown Report
    values_str = ", ".join(f"{monthly_totals[m]:.2f}" for m in months)
    months_str = ", ".join(f'"{m}"' for m in months)
    md_lines = [
        "# FOCUS 6-Month Showback & Trend Summary",
        "",
        "*Auto-generated from `sample-focus-export-6m.csv` (`EffectiveCost`, `ChargeCategory=Usage`) by `showback_report.py`.*",
        "",
        "```mermaid",
        "xychart-beta",
        '    title "6-Month Cloud Effective Cost Trend (USD)"',
        f"    x-axis [{months_str}]",
        '    y-axis "Effective Cost (USD)" 0 --> 300',
        f"    bar [{values_str}]",
        f"    line [{values_str}]",
        "```",
        "",
        f"## Latest Period ({latest_month}) Showback Allocation",
        "",
        "| Site ID | Direct Effective Cost ($) | Shared Network Pool ($) | Total Allocated ($) |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for s in sites:
        md_lines.append(
            f"| `{s}` | ${site_direct[s]:.2f} | ${site_shared[s]:.2f} | **${site_direct[s] + site_shared[s]:.2f}** |"
        )

    MD_REPORT_PATH.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"\n[OK] Updated Mermaid Markdown report: {MD_REPORT_PATH.name}")

if __name__ == "__main__":
    generate_showback()
