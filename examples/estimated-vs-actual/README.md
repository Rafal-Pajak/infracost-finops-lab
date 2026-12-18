# Estimated vs. Actual Cost Reconciliation

Compares an **Infracost estimate** with **FOCUS actual cost** and says *why* they differ: a wrong
estimate, different volume, a discount or price change, a cost the estimate never modelled, or data
that cannot be compared at all.

> **Illustrative sample data.** The estimate, FOCUS export and mapping here are invented. They are not
> a real Infracost run and not an invoice. Standard library only; no network, no cloud account.

## Flow

```mermaid
flowchart TD
    A["Infracost breakdown JSON<br/>(accepted PR)"] --> C["Explicit mapping<br/>address <-> ResourceId, account, environment"]
    B["FOCUS export<br/>(Usage lines)"] --> C
    C --> D{"Comparable?<br/>same currency, full period, mapped"}
    D -->|no| E["Deferred with a status<br/>(never netted into totals)"]
    D -->|yes| F["variance = actual effective - estimate"]
    F --> G["Split: usage + discount + unmodelled"]
    G --> H["Status + OK / INVESTIGATE, owner, data source"]
    E --> I["Reconcile to source totals per currency"]
    H --> I
```

1. **Identity** comes only from `resource-mapping.json` (1:1, validated). A FOCUS line is attributed to a
   resource only if its `ResourceId`, `SubAccountId` and `x_Environment` all match the mapping entry.
   There is no fuzzy or name-based matching.
2. **Money** is `Decimal`, converted per line to integer cents with `finops_core.dollars_to_cents()`
   (half-up). All variance arithmetic is exact integer cents.
3. **Counted once:** duplicate FOCUS line items (same `x_LineItemId`, same content) are dropped and listed;
   the same id with different content is an error; non-`Usage` lines (tax, purchases) are excluded and listed.
4. **Reconciliation:** per currency, `source total = compared + deferred`, and the report says `[OK]` or `[MISMATCH]`.

## Variance

`variance = actual_effective - estimated` and `variance_pct = variance / estimated`.

For every compared row the variance splits exactly:

```
variance = usage_delta + discount_delta + unmodelled
usage_delta    = list cost of modelled components - estimate
discount_delta = effective cost - list cost of modelled components   (commitments, credits)
unmodelled     = effective cost of components the estimate does not model (e.g. NAT data processing)
```

A deviation is **material** when it is at least **20% of the estimate and** at least **20 currency units**
(demonstration thresholds, `--pct-threshold` / `--abs-threshold`). Boundaries are inclusive and exact.

## Status taxonomy

| Status | Meaning | Action |
| :--- | :--- | :--- |
| `EXACT_MATCH` | Variance is zero | OK |
| `WITHIN_TOLERANCE` | Non-zero but not material | OK |
| `USAGE_DELTA` | Material; largest driver is usage/volume/price of modelled components | INVESTIGATE |
| `UNMODELLED_COST` | Material; largest driver is a component the estimate does not model | INVESTIGATE |
| `DISCOUNT_DELTA` | Material; largest driver is a commitment/credit | INVESTIGATE |
| `NO_BASELINE` | Estimate is zero: amount reported, **no percentage**; INVESTIGATE only if the amount reaches the absolute threshold | OK / INVESTIGATE |
| `UNMAPPED_ESTIMATE` | Estimate has no mapping, or the mapped resource has no usage lines | REVIEW |
| `UNMAPPED_ACTUAL` | FOCUS cost that maps to no estimate (not in mapping, or account/environment mismatch) | REVIEW |
| `CURRENCY_MISMATCH` | Actual currency differs from the estimate (or is mixed). **No FX conversion** is applied | REVIEW |
| `PARTIAL_PERIOD` | Actual does not cover the whole period the estimate assumes | REVIEW |
| `INCOMPLETE_ESTIMATE` | Infracost could not price the resource (`monthlyCost` is null), which is not the same as zero | REVIEW |

When the drivers tie, the status prefers `UNMODELLED_COST`, then `DISCOUNT_DELTA`, then `USAGE_DELTA`.
Every row carries its **owner** (from the mapping) and **data source** (estimate and FOCUS file names).

## Files

| File | Purpose |
| :--- | :--- |
| `sample-infracost-estimate.json` | Infracost-style breakdown, USD, two projects |
| `sample-focus-actual.csv` | FOCUS-style lines for the same period, including a duplicate, a tax line, a commitment discount, NAT data processing, a mid-month start, a EUR resource and an unmapped resource |
| `resource-mapping.json` | Explicit mapping, period, commit and deployment identifiers, owners |
| `reconcile_estimated_actual.py` | The reconciliation (module and CLI) |
| `test_reconcile_estimated_actual.py` | Unit tests |

## Run

```bash
python3 examples/estimated-vs-actual/reconcile_estimated_actual.py
python3 examples/estimated-vs-actual/reconcile_estimated_actual.py \
    --output-md /tmp/reconciliation.md --output-csv /tmp/reconciliation.csv
python3 examples/estimated-vs-actual/reconcile_estimated_actual.py --fail-on-investigate   # exit 1 if anything is INVESTIGATE
python3 -m unittest discover -s examples/estimated-vs-actual -v
```

Exit codes: `0` ok, `1` totals do not reconcile (or `--fail-on-investigate` triggered), `2` bad input.
