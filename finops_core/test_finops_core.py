"""Unit tests for the canonical CostRecord model and schema-validated adapters."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from finops_core import (  # noqa: E402
    CostRecord,
    SchemaValidationError,
    dollars_to_cents,
    load_focus_csv,
    load_infracost_json,
)


class TestCostRecordContract(unittest.TestCase):
    def test_dollars_to_cents_handles_exact_decimals_and_negatives(self):
        self.assertEqual(dollars_to_cents("19.99"), 1999)
        self.assertEqual(dollars_to_cents("-15.25"), -1525)
        self.assertEqual(dollars_to_cents(0), 0)
        self.assertEqual(dollars_to_cents("10.005"), 1001)

    def test_dollars_to_cents_rejects_invalid_or_missing_values(self):
        for bad in ("", "   ", None, "abc", "NaN", "Infinity"):
            with self.assertRaises(SchemaValidationError):
                dollars_to_cents(bad, "EffectiveCost")

    def test_rejects_unsupported_currency_and_empty_resource_id(self):
        with self.assertRaises(SchemaValidationError):
            CostRecord(
                source_type="focus_csv",
                billing_period="2026-10",
                provider="Azure",
                service="VM",
                resource_id="vm-1",
                effective_cents=100,
                billed_cents=100,
                currency="EUR",
            )
        with self.assertRaises(SchemaValidationError):
            CostRecord(
                source_type="focus_csv",
                billing_period="2026-10",
                provider="Azure",
                service="VM",
                resource_id="   ",
                effective_cents=100,
                billed_cents=100,
            )


class TestFocusAdapter(unittest.TestCase):
    def test_loads_multisite_sample_csv_with_x_prefixed_columns(self):
        sample = ROOT / "examples" / "azure-multisite-finops" / "sample-focus-export-6m.csv"
        records = load_focus_csv(sample)
        self.assertGreater(len(records), 0)
        self.assertTrue(all(r.source_type == "focus_csv" for r in records))
        self.assertTrue(all(r.currency == "USD" for r in records))
        shared = [r for r in records if r.is_shared]
        sites = [r for r in records if not r.is_shared]
        self.assertGreater(len(shared), 0)
        self.assertGreater(len(sites), 0)
        self.assertTrue(all(r.cost_center.startswith("CC-") for r in records))

    def test_loads_ai_k8s_sample_csv_with_unprefixed_columns_and_quantities(self):
        sample = ROOT / "examples" / "ai-k8s-unit-economics" / "sample-ai-k8s-focus-3m.csv"
        records = load_focus_csv(sample)
        self.assertGreater(len(records), 0)
        token_rows = [r for r in records if r.consumed_unit == "1k_tokens"]
        self.assertGreater(len(token_rows), 0)
        self.assertTrue(all(r.consumed_quantity > 0 for r in token_rows))

    def test_missing_required_column_raises_schema_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_csv = Path(tmp) / "bad.csv"
            bad_csv.write_text("BillingPeriodStart,ProviderName\n2026-01-01,AWS\n", encoding="utf-8")
            with self.assertRaises(SchemaValidationError):
                load_focus_csv(bad_csv)

    def test_invalid_billing_period_raises_schema_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad_csv = Path(tmp) / "bad_date.csv"
            bad_csv.write_text(
                "BillingPeriodStart,ProviderName,ServiceName,ResourceId,EffectiveCost,BilledCost\n"
                "Jan-2026,AWS,EC2,i-123,10.00,10.00\n",
                encoding="utf-8",
            )
            with self.assertRaises(SchemaValidationError):
                load_focus_csv(bad_csv)


class TestInfracostAdapter(unittest.TestCase):
    def test_loads_breakdown_and_fallback_projects_with_provider_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "infracost.json"
            payload = {
                "currency": "USD",
                "projects": [
                    {
                        "name": "aws-prod",
                        "breakdown": {
                            "resources": [
                                {"name": "aws_nat_gateway.nat", "monthlyCost": "63.96"},
                                {"name": "aws_vpc.main", "monthlyCost": None},
                            ]
                        },
                    },
                    {
                        "name": "azure-prod",
                        "resources": [
                            {"name": "azurerm_linux_virtual_machine.app", "monthly_cost": "35.04"},
                        ],
                    },
                ],
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
            records = load_infracost_json(path)
            self.assertEqual(len(records), 2)
            self.assertEqual(records[0].provider, "AWS")
            self.assertEqual(records[0].effective_cents, 6396)
            self.assertEqual(records[1].provider, "Azure")
            self.assertEqual(records[1].effective_cents, 3504)

    def test_rejects_non_usd_currency_in_infracost_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "eur.json"
            payload = {
                "currency": "EUR",
                "projects": [{"name": "eu", "breakdown": {"resources": [{"name": "aws_s3_bucket.b", "monthlyCost": "10"}]}}],
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(SchemaValidationError):
                load_infracost_json(path)

    def test_rejects_malformed_json_or_missing_projects(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text("{broken", encoding="utf-8")
            with self.assertRaises(SchemaValidationError):
                load_infracost_json(bad)

            no_proj = Path(tmp) / "no_proj.json"
            no_proj.write_text(json.dumps({"version": "0.2"}), encoding="utf-8")
            with self.assertRaises(SchemaValidationError):
                load_infracost_json(no_proj)


if __name__ == "__main__":
    unittest.main()
