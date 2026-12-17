#!/usr/bin/env python3
"""AI/LLM & shared Kubernetes unit economics report (Python standard library only).

Joins FOCUS 1.0 billing data with business telemetry to answer "is this spend healthy?":
  * shared Kubernetes cost (control plane, ingress, observability) is allocated to product
    domains in proportion to their dedicated node cost, to the cent,
  * unit costs (per tenant, per 1,000 transactions, per 1,000 AI inferences, per 1k tokens)
    are computed per domain and per month,
  * each domain's month-over-month change is classified as Good Spend, Bad Spend or Optimized.

Usage:
    python3 unit_economics_report.py [--focus PATH] [--telemetry PATH] [--output PATH]
"""
import argparse
import csv
import math
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from finops_core import dollars_to_cents  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_FOCUS_PATH = BASE_DIR / "sample-ai-k8s-focus-3m.csv"
DEFAULT_TELEMETRY_PATH = BASE_DIR / "business-telemetry-3m.csv"
DEFAULT_MD_PATH = BASE_DIR / "unit-economics-summary.md"

SHARED_POOL_ID = "SHARED-CONTROL-PLANE"
NON_DOMAIN_IDS = frozenset({"", SHARED_POOL_ID})  # Never a product domain
KUBERNETES_NODE_SERVICE = "Amazon EC2"            # Dedicated node cost: weight for the shared pool
TOKEN_UNIT = "1k_tokens"                          # ConsumedUnit that marks LLM token usage
BAD_SPEND_UNIT_COST_THRESHOLD = 0.10              # Unit cost above +10% MoM while spend rises

# The business volume each domain is judged on. Unlisted domains use DEFAULT_DRIVER.
DOMAIN_DRIVER = {
    "checkout": "ProcessedTransactions",
    "search-ai": "AiInferences",
    "analytics": "ActiveTenants",
}
DEFAULT_DRIVER = "ProcessedTransactions"

LABEL_GOOD = "GOOD SPEND (Healthy Scale)"
LABEL_BAD = "BAD SPEND (Efficiency Drift)"
LABEL_OPTIMIZED = "OPTIMIZED"
LABEL_NORMAL = "NORMAL (Within Tolerance)"
LABEL_NO_DATA = "INSUFFICIENT DATA"

Y_AXIS_STEP_COST = 500
TELEMETRY_METRICS = ("ActiveTenants", "ProcessedTransactions", "AiInferences")


def to_cents(value):
    return dollars_to_cents(value)


def parse_focus(csv_path):
    """Return typed Usage records. Money is held as integer cents so sums are exact."""
    records = []
    with open(csv_path, mode="r", encoding="utf-8", newline="") as f:
        for raw in csv.DictReader(f):
            if raw.get("ChargeCategory", "Usage") != "Usage":
                continue
            records.append({
                "month": raw["BillingPeriodStart"][:7],
                "domain": raw["ProductDomain"].strip(),
                "service": raw["ServiceName"],
                "resource": raw["ResourceId"],
                "effective": to_cents(raw["EffectiveCost"]),
                "billed": to_cents(raw["BilledCost"]),
                "quantity": float(raw["ConsumedQuantity"] or 0),
                "unit": raw["ConsumedUnit"],
            })
    return records


def parse_telemetry(csv_path):
    """Return {(month, domain): {metric: float}}."""
    data = {}
    with open(csv_path, mode="r", encoding="utf-8", newline="") as f:
        for raw in csv.DictReader(f):
            data[(raw["BillingPeriodStart"][:7], raw["ProductDomain"].strip())] = {
                m: float(raw[m] or 0) for m in TELEMETRY_METRICS
            }
    return data


