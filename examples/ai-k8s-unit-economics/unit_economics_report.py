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
import json
import math
import re
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from finops_core import dollars_to_cents  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_FOCUS_PATH = BASE_DIR / "sample-ai-k8s-focus-3m.csv"
DEFAULT_TELEMETRY_PATH = BASE_DIR / "business-telemetry-3m.csv"
DEFAULT_MD_PATH = BASE_DIR / "unit-economics-summary.md"
DEFAULT_TOKEN_USAGE_PATH = BASE_DIR / "token-usage-3m.csv"
DEFAULT_TOKEN_PRICING_PATH = BASE_DIR / "token-pricing.json"
_AUTO = object()  # "use the default token files if they apply"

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
                "provider": raw.get("ProviderName", "").strip(),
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


def build_report(focus_path=DEFAULT_FOCUS_PATH, telemetry_path=DEFAULT_TELEMETRY_PATH,
                 token_usage_path=_AUTO, token_pricing_path=_AUTO):
    """Build the report. Token files default to the lab samples only for the sample FOCUS export;
    pass ``None`` (or omit them for a custom export) to run without tokenomics."""
    records = parse_focus(focus_path)
    use_default_tokens = Path(focus_path) == DEFAULT_FOCUS_PATH
    if token_usage_path is _AUTO:
        token_usage_path = DEFAULT_TOKEN_USAGE_PATH if use_default_tokens and DEFAULT_TOKEN_USAGE_PATH.is_file() else None
    if token_pricing_path is _AUTO:
        token_pricing_path = DEFAULT_TOKEN_PRICING_PATH if use_default_tokens and DEFAULT_TOKEN_PRICING_PATH.is_file() else None
    if (token_usage_path is None) != (token_pricing_path is None):
        raise ValueError("token usage and token pricing must be supplied together")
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
        "tokenomics": None if token_usage_path is None else build_tokenomics(
            records, token_usage_path, token_pricing_path),
    }


# --------------------------------------------------------------------------------------------
# Tokenomics: modelled token cost shown NEXT TO the FOCUS EffectiveCost. Never added to showback.
# --------------------------------------------------------------------------------------------
TOKEN_TYPES = ("input", "cached_input", "output", "reasoning")
_COUNT_CELL = re.compile(r"[0-9]+")

ST_OK = "OK"
ST_INCOMPLETE = "INCOMPLETE_TOKEN_DATA"
ST_TARIFF = "TARIFF_MISMATCH"
ST_NO_FOCUS = "NO_FOCUS_COST"
ST_NO_USAGE = "NO_TOKEN_USAGE"


