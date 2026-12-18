#!/usr/bin/env python3
"""Reconcile an Infracost estimate with FOCUS actual cost (standard library only).

Answers "is the gap a wrong estimate, different volume, a price/discount change, or data we cannot
compare?" without guessing:

  * Identity comes ONLY from an explicit mapping (Terraform address <-> FOCUS ResourceId, account,
    environment). No fuzzy or name matching.
  * Money is Decimal, converted to integer cents with finops_core.dollars_to_cents() per line; all
    variance arithmetic is then exact integer cents.
  * variance = actual_effective - estimated; variance_pct = variance / estimated.
    A zero estimate is NO_BASELINE: the amount is reported, there is no percentage.
  * Each FOCUS line is counted at most once: duplicate line items are dropped and listed, non-Usage
    lines are excluded and listed, lines that do not map are deferred (UNMAPPED_ACTUAL), never netted.
  * Per currency, source total = compared + deferred, and the report says whether that holds.

A row's variance splits exactly into  usage_delta + discount_delta + unmodelled  where
  usage_delta    = list cost of modelled components - estimate
  discount_delta = effective - list cost of modelled components (commitments, credits)
  unmodelled     = effective cost of components the estimate does not model (e.g. NAT data processing)
The status names the largest absolute driver once the deviation is material.

Usage:
    python3 reconcile_estimated_actual.py [--estimate P] [--actual P] [--mapping P]
        [--output-md P] [--output-csv P] [--pct-threshold 20] [--abs-threshold 20] [--fail-on-investigate]
"""
import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from finops_core import dollars_to_cents  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_ESTIMATE = BASE_DIR / "sample-infracost-estimate.json"
DEFAULT_ACTUAL = BASE_DIR / "sample-focus-actual.csv"
DEFAULT_MAPPING = BASE_DIR / "resource-mapping.json"
DEFAULT_PCT_THRESHOLD = Decimal(20)   # illustrative: material = >= 20% ...
DEFAULT_ABS_THRESHOLD = Decimal(20)   # ... AND >= 20 currency units

EXACT_MATCH = "EXACT_MATCH"
WITHIN_TOLERANCE = "WITHIN_TOLERANCE"
USAGE_DELTA = "USAGE_DELTA"
UNMODELLED_COST = "UNMODELLED_COST"
DISCOUNT_DELTA = "DISCOUNT_DELTA"
NO_BASELINE = "NO_BASELINE"
UNMAPPED_ESTIMATE = "UNMAPPED_ESTIMATE"
UNMAPPED_ACTUAL = "UNMAPPED_ACTUAL"
CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
PARTIAL_PERIOD = "PARTIAL_PERIOD"
INCOMPLETE_ESTIMATE = "INCOMPLETE_ESTIMATE"

COMPARED = frozenset({EXACT_MATCH, WITHIN_TOLERANCE, USAGE_DELTA, UNMODELLED_COST, DISCOUNT_DELTA, NO_BASELINE})
OK, INVESTIGATE, REVIEW = "OK", "INVESTIGATE", "REVIEW"

FOCUS_COLUMNS = ("x_LineItemId", "BillingPeriodStart", "BillingPeriodEnd", "BillingCurrency", "SubAccountId",
                 "ResourceId", "ChargeCategory", "x_CostComponent", "ListCost", "EffectiveCost", "x_Environment")
CSV_COLUMNS = ("address", "resource_id", "owner", "currency", "estimate_cents", "actual_cents", "variance_cents",
               "variance_pct", "usage_delta_cents", "discount_delta_cents", "unmodelled_cents", "status",
               "action", "data_source", "note")


def to_cents(value, label):
    if value is None or isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError(f"{label} must be a decimal string or number, got {value!r}")
    return dollars_to_cents(value, label)  # SchemaValidationError is a ValueError


def _no_constants(name):
    raise ValueError(f"JSON constant {name} is not allowed")


def _load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), parse_float=Decimal, parse_constant=_no_constants)