def allocate_cents(pool, domains, weights_by_domain):
    """Split `pool` cents across `domains`; shares sum to exactly `pool` (largest remainder).

    Weights are `weights_by_domain`; if none is positive the split is equal.
    """
    domains = list(domains)
    if not domains:
        if pool:
            raise ValueError("Shared pool has cost but there are no product domains to allocate it to")
        return {}
    weights = [weights_by_domain.get(d, 0) for d in domains]
    if sum(weights) <= 0:
        weights = [1] * len(domains)
    total = sum(weights)
    raw = [pool * w / total for w in weights]
    shares = [int(x) for x in raw]
    by_fraction = sorted(range(len(domains)), key=lambda i: raw[i] - shares[i], reverse=True)
    for i in by_fraction[: pool - sum(shares)]:
        shares[i] += 1
    return dict(zip(domains, shares))


def safe_div(numerator, denominator):
    return None if not denominator else numerator / denominator


def pct_change(prev, cur):
    if prev is None or cur is None or prev == 0:
        return None
    return round((cur - prev) / prev, 6)


def classify_spend(prev_cost, cur_cost, prev_volume, cur_volume):
    """Return (spend_pct, unit_cost_pct, label) for one domain transition.

    GOOD      spend rises and unit cost is flat or falls (<= 0%).
    BAD       spend rises and unit cost rises by more than +10%.
    OPTIMIZED spend falls while business volume holds or grows.
    NORMAL    everything else (e.g. unit cost +0..10%, flat spend, spend and volume both down).
    """
    spend_pct = pct_change(prev_cost, cur_cost)
    unit_pct = pct_change(safe_div(prev_cost, prev_volume), safe_div(cur_cost, cur_volume))
    if spend_pct is None or unit_pct is None:
        return spend_pct, unit_pct, LABEL_NO_DATA
    if spend_pct > 0:
        if unit_pct <= 0:
            return spend_pct, unit_pct, LABEL_GOOD
        if unit_pct > BAD_SPEND_UNIT_COST_THRESHOLD:
            return spend_pct, unit_pct, LABEL_BAD
    elif spend_pct < 0 and cur_volume >= prev_volume:
        return spend_pct, unit_pct, LABEL_OPTIMIZED
    return spend_pct, unit_pct, LABEL_NORMAL


def unit_costs(total_cents, ai_cents, tokens_k, telemetry):
    """Unit costs in dollars. Any metric without a denominator is None."""
    tel = telemetry or {}
    total, ai = total_cents / 100, ai_cents / 100
    per_txn = safe_div(total, tel.get("ProcessedTransactions"))
    per_inf = safe_div(ai, tel.get("AiInferences"))
    return {
        "per_tenant": safe_div(total, tel.get("ActiveTenants")),
        "per_1k_txn": None if per_txn is None else per_txn * 1000,
        "ai_per_1k_inf": None if per_inf is None else per_inf * 1000,
        "per_1k_tokens": safe_div(ai, tokens_k),
    }


