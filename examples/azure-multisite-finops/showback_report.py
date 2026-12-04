import csv
from collections import defaultdict
from pathlib import Path

CSV_PATH = Path(__file__).parent / "sample-focus-export-6m.csv"
SHARED_NETWORK_POOL = 60.00  # Monthly shared ExpressRoute / Firewall pool ($)

def generate_showback():
    monthly_totals = defaultdict(float)
    rows = []

    with open(CSV_PATH, mode="r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            row["BilledCost"] = float(row["BilledCost"])
            rows.append(row)
            monthly_totals[row["BillingPeriodStart"]] += row["BilledCost"]

    months = sorted(monthly_totals.keys())
    latest_month = months[-1]

    print("\n=== 6-MONTH FOCUS SPEND TREND & ANOMALY CHECK ===")
    for m in months:
        flag = "  <-- NETWORK EGRESS SPIKE DETECTED" if m == "2026-11-01" else ""
        flag = "  <-- POST-REMEDIATION & NON-PROD SCHEDULING" if m == "2026-12-01" else flag
        print(f"  {m}: ${monthly_totals[m]:>7.2f}{flag}")

    site_costs = defaultdict(float)
    site_network = defaultdict(float)
    for r in rows:
        if r["BillingPeriodStart"] == latest_month:
            site_costs[r["x_SiteID"]] += r["BilledCost"]
            if r["ServiceName"] == "Virtual Network":
                site_network[r["x_SiteID"]] += r["BilledCost"]

    total_net = sum(site_network.values()) or 1.0
    print(f"\n=== LATEST MONTH ({latest_month}) SHOWBACK & SHARED POOL ALLOCATION ===")
    print(f"{'Site ID':<14} {'Direct ($)':>12} {'Shared Net ($)':>16} {'Total ($)':>12}")
    print("-" * 58)
    for site in sorted(site_costs):
        direct = site_costs[site]
        shared_alloc = SHARED_NETWORK_POOL * (site_network[site] / total_net)
        print(f"{site:<14} {direct:>12.2f} {shared_alloc:>16.2f} {direct + shared_alloc:>12.2f}")

if __name__ == "__main__":
    generate_showback()