# ------------------------------------------------------------------ inputs
def load_estimate(path):
    """Return (currency, {address: {"cents": int | None, "project": str}})."""
    data = _load_json(path)
    currency = data.get("currency") if isinstance(data, dict) else None
    if not isinstance(currency, str) or not currency or not isinstance(data.get("projects"), list):
        raise ValueError("estimate must be an Infracost breakdown JSON with 'currency' and 'projects'")
    out = {}
    for project in data["projects"]:
        for res in (project.get("breakdown") or {}).get("resources", []):
            name = res.get("name")
            if not isinstance(name, str) or not name:
                raise ValueError("estimate resource without a name")
            if name in out:
                raise ValueError(f"duplicate estimate resource address: {name}")
            cost = res.get("monthlyCost")
            out[name] = {"cents": None if cost is None else to_cents(cost, f"{name} monthlyCost"),
                         "project": project.get("name", "")}
    if not out:
        raise ValueError("estimate contains no resources")
    return currency, out


def load_mapping(path):
    data = _load_json(path)
    if not isinstance(data, dict) or data.get("schema") != "EstimateActualMapping/v1" \
            or not isinstance(data.get("period"), str) or not isinstance(data.get("resources"), list):
        raise ValueError("mapping must be EstimateActualMapping/v1 with 'period' (YYYY-MM) and 'resources'")
    try:
        year, month = map(int, data["period"].split("-"))
        start = date(year, month, 1)
    except ValueError as exc:
        raise ValueError(f"mapping period must be YYYY-MM, got {data['period']!r}") from exc
    end = date(year + (month == 12), month % 12 + 1, 1)
    by_address, by_resource = {}, {}
    for r in data["resources"]:
        for key in ("address", "resource_id", "owner", "sub_account_id", "environment"):
            if not isinstance(r.get(key), str) or not r[key].strip():
                raise ValueError(f"mapping entry needs a non-empty string '{key}': {r}")
        comps = r.get("modelled_components")
        if not isinstance(comps, list) or not comps or not all(isinstance(c, str) and c for c in comps):
            raise ValueError(f"mapping {r['address']}: modelled_components must be a non-empty list of strings")
        if r["address"] in by_address:
            raise ValueError(f"duplicate mapping address: {r['address']}")
        if r["resource_id"] in by_resource:
            raise ValueError(f"resource_id {r['resource_id']} is mapped to two addresses "
                             f"({by_resource[r['resource_id']]['address']}, {r['address']})")
        by_address[r["address"]] = by_resource[r["resource_id"]] = r
    return {"period": data["period"], "start": start, "end": end, "by_address": by_address,
            "by_resource": by_resource, "commit_sha": data.get("commit_sha"), "deployment_id": data.get("deployment_id")}


def load_focus(path):
    """Return (usage_rows, duplicates, excluded). Rows are typed dicts with cent amounts."""
    rows, duplicates, excluded, seen = [], [], [], {}
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        missing = set(FOCUS_COLUMNS) - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"{Path(path).name} is missing column(s): {', '.join(sorted(missing))}")
        for line, raw in enumerate(reader, start=2):
            row = {
                "line_id": raw["x_LineItemId"].strip(), "currency": raw["BillingCurrency"].strip(),
                "resource_id": raw["ResourceId"].strip(), "sub_account_id": raw["SubAccountId"].strip(),
                "environment": raw["x_Environment"].strip(), "category": raw["ChargeCategory"].strip(),
                "component": raw["x_CostComponent"].strip(),
                "start": date.fromisoformat(raw["BillingPeriodStart"].strip()),
                "end": date.fromisoformat(raw["BillingPeriodEnd"].strip()),
                "list_cents": to_cents(raw["ListCost"], f"line {line} ListCost"),
                "effective_cents": to_cents(raw["EffectiveCost"], f"line {line} EffectiveCost"),
            }
            if not row["line_id"] or not row["currency"] or not row["resource_id"]:
                raise ValueError(f"{Path(path).name} line {line}: line id, currency and ResourceId are required")
            if row["line_id"] in seen:
                if seen[row["line_id"]] != row:
                    raise ValueError(f"{Path(path).name} line {line}: line id {row['line_id']} reused with different content")
                duplicates.append(row)
                continue
            seen[row["line_id"]] = row
            (rows if row["category"] == "Usage" else excluded).append(row)
    return rows, duplicates, excluded