def build_report(focus_path=DEFAULT_FOCUS_PATH, telemetry_path=DEFAULT_TELEMETRY_PATH):
    records = parse_focus(focus_path)
    if not records:
        raise ValueError(f"No Usage rows found in {focus_path}")
    telemetry = parse_telemetry(telemetry_path)

    total = defaultdict(int)
    billed = defaultdict(int)
    shared = defaultdict(int)
    direct = defaultdict(lambda: defaultdict(int))
    nodes = defaultdict(lambda: defaultdict(int))
    ai_cost = defaultdict(lambda: defaultdict(int))
    ai_tokens = defaultdict(lambda: defaultdict(float))
    domains = set()
    for r in records:
        m, d = r["month"], r["domain"]
        total[m] += r["effective"]
        billed[m] += r["billed"]
        if d.upper() in NON_DOMAIN_IDS:
            shared[m] += r["effective"]
            continue
        domains.add(d)
        direct[m][d] += r["effective"]
        if r["service"] == KUBERNETES_NODE_SERVICE:
            nodes[m][d] += r["effective"]
        if r["unit"] == TOKEN_UNIT:
            ai_cost[m][d] += r["effective"]
            ai_tokens[m][d] += r["quantity"]

    months = sorted(total)
    domains = sorted(domains)
    by_month = {}
    for m in months:
        allocated = allocate_cents(shared[m], domains, nodes[m])
        rows = {}
        for d in domains:
            dom_total = direct[m].get(d, 0) + allocated[d]
            rows[d] = {
                "dedicated": direct[m].get(d, 0),
                "allocated": allocated[d],
                "total": dom_total,
                "ai_cost": ai_cost[m].get(d, 0),
                "ai_tokens_k": ai_tokens[m].get(d, 0.0),
                "telemetry": telemetry.get((m, d)),
                "unit": unit_costs(dom_total, ai_cost[m].get(d, 0), ai_tokens[m].get(d, 0.0),
                                   telemetry.get((m, d))),
            }
        allocated_total = sum(r["total"] for r in rows.values())
        all_tel = {k: sum((r["telemetry"] or {}).get(k, 0) for r in rows.values())
                   for k in TELEMETRY_METRICS}
        all_ai = sum(r["ai_cost"] for r in rows.values())
        all_tokens = sum(r["ai_tokens_k"] for r in rows.values())
        by_month[m] = {
            "domains": rows,
            "effective_total": total[m],
            "billed_total": billed[m],
            "shared_pool": shared[m],
            "allocated_total": allocated_total,
            "reconciled": allocated_total == total[m],
            "telemetry_total": all_tel,
            # Tenants overlap across domains, so no cross-domain "per tenant" figure is reported.
            "unit": {**unit_costs(total[m], all_ai, all_tokens, all_tel), "per_tenant": None},
        }

    transitions = []
    for prev, cur in zip(months, months[1:]):
        for d in domains:
            driver = DOMAIN_DRIVER.get(d, DEFAULT_DRIVER)
            p, c = by_month[prev]["domains"][d], by_month[cur]["domains"][d]
            prev_vol = (p["telemetry"] or {}).get(driver, 0)
            cur_vol = (c["telemetry"] or {}).get(driver, 0)
            spend_pct, unit_pct, label = classify_spend(p["total"], c["total"], prev_vol, cur_vol)
            transitions.append({
                "month": cur, "prev": prev, "domain": d, "driver": driver,
                "prev_cost": p["total"], "cur_cost": c["total"],
                "spend_pct": spend_pct, "unit_pct": unit_pct,
                "volume_pct": pct_change(prev_vol, cur_vol), "label": label,
            })

    max_total = max(total.values())
    return {
        "focus_source": Path(focus_path).name,
        "telemetry_source": Path(telemetry_path).name,
        "months": months,
        "domains": domains,
        "by_month": by_month,
        "transitions": transitions,
        "reconciled": all(by_month[m]["reconciled"] for m in months),
        "y_max": (int(max_total / 100 // Y_AXIS_STEP_COST) + 1) * Y_AXIS_STEP_COST,
    }


def usd(cents):
    return f"${cents / 100:,.2f}"


def unit_txt(value, places=2):
    return "n/a" if value is None else f"${value:,.{places}f}"


def pct_txt(value):
    return "n/a" if value is None else f"{value * 100:+.1f}%"


def reconciliation_lines(report):
    out = []
    for m in report["months"]:
        b = report["by_month"][m]
        dedicated = sum(r["dedicated"] for r in b["domains"].values())
        allocated = sum(r["allocated"] for r in b["domains"].values())
        status = "OK" if b["reconciled"] else "MISMATCH"
        out.append(
            f"Reconciliation [{status}] {m}: dedicated {usd(dedicated)} + allocated shared pool "
            f"{usd(allocated)} = {usd(b['allocated_total'])}; FOCUS effective total {usd(b['effective_total'])} "
            f"(billed {usd(b['billed_total'])})"
        )
    return out


def print_terminal(report):
    print("\n=== AI & SHARED KUBERNETES UNIT ECONOMICS ===")
    for line in reconciliation_lines(report):
        print(line)
    print("\n=== MoM SPEND CLASSIFICATION BY PRODUCT DOMAIN ===")
    print(f"{'Month':<8} {'Domain':<11} {'Spend':>8} {'Volume':>8} {'Unit cost':>10}  Classification")
    for t in report["transitions"]:
        print(f"{t['month']:<8} {t['domain']:<11} {pct_txt(t['spend_pct']):>8} "
              f"{pct_txt(t['volume_pct']):>8} {pct_txt(t['unit_pct']):>10}  {t['label']}")


def render_markdown(report):
    months, domains = report["months"], report["domains"]
    bm = report["by_month"]
    months_str = ", ".join(f'"{m}"' for m in months)
    totals_str = ", ".join(f"{bm[m]['effective_total'] / 100:.2f}" for m in months)
    txn_vals = [bm[m]["unit"]["per_1k_txn"] for m in months]
    txn_max = max((v for v in txn_vals if v is not None), default=1.0)
    txn_str = ", ".join("0.00" if v is None else f"{v:.2f}" for v in txn_vals)
    latest = months[-1]

    lines = [
        "# AI & Shared Kubernetes Unit Economics Summary",
        "",
        f"*Auto-generated from `{report['focus_source']}` (FOCUS 1.0 `EffectiveCost`, `ChargeCategory=Usage`) "
        f"joined with `{report['telemetry_source']}` by `unit_economics_report.py`.*",
        "",
        "## Total Spend vs. Unit Cost",
        "",
        "Total spend rises while the cost to serve one thousand transactions falls.",
        "",
        "```mermaid",
        "xychart-beta",
        '    title "Total Effective Cost (USD)"',
        f"    x-axis [{months_str}]",
        f'    y-axis "Effective Cost (USD)" 0 --> {report["y_max"]}',
        f"    bar [{totals_str}]",
        "```",
        "",
        "```mermaid",
        "xychart-beta",
        '    title "Cost per 1,000 Processed Transactions (USD)"',
        f"    x-axis [{months_str}]",
        f'    y-axis "USD per 1k transactions" 0 --> {int(txn_max) + 1}',
        f"    line [{txn_str}]",
        "```",
        "",
        "| Month | Total effective cost | Cost per 1k transactions | AI cost per 1k inferences | Avg cost per 1k tokens |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for m in months:
        u = bm[m]["unit"]
        lines.append(f"| `{m}` | {usd(bm[m]['effective_total'])} | {unit_txt(u['per_1k_txn'])} | "
                     f"{unit_txt(u['ai_per_1k_inf'])} | {unit_txt(u['per_1k_tokens'], 5)} |")

    lines += [
        "",
        "## Month-over-Month Spend Classification",
        "",
        "Each domain is judged on its own business driver (checkout: transactions, search-ai: AI inferences, "
        "analytics: active tenants). Unit cost = domain total cost (dedicated + allocated shared) ÷ driver volume.",
        "",
        "- **GOOD SPEND (Healthy Scale):** spend rises and unit cost is flat or falls (`<= 0%`).",
        "- **BAD SPEND (Efficiency Drift):** spend rises and unit cost rises by more than `+10%`.",
        "- **OPTIMIZED:** spend falls while business volume holds or grows.",
        "- **NORMAL (Within Tolerance):** anything else.",
        "",
        "| Month | Domain | Driver | Spend MoM | Volume MoM | Unit Cost MoM | Classification |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | :--- |",
    ]
    for t in report["transitions"]:
        lines.append(f"| `{t['month']}` | `{t['domain']}` | {t['driver']} | {pct_txt(t['spend_pct'])} | "
                     f"{pct_txt(t['volume_pct'])} | {pct_txt(t['unit_pct'])} | **{t['label']}** |")

    lines += ["", "## Unit Costs by Product Domain", "",
              "| Month | Domain | Total cost | Per active tenant | Per 1k transactions | AI per 1k inferences | Per 1k tokens |",
              "| :--- | :--- | ---: | ---: | ---: | ---: | ---: |"]
    for m in months:
        for d in domains:
            r = bm[m]["domains"][d]
            u = r["unit"]
            lines.append(f"| `{m}` | `{d}` | {usd(r['total'])} | {unit_txt(u['per_tenant'])} | "
                         f"{unit_txt(u['per_1k_txn'])} | {unit_txt(u['ai_per_1k_inf'])} | "
                         f"{unit_txt(u['per_1k_tokens'], 5)} |")

    lines += ["", f"## Latest Period ({latest}) Showback & Shared Kubernetes Allocation", "",
              "The shared pool (control plane, ingress, observability) is split in proportion to each domain's "
              "dedicated Kubernetes node cost.", "",
              "| Product Domain | Dedicated ($) | Allocated Shared Pool ($) | Total ($) |",
              "| :--- | ---: | ---: | ---: |"]
    for d in domains:
        r = bm[latest]["domains"][d]
        lines.append(f"| `{d}` | {usd(r['dedicated'])} | {usd(r['allocated'])} | **{usd(r['total'])}** |")
    lines += ["", "## Reconciliation", ""]
    lines += [f"- {line}" for line in reconciliation_lines(report)]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="AI & shared Kubernetes unit economics report.")
    parser.add_argument("--focus", type=Path, default=DEFAULT_FOCUS_PATH, help="FOCUS 1.0 CSV export")
    parser.add_argument("--telemetry", type=Path, default=DEFAULT_TELEMETRY_PATH, help="Business telemetry CSV")
    parser.add_argument("--output", type=Path, default=DEFAULT_MD_PATH, help="Markdown report path")
    args = parser.parse_args(argv)

    report = build_report(args.focus, args.telemetry)
    print_terminal(report)
    args.output.write_text(render_markdown(report), encoding="utf-8")
    print(f"\n[OK] Updated unit economics report: {args.output}")
    return 0 if report["reconciled"] else 1


TOKEN_TYPES = ("input", "cached_input", "output", "reasoning")


def _validate_amount(value, label):
    """None passes through (missing component); anything else must be a finite, non-negative real."""
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"{label} must be a number, got {type(value).__name__}: {value!r}")
    if not (value.is_finite() if isinstance(value, Decimal) else math.isfinite(value)):
        raise ValueError(f"{label} must be finite, got {value!r}")
    if value < 0:
        raise ValueError(f"{label} must not be negative, got {value!r}")


def tokenomics_cost_components(input_tokens, cached_input_tokens, output_tokens, reasoning_tokens,
                               input_price_per_token, cached_input_price_per_token,
                               output_price_per_token, reasoning_price_per_token):
    """Cost per token type in dollars: tokens x price. A missing token count or price gives None.

    A gap is never replaced with 0, so it cannot look like free usage.
    """
    tokens = (input_tokens, cached_input_tokens, output_tokens, reasoning_tokens)
    prices = (input_price_per_token, cached_input_price_per_token,
              output_price_per_token, reasoning_price_per_token)
    for label, values in (("token count", tokens), ("price", prices)):
        for v in values:
            _validate_amount(v, label)
    return {
        name: None if t is None or p is None else t * p
        for name, t, p in zip(TOKEN_TYPES, tokens, prices)
    }


def calculate_tokenomics_cost(input_tokens, cached_input_tokens, output_tokens, reasoning_tokens,
                              input_price_per_token, cached_input_price_per_token,
                              output_price_per_token, reasoning_price_per_token):
    """AI Cost = sum(token type x price per token type). None if any component is None."""
    components = tokenomics_cost_components(
        input_tokens, cached_input_tokens, output_tokens, reasoning_tokens,
        input_price_per_token, cached_input_price_per_token,
        output_price_per_token, reasoning_price_per_token)
    if any(v is None for v in components.values()):
        return None
    return sum(components.values())


if __name__ == "__main__":
    raise SystemExit(main())
