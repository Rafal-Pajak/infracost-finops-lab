# Cost Avoidance Summary

*Auto-generated from [`cost-avoidance-ledger.json`](cost-avoidance-ledger.json) by `scripts/record_cost_avoidance.py`. Do not edit by hand.*

Cost avoidance is spend that was prevented before it reached the cloud bill. It does **not** appear on the invoice, so it is reported separately from Realised savings in the [Opportunity Register](opportunity-register.md). Annualised = monthly × 12 (see [Business Value & Tangible Benefits](business-value-and-tangible-benefits.md), Section 3).

**Total avoided: `$137.18/mo` (`$1,646.16/yr`) across 2 recorded changes.**

| PR | Resource | Baseline ($/mo) | Revised ($/mo) | Avoided ($/mo) | Avoided ($/yr) | Reason | Recorded |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |
| `lab-seed-gcp` | `google_compute_instance.app_vm` | $73.22 | $0.00 | **$73.22** | $878.64 | Seed example: GCP VM estimate caught by the Infracost PR gate; change not shipped as proposed *(illustrative seed)* | 2026-12-07 |
| `lab-seed-aws` | `aws_nat_gateway.nat` | $63.96 | $0.00 | **$63.96** | $767.52 | Seed example: AWS NAT Gateway estimate caught by the Infracost PR gate; change not shipped as proposed *(illustrative seed)* | 2026-12-07 |