def validate_token_count(value, label="token count"):
    """None (missing measurement) passes; otherwise a raw non-negative ``int`` is required.

    Rejects floats (1.5 and also 2.0), booleans, Decimals, strings, negatives, NaN and +/-inf.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be a raw integer, got {type(value).__name__}: {value!r}")
    if value < 0:
        raise ValueError(f"{label} must not be negative, got {value!r}")
    return value


def _parse_count_cell(cell, label):
    """CSV cell -> None (blank = not measured), or int. '0' is a confirmed zero."""
    text = (cell or "").strip()
    if text == "":
        return None
    if not _COUNT_CELL.fullmatch(text):
        raise ValueError(f"{label} must be a non-negative integer, got {cell!r}")
    return int(text)


def _price_decimal(value, label):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError(f"{label} must be a decimal string, got {type(value).__name__}: {value!r}")
    try:
        price = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError(f"{label} is not a decimal number: {value!r}") from exc
    if not price.is_finite() or price < 0:
        raise ValueError(f"{label} must be finite and non-negative, got {value!r}")
    return price


def parse_token_usage(csv_path):
    """Return {(month, domain, application, provider, model): {token_type: int | None}}."""
    required = {"BillingPeriodStart", "ProviderName", "ProductDomain", "Application", "Model", *TOKEN_TYPES}
    usage = {}
    with open(csv_path, mode="r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        missing = required - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"{Path(csv_path).name} is missing column(s): {', '.join(sorted(missing))}")
        for line, raw in enumerate(reader, start=2):
            key = (raw["BillingPeriodStart"][:7], raw["ProductDomain"].strip(), raw["Application"].strip(),
                   raw["ProviderName"].strip(), raw["Model"].strip())
            if not all(key):
                raise ValueError(f"{Path(csv_path).name} line {line}: period, domain, application, provider and model are required")
            if key in usage:
                raise ValueError(f"{Path(csv_path).name} line {line}: duplicate usage row for {key}")
            usage[key] = {t: _parse_count_cell(raw[t], f"{Path(csv_path).name} line {line} {t}")
                          for t in TOKEN_TYPES}
    return usage


def parse_token_pricing(json_path):
    """Return tariffs: [{version, effective_from, effective_to, models: {(provider, model): {type: Decimal}}}]."""
    data = json.loads(Path(json_path).read_text(encoding="utf-8"), parse_float=Decimal)
    if not isinstance(data, dict) or data.get("schema") != "TokenPricing/v1" or data.get("currency") != "USD" \
            or data.get("unit") != "per_token" or not isinstance(data.get("tariffs"), list) or not data["tariffs"]:
        raise ValueError("token pricing must be TokenPricing/v1, currency USD, unit per_token, with tariffs")
    tariffs, seen = [], set()
    for t in data["tariffs"]:
        version = t.get("version")
        if not isinstance(version, str) or not version or version in seen:
            raise ValueError(f"tariff version must be a unique non-empty string: {version!r}")
        seen.add(version)
        start = t.get("effective_from")
        end = t.get("effective_to")
        if not isinstance(start, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", start) \
                or (end is not None and not (isinstance(end, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", end))):
            raise ValueError(f"tariff {version}: effective_from/effective_to must be YYYY-MM-DD (to may be null)")
        models = {}
        for m in t.get("models", []):
            prices = m.get("prices", {})
            if set(prices) != set(TOKEN_TYPES):
                raise ValueError(f"tariff {version} {m.get('model')}: prices must define exactly {TOKEN_TYPES}")
            models[(m["provider"], m["model"])] = {
                k: _price_decimal(v, f"tariff {version} {m['model']} {k}") for k, v in prices.items()}
        tariffs.append({"version": version, "effective_from": start, "effective_to": end, "models": models})
    return tariffs


def select_tariff(tariffs, month):
    """Tariff whose [effective_from, effective_to] covers the month's first day, else None."""
    day = f"{month}-01"
    hits = [t for t in tariffs if t["effective_from"] <= day and (t["effective_to"] is None or day <= t["effective_to"])]
    if len(hits) > 1:
        raise ValueError(f"overlapping tariffs for {month}: {[t['version'] for t in hits]}")
    return hits[0] if hits else None


def model_token_cost(counts, prices):
    """Return ({type: Decimal dollars}, total Decimal dollars | None, total cents | None).

    Counts are validated raw ints; prices are Decimal per token, multiplied as Decimal. If any
    count is None (not measured) there is no total and no cents; 0 is a confirmed zero.
    """
    parts = {}
    for t in TOKEN_TYPES:
        count = validate_token_count(counts.get(t), f"{t} tokens")
        parts[t] = None if count is None else Decimal(count) * prices[t]
    if any(v is None for v in parts.values()):
        return parts, None, None
    total = sum(parts.values(), Decimal(0))
    return parts, total, to_cents(total)


def _ratio(num, den):
    return None if den in (None, 0) else float(Decimal(num) / Decimal(den))


