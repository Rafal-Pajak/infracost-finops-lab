# FOCUS 6-Month Showback & Trend Summary

*Auto-generated from `sample-focus-export-6m.csv` (`EffectiveCost`, `ChargeCategory=Usage`) by `showback_report.py`.*

```mermaid
xychart-beta
    title "6-Month Cloud Effective Cost Trend (USD)"
    x-axis ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"]
    y-axis "Effective Cost (USD)" 0 --> 350
    bar [278.00, 282.55, 289.70, 295.35, 327.55, 276.50]
    line [278.00, 282.55, 289.70, 295.35, 327.55, 276.50]
```

## Month-over-Month Anomalies

| Month | Prior Month | MoM Change | Classification |
| :--- | :--- | ---: | :--- |
| `2026-08` | `2026-07` | +1.6% | **NORMAL** |
| `2026-09` | `2026-08` | +2.5% | **NORMAL** |
| `2026-10` | `2026-09` | +2.0% | **NORMAL** |
| `2026-11` | `2026-10` | +10.9% | **NORMAL** |
| `2026-12` | `2026-11` | -15.6% | **NORMAL** |

## Granular Site & Resource Alerts

*Flags any site or resource line rising more than 25% MoM with an increase above $15.00, even when the account-wide total stays within ±20%.*

| Month | Level | Site | Site / Resource | Prior ($) | Current ($) | Delta ($) | MoM Change | Account-wide Class |
| :--- | :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| `2026-11` | Site | `SITE-WAW-02` | `SITE-WAW-02` | $61.50 | $90.90 | +$29.40 | +47.8% | NORMAL |
| `2026-11` | Resource | `SITE-WAW-02` | `vnet-waw-prod (Virtual Network)` | $20.40 | $49.80 | +$29.40 | +144.1% | NORMAL |

## Latest Period (2026-12) Showback Allocation

| Site ID | Direct Effective Cost ($) | Shared Network Pool ($) | Total Allocated ($) |
| :--- | ---: | ---: | ---: |
| `SITE-GDN-04` | $73.65 | $23.53 | **$97.18** |
| `SITE-KRK-01` | $66.95 | $17.51 | **$84.46** |
| `SITE-LDN-03` | $15.30 | $0.00 | **$15.30** |
| `SITE-WAW-02` | $60.60 | $18.96 | **$79.56** |

*Reconciliation [OK]: allocated total $276.50 = 2026-12 trend total $276.50 (shared pool $60.00 from non-site rows).*