# ------------------------------------------------------------------ classification
def _pct(variance, estimate):
    return (Decimal(variance) * 100 / Decimal(estimate)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def is_material(variance, estimate, pct_threshold, abs_threshold):
    """|variance| >= pct_threshold % of the estimate AND >= abs_threshold, exact (no rounding)."""
    over_abs = abs(variance) >= abs_threshold * 100  # variance is in cents, the threshold in currency units
    if estimate == 0:
        return over_abs  # no percentage exists: amount only
    return over_abs and abs(variance) * 100 >= estimate * pct_threshold


def classify(est_cents, actual_cents, usage, discount, unmodelled, pct_threshold, abs_threshold):
    """Return (status, action) for a comparable row."""
    variance = actual_cents - est_cents
    if est_cents == 0:
        if actual_cents == 0:
            return EXACT_MATCH, OK
        return NO_BASELINE, INVESTIGATE if is_material(variance, 0, pct_threshold, abs_threshold) else OK
    if variance == 0:
        return EXACT_MATCH, OK
    if not is_material(variance, est_cents, pct_threshold, abs_threshold):
        return WITHIN_TOLERANCE, OK
    # Largest absolute driver; ties resolve unmodelled > discount > usage (most actionable first).
    drivers = ((abs(unmodelled), 2, UNMODELLED_COST), (abs(discount), 1, DISCOUNT_DELTA), (abs(usage), 0, USAGE_DELTA))
    return max(drivers)[2], INVESTIGATE


def reconcile(estimate_path=DEFAULT_ESTIMATE, actual_path=DEFAULT_ACTUAL, mapping_path=DEFAULT_MAPPING,
              pct_threshold=DEFAULT_PCT_THRESHOLD, abs_threshold=DEFAULT_ABS_THRESHOLD):
    pct_threshold, abs_threshold = Decimal(pct_threshold), Decimal(abs_threshold)
    if pct_threshold < 0 or abs_threshold < 0:
        raise ValueError("thresholds must not be negative")
    est_currency, estimates = load_estimate(estimate_path)
    mapping = load_mapping(mapping_path)
    focus_rows, duplicates, excluded = load_focus(actual_path)
    sources = {"estimate": Path(estimate_path).name, "actual": Path(actual_path).name, "mapping": Path(mapping_path).name}
    data_source = f"{sources['estimate']} vs {sources['actual']}"

    for address in mapping["by_address"]:
        if address not in estimates:
            raise ValueError(f"mapping address {address} is not in the estimate")

    # Attribute FOCUS lines to mapped resources, or defer them as unmapped (never guessed).
    attributed = defaultdict(list)
    unmapped_actual = defaultdict(list)
    for row in focus_rows:
        m = mapping["by_resource"].get(row["resource_id"])
        if m is None:
            unmapped_actual[(row["resource_id"], "NOT_IN_MAPPING")].append(row)
        elif row["sub_account_id"] != m["sub_account_id"] or row["environment"] != m["environment"]:
            unmapped_actual[(row["resource_id"], "SCOPE_MISMATCH")].append(row)
        else:
            attributed[m["address"]].append(row)

    rows = []
    for address in sorted(estimates):
        est = estimates[address]
        m = mapping["by_address"].get(address)
        base = {"address": address, "resource_id": m["resource_id"] if m else None, "owner": m["owner"] if m else None,
                "currency": est_currency, "estimate_cents": est["cents"], "actual_cents": None, "variance_cents": None,
                "variance_pct": None, "usage_delta_cents": None, "discount_delta_cents": None, "unmodelled_cents": None,
                "actual_currencies": [], "actual_by_currency": {}, "data_source": data_source, "note": ""}
        lines = attributed.get(address, [])
        for r in lines:
            base["actual_by_currency"][r["currency"]] = base["actual_by_currency"].get(r["currency"], 0) + r["effective_cents"]
        if est["cents"] is None:
            rows.append(dict(base, status=INCOMPLETE_ESTIMATE, action=REVIEW, note="Infracost could not price this resource",
                             actual_cents=sum(r["effective_cents"] for r in lines) if len({r["currency"] for r in lines}) <= 1 else None,
                             actual_currencies=sorted({r["currency"] for r in lines})))
            continue
        if m is None:
            rows.append(dict(base, status=UNMAPPED_ESTIMATE, action=REVIEW, note="no entry in resource-mapping.json"))
            continue
        if not lines:
            rows.append(dict(base, status=UNMAPPED_ESTIMATE, action=REVIEW, note="mapped, but no FOCUS usage lines for this resource"))
            continue
        currencies = sorted({r["currency"] for r in lines})
        if currencies != [est_currency]:
            rows.append(dict(base, status=CURRENCY_MISMATCH, action=REVIEW, actual_currencies=currencies,
                             actual_cents=sum(r["effective_cents"] for r in lines) if len(currencies) == 1 else None,
                             note=f"estimate in {est_currency}, actual in {'/'.join(currencies)}; no FX conversion applied"))
            continue
        actual = sum(r["effective_cents"] for r in lines)
        base.update(actual_cents=actual, actual_currencies=currencies)
        if min(r["start"] for r in lines) > mapping["start"] or max(r["end"] for r in lines) < mapping["end"]:
            first = min(r["start"] for r in lines)
            rows.append(dict(base, status=PARTIAL_PERIOD, action=REVIEW,
                             variance_cents=actual - est["cents"],
                             note=f"actual covers {first.isoformat()} onward only, estimate is a full month; not comparable"))
            continue
        modelled = set(m["modelled_components"])
        mod_lines = [r for r in lines if r["component"] in modelled]
        usage = sum(r["list_cents"] for r in mod_lines) - est["cents"]
        discount = sum(r["effective_cents"] - r["list_cents"] for r in mod_lines)
        unmodelled = sum(r["effective_cents"] for r in lines if r["component"] not in modelled)
        variance = actual - est["cents"]
        assert usage + discount + unmodelled == variance
        status, action = classify(est["cents"], actual, usage, discount, unmodelled, pct_threshold, abs_threshold)
        rows.append(dict(base, status=status, action=action, variance_cents=variance,
                         variance_pct=None if est["cents"] == 0 else _pct(variance, est["cents"]),
                         usage_delta_cents=usage, discount_delta_cents=discount, unmodelled_cents=unmodelled,
                         note="no baseline: estimate is zero" if status == NO_BASELINE else ""))

    deferred_actual = []
    for (resource_id, reason), lines in sorted(unmapped_actual.items()):
        for currency in sorted({r["currency"] for r in lines}):
            part = [r for r in lines if r["currency"] == currency]
            deferred_actual.append({"resource_id": resource_id, "status": UNMAPPED_ACTUAL, "action": REVIEW,
                                    "currency": currency, "actual_cents": sum(r["effective_cents"] for r in part),
                                    "reason": reason, "lines": len(part)})

    report = {
        "period": mapping["period"], "commit_sha": mapping["commit_sha"], "deployment_id": mapping["deployment_id"],
        "estimate_currency": est_currency, "sources": sources,
        "thresholds": {"pct": str(pct_threshold), "abs": str(abs_threshold)},
        "rows": rows, "unmapped_actual": deferred_actual,
        "duplicates": [{"line_id": r["line_id"], "resource_id": r["resource_id"], "currency": r["currency"],
                        "effective_cents": r["effective_cents"]} for r in duplicates],
        "excluded_non_usage": [{"line_id": r["line_id"], "resource_id": r["resource_id"], "category": r["category"],
                                "currency": r["currency"], "effective_cents": r["effective_cents"]} for r in excluded],
    }
    report["totals"] = build_totals(report, estimates, focus_rows, pct_threshold, abs_threshold)
    report["reconciled"] = all(t["reconciled"] for t in report["totals"]["by_currency"].values()) and \
        report["totals"]["estimate_reconciled"]
    return report


def build_totals(report, estimates, focus_rows, pct_threshold, abs_threshold):
    """Compared + deferred must equal the source totals, per currency (independent recomputation)."""
    rows = report["rows"]
    compared = [r for r in rows if r["status"] in COMPARED]
    est_source = sum(e["cents"] for e in estimates.values() if e["cents"] is not None)
    est_compared = sum(r["estimate_cents"] for r in compared)
    est_deferred = sum(r["estimate_cents"] for r in rows if r["status"] not in COMPARED and r["estimate_cents"] is not None)
    totals = {"estimate_source_cents": est_source, "estimate_compared_cents": est_compared,
              "estimate_deferred_cents": est_deferred, "estimate_reconciled": est_source == est_compared + est_deferred}
    cmp_actual = sum(r["actual_cents"] for r in compared)
    cmp_var = cmp_actual - est_compared
    total_material = cmp_var != 0 and (est_compared == 0
                                       or is_material(cmp_var, est_compared, pct_threshold, abs_threshold))
    totals["compared"] = {"currency": report["estimate_currency"], "estimate_cents": est_compared,
                          "actual_cents": cmp_actual, "variance_cents": cmp_var,
                          "variance_pct": _pct(cmp_var, est_compared) if est_compared else None,
                          "action": INVESTIGATE if total_material else OK}
    by_currency = {}
    for currency in sorted({r["currency"] for r in focus_rows}):
        source = sum(r["effective_cents"] for r in focus_rows if r["currency"] == currency)
        in_compared = sum(r["actual_by_currency"].get(currency, 0) for r in compared)
        deferred = sum(r["actual_by_currency"].get(currency, 0) for r in rows if r["status"] not in COMPARED)
        deferred += sum(u["actual_cents"] for u in report["unmapped_actual"] if u["currency"] == currency)
        by_currency[currency] = {"source_cents": source, "compared_cents": in_compared, "deferred_cents": deferred,
                                 "reconciled": source == in_compared + deferred}
    totals["by_currency"] = by_currency
    return totals


# ------------------------------------------------------------------ output
def _money(cents, currency="USD", signed=False):
    if cents is None:
        return "n/a"
    sign = ("+" if cents > 0 else "-" if cents < 0 else "") if signed else ("-" if cents < 0 else "")
    return f"{sign}{abs(cents) / 100:,.2f} {currency}"


def _pct_txt(value):
    return "n/a" if value is None else f"{value:+.1f}%"


def write_csv(report, path):
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(CSV_COLUMNS)
        for r in report["rows"]:
            writer.writerow(["" if r[c] is None else r[c] for c in CSV_COLUMNS])
        for u in report["unmapped_actual"]:
            writer.writerow(["", u["resource_id"], "", u["currency"], "", u["actual_cents"], "", "", "", "", "",
                             UNMAPPED_ACTUAL, REVIEW, f"{report['sources']['actual']}", u["reason"]])


def render_markdown(report):
    cur = report["estimate_currency"]
    t = report["totals"]["compared"]
    lines = [
        "# Estimated vs. Actual Cost Reconciliation", "",
        f"*Illustrative sample. Period `{report['period']}`, estimate `{report['sources']['estimate']}`, actual "
        f"`{report['sources']['actual']}`, mapping `{report['sources']['mapping']}` (deployment "
        f"`{report['deployment_id']}`). Not an invoice.*", "",
        f"Variance = actual effective cost - estimate. A deviation is material when it is at least "
        f"{report['thresholds']['pct']}% of the estimate **and** at least {report['thresholds']['abs']} {cur}.", "",
        "## Compared resources", "",
        "| Resource | Owner | Estimate | Actual | Variance | % | Usage | Discount | Unmodelled | Status | Action |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- |"]
    for r in report["rows"]:
        if r["status"] not in COMPARED:
            continue
        lines.append(f"| `{r['address']}` | {r['owner']} | {_money(r['estimate_cents'], cur)} | {_money(r['actual_cents'], cur)} | "
                     f"{_money(r['variance_cents'], cur, True)} | {_pct_txt(r['variance_pct'])} | "
                     f"{_money(r['usage_delta_cents'], cur, True)} | {_money(r['discount_delta_cents'], cur, True)} | "
                     f"{_money(r['unmodelled_cents'], cur, True)} | **{r['status']}** | {r['action']} |")
    lines.append(f"| **Total compared** | | {_money(t['estimate_cents'], cur)} | {_money(t['actual_cents'], cur)} | "
                 f"{_money(t['variance_cents'], cur, True)} | {_pct_txt(t['variance_pct'])} | | | | | **{t['action']}** |")
    deferred = [r for r in report["rows"] if r["status"] not in COMPARED]
    lines += ["", "## Not compared (deferred, never netted into the totals above)", "",
              "| Resource | Owner | Estimate | Actual | Status | Why |", "| :--- | :--- | ---: | ---: | :--- | :--- |"]
    for r in deferred:
        actual = "n/a" if r["actual_cents"] is None else _money(r["actual_cents"], "/".join(r["actual_currencies"]) or cur)
        lines.append(f"| `{r['address']}` | {r['owner'] or 'n/a'} | {_money(r['estimate_cents'], cur)} | {actual} | "
                     f"**{r['status']}** | {r['note']} |")
    for u in report["unmapped_actual"]:
        lines.append(f"| `{u['resource_id']}` (FOCUS only) | n/a | n/a | {_money(u['actual_cents'], u['currency'])} | "
                     f"**{UNMAPPED_ACTUAL}** | {u['reason'].replace('_', ' ').lower()} ({u['lines']} line) |")
    lines += ["", "## Counted once", ""]
    for d in report["duplicates"]:
        lines.append(f"- Duplicate FOCUS line `{d['line_id']}` ({d['resource_id']}, {_money(d['effective_cents'], d['currency'])}) ignored.")
    for x in report["excluded_non_usage"]:
        lines.append(f"- Non-usage line `{x['line_id']}` ({x['category']}, {x['resource_id']}, "
                     f"{_money(x['effective_cents'], x['currency'])}) excluded from the comparison.")
    if not report["duplicates"] and not report["excluded_non_usage"]:
        lines.append("- No duplicate or non-usage lines.")
    lines += ["", "## Reconciliation to source", "",
              f"- Estimate ({cur}): source {_money(report['totals']['estimate_source_cents'], cur)} = compared "
              f"{_money(report['totals']['estimate_compared_cents'], cur)} + deferred "
              f"{_money(report['totals']['estimate_deferred_cents'], cur)} "
              f"[{'OK' if report['totals']['estimate_reconciled'] else 'MISMATCH'}]"]
    for currency, c in report["totals"]["by_currency"].items():
        lines.append(f"- Actual ({currency}): source {_money(c['source_cents'], currency)} = compared "
                     f"{_money(c['compared_cents'], currency)} + deferred {_money(c['deferred_cents'], currency)} "
                     f"[{'OK' if c['reconciled'] else 'MISMATCH'}]")
    return "\n".join(lines) + "\n"


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--estimate", type=Path, default=DEFAULT_ESTIMATE)
    p.add_argument("--actual", type=Path, default=DEFAULT_ACTUAL)
    p.add_argument("--mapping", type=Path, default=DEFAULT_MAPPING)
    p.add_argument("--output-md", type=Path)
    p.add_argument("--output-csv", type=Path)
    p.add_argument("--pct-threshold", type=Decimal, default=DEFAULT_PCT_THRESHOLD)
    p.add_argument("--abs-threshold", type=Decimal, default=DEFAULT_ABS_THRESHOLD)
    p.add_argument("--fail-on-investigate", action="store_true", help="Exit 1 if any row or the total is INVESTIGATE")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        report = reconcile(args.estimate, args.actual, args.mapping, args.pct_threshold, args.abs_threshold)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    markdown = render_markdown(report)
    if args.output_md:
        args.output_md.write_text(markdown, encoding="utf-8")
    if args.output_csv:
        write_csv(report, args.output_csv)
    print(markdown)
    if not report["reconciled"]:
        print("error: totals do not reconcile to the source files", file=sys.stderr)
        return 1
    if args.fail_on_investigate and (report["totals"]["compared"]["action"] == INVESTIGATE
                                     or any(r["action"] == INVESTIGATE for r in report["rows"])):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