def build_tokenomics(records, token_usage_path, token_pricing_path):
    """Reconcile modelled token cost with FOCUS EffectiveCost per (period, domain, application, provider, model).

    variance = effective_cost - modelled_cost (cents). Modelled values are a memo column: they are
    not part of ``by_month`` totals, so showback is never double counted.
    """
    usage = parse_token_usage(token_usage_path)
    tariffs = parse_token_pricing(token_pricing_path)

    focus = defaultdict(int)  # (month, domain, provider, model) -> effective cents of 1k_tokens rows
    for r in records:
        if r["unit"] != TOKEN_UNIT or r["domain"].upper() in NON_DOMAIN_IDS:
            continue
        parts = r["resource"].split("/")
        model = parts[1] if len(parts) >= 3 else ""
        focus[(r["month"], r["domain"], r["provider"], model)] += r["effective"]

    rows, matched_focus = [], set()
    for (month, domain, app, provider, model), counts in sorted(usage.items()):
        fkey = (month, domain, provider, model)
        effective = focus.get(fkey)
        matched_focus.add(fkey)
        tariff = select_tariff(tariffs, month)
        prices = tariff["models"].get((provider, model)) if tariff else None
        row = {"month": month, "domain": domain, "application": app, "provider": provider, "model": model,
               "tariff_version": tariff["version"] if tariff else None, "tokens": dict(counts),
               "modelled_cents": None, "effective_cents": effective, "variance_cents": None,
               "cached_input_ratio": None, "reasoning_cost_pct": None}
        for t, c in counts.items():
            validate_token_count(c, f"{t} tokens")
        if prices is None:
            row["status"] = ST_TARIFF
        else:
            parts, total, cents = model_token_cost(counts, prices)
            if total is None:
                row["status"] = ST_INCOMPLETE
            else:
                row["modelled_cents"] = cents
                row["cached_input_ratio"] = _ratio(counts["cached_input"], counts["input"] + counts["cached_input"])
                row["reasoning_cost_pct"] = _ratio(parts["reasoning"], total)
                if effective is None:
                    row["status"] = ST_NO_FOCUS
                else:
                    row["status"] = ST_OK
                    row["variance_cents"] = effective - cents
        rows.append(row)
    for (month, domain, provider, model), effective in sorted(focus.items()):
        if (month, domain, provider, model) not in matched_focus:
            rows.append({"month": month, "domain": domain, "application": None, "provider": provider,
                         "model": model, "tariff_version": None, "tokens": {}, "modelled_cents": None,
                         "effective_cents": effective, "variance_cents": None, "cached_input_ratio": None,
                         "reasoning_cost_pct": None, "status": ST_NO_USAGE})
    rows.sort(key=lambda r: (r["month"], r["domain"], r["application"] or "", r["provider"], r["model"]))
    return {
        "usage_source": Path(token_usage_path).name,
        "pricing_source": Path(token_pricing_path).name,
        "tariff_versions": [t["version"] for t in tariffs],
        "rows": rows,
    }


TOKENOMICS_CSV_COLUMNS = ("month", "domain", "application", "provider", "model", "tariff_version", "status",
                          "modelled_cents", "effective_cents", "variance_cents",
                          "cached_input_ratio", "reasoning_cost_pct")


def write_tokenomics_csv(report, path):
    """Separate tokenomics artifact. Empty cell = not available (never a fabricated 0)."""
    token = report.get("tokenomics")
    if token is None:
        raise ValueError("no tokenomics data in this report (token files not supplied)")
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(TOKENOMICS_CSV_COLUMNS)
        for r in token["rows"]:
            writer.writerow(["" if r[c] is None else (f"{r[c]:.6f}" if isinstance(r[c], float) else r[c])
                             for c in TOKENOMICS_CSV_COLUMNS])


def render_tokenomics_markdown(token):
    lines = ["", "## Token Cost Model vs. FOCUS EffectiveCost", "",
             f"Modelled from raw token counts (`{token['usage_source']}`) x per-token Decimal rates "
             f"(`{token['pricing_source']}`, tariff {', '.join(token['tariff_versions'])}); sample data, not invoice-verified. "
             "**Memo only: modelled cost is shown beside FOCUS and is never added to showback or totals.** "
             "Variance = FOCUS EffectiveCost - modelled cost. A model with any unmeasured token type has no total and no variance.",
             "", "| Month | Domain | Application | Provider / Model | Tariff | Modelled | FOCUS effective | Variance | Cached input | Reasoning cost | Status |",
             "| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | :--- |"]

    def money(c):
        return "n/a" if c is None else usd(c)

    def signed(c):
        return "n/a" if c is None else f"{'-' if c < 0 else '+'}${abs(c) / 100:,.2f}"

    def pct(v):
        return "n/a" if v is None else f"{v * 100:.1f}%"

    for r in token["rows"]:
        lines.append(f"| `{r['month']}` | `{r['domain']}` | {r['application'] or 'n/a'} | {r['provider']} / `{r['model']}` | "
                     f"{r['tariff_version'] or 'n/a'} | {money(r['modelled_cents'])} | {money(r['effective_cents'])} | "
                     f"{signed(r['variance_cents'])} | {pct(r['cached_input_ratio'])} | {pct(r['reasoning_cost_pct'])} | "
                     f"`{r['status']}` |")
    return lines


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
    if report.get("tokenomics"):
        lines += render_tokenomics_markdown(report["tokenomics"])
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="AI & shared Kubernetes unit economics report.")
    parser.add_argument("--focus", type=Path, default=DEFAULT_FOCUS_PATH, help="FOCUS 1.0 CSV export")
    parser.add_argument("--telemetry", type=Path, default=DEFAULT_TELEMETRY_PATH, help="Business telemetry CSV")
    parser.add_argument("--output", type=Path, default=DEFAULT_MD_PATH, help="Markdown report path")
    parser.add_argument("--token-usage", type=Path, help="Token usage CSV (default: sample file for the sample export)")
    parser.add_argument("--token-pricing", type=Path, help="Token pricing JSON (default: sample file for the sample export)")
    parser.add_argument("--no-tokenomics", action="store_true", help="Skip the token cost model")
    parser.add_argument("--tokenomics-csv", type=Path, help="Also write the tokenomics reconciliation as a CSV")
    args = parser.parse_args(argv)

    if args.no_tokenomics:
        usage, pricing = None, None
    else:
        usage = args.token_usage if args.token_usage else _AUTO
        pricing = args.token_pricing if args.token_pricing else _AUTO
    report = build_report(args.focus, args.telemetry, usage, pricing)
    if args.tokenomics_csv:
        write_tokenomics_csv(report, args.tokenomics_csv)
    print_terminal(report)
    args.output.write_text(render_markdown(report), encoding="utf-8")
    print(f"\n[OK] Updated unit economics report: {args.output}")
    return 0 if report["reconciled"] else 1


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
    """Cost per token type in dollars (float, legacy API): raw int tokens x Decimal(price).

    Token counts must be non-negative ``int`` (or None). A missing token count or price gives None.

    A gap is never replaced with 0, so it cannot look like free usage.
    """
    tokens = (input_tokens, cached_input_tokens, output_tokens, reasoning_tokens)
    prices = (input_price_per_token, cached_input_price_per_token,
              output_price_per_token, reasoning_price_per_token)
    for v in tokens:
        validate_token_count(v, "token count")
    for v in prices:
        _validate_amount(v, "price")
    # Decimal(str(price)) keeps 3e-06 as 0.000003; the product is exact. Floats only at the legacy edge.
    return {
        name: None if t is None or p is None else float(Decimal(t) * Decimal(str(p)))
        for name, t, p in zip(TOKEN_TYPES, tokens, prices)
    }


def calculate_tokenomics_cost(input_tokens, cached_input_tokens, output_tokens, reasoning_tokens,
                              input_price_per_token, cached_input_price_per_token,
                              output_price_per_token, reasoning_price_per_token):
    """AI Cost = sum(token type x price per token type) in dollars. None if any component is None."""
    components = tokenomics_cost_components(
        input_tokens, cached_input_tokens, output_tokens, reasoning_tokens,
        input_price_per_token, cached_input_price_per_token,
        output_price_per_token, reasoning_price_per_token)
    if any(v is None for v in components.values()):
        return None
    return sum(components.values())


if __name__ == "__main__":
    raise SystemExit(main())
