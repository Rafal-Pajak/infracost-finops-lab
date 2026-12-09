import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import showback_report as sr

HEADER = [
    "BillingPeriodStart", "ProviderName", "ServiceName", "ResourceId", "ChargeCategory",
    "BilledCost", "EffectiveCost", "x_CostCenter", "x_SiteID", "x_Environment", "x_ServiceTier",
]


def usage_row(month, service, site, eff, billed=None, category="Usage"):
    billed = eff if billed is None else billed
    return [f"{month}-01", "Azure", service, "res", category,
            f"{billed:.2f}", f"{eff:.2f}", "CC-1", site, "prod", "tier-1"]


class CsvTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_dir = Path(tmp.name)

    def write_csv(self, rows):
        path = self.tmp_dir / "export.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(HEADER)
            writer.writerows(rows)
        return path


class TestSiteShowback(CsvTestCase):
    def test_sites_discovered_from_data_excluding_shared_and_empty(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 10.0),
            usage_row("2026-01", "Virtual Machines", "SITE-B", 20.0),
            usage_row("2026-01", "Virtual Machines", "SHARED", 5.0),
            usage_row("2026-01", "Virtual Machines", "", 7.0),
        ])
        report = sr.build_report(path)
        self.assertEqual(report["sites"], ["SITE-A", "SITE-B"])
        # Shared / empty-site cost still counts toward the monthly total
        self.assertAlmostEqual(report["totals"]["2026-01"], 42.0)

    def test_new_site_is_picked_up_without_code_change(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 10.0),
            usage_row("2026-02", "Virtual Machines", "SITE-NEW-09", 10.0),
        ])
        self.assertEqual(sr.build_report(path)["sites"], ["SITE-A", "SITE-NEW-09"])

    def test_direct_cost_and_equal_shared_pool_split(self):
        # Shared pool (SHARED rows = 60.0) is split by Virtual Network cost: A = 30/40, B = 10/40
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 70.0),
            usage_row("2026-01", "Virtual Network", "SITE-A", 30.0),
            usage_row("2026-01", "Virtual Machines", "SITE-B", 5.0),
            usage_row("2026-01", "Virtual Network", "SITE-B", 10.0),
            usage_row("2026-01", "ExpressRoute", "SHARED", 60.0),
        ])
        report = sr.build_report(path)
        self.assertAlmostEqual(report["latest_direct"]["SITE-A"], 100.0)
        self.assertAlmostEqual(report["latest_direct"]["SITE-B"], 15.0)
        self.assertAlmostEqual(report["latest_shared"]["SITE-A"], 45.0)
        self.assertAlmostEqual(report["latest_shared"]["SITE-B"], 15.0)

    def test_shared_pool_is_derived_from_non_site_rows(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 10.0),
            usage_row("2026-01", "ExpressRoute", "SHARED", 36.0),
            usage_row("2026-01", "Azure Firewall", "", 24.0),
        ])
        report = sr.build_report(path)
        self.assertAlmostEqual(report["shared_pool"], 60.0)
        self.assertAlmostEqual(sum(report["latest_shared"].values()), 60.0)

    def test_shared_pool_is_fully_allocated(self):
        shares = sr.allocate_shared_pool({"A": 1.0, "B": 2.0, "C": 3.0}, ["A", "B", "C"], 60.0)
        self.assertAlmostEqual(sum(shares.values()), 60.0)

    def test_pool_split_keeps_exact_cents_with_largest_remainder(self):
        # 10.00 across three equal sites cannot split evenly; the cent goes to one site.
        shares = sr.allocate_shared_pool({"A": 1.0, "B": 1.0, "C": 1.0}, ["A", "B", "C"], 10.0)
        self.assertEqual(sorted(shares.values()), [3.33, 3.33, 3.34])
        self.assertEqual(round(sum(shares.values()), 2), 10.00)

    def test_site_without_network_cost_gets_no_share(self):
        shares = sr.allocate_shared_pool({"A": 10.0}, ["A", "B"], 60.0)
        self.assertAlmostEqual(shares["A"], 60.0)
        self.assertEqual(shares["B"], 0.0)

    def test_no_network_cost_falls_back_to_direct_cost(self):
        shares = sr.allocate_shared_pool({}, ["A", "B"], 60.0, site_direct={"A": 30.0, "B": 10.0})
        self.assertEqual(shares, {"A": 45.0, "B": 15.0})

    def test_no_cost_at_all_splits_equally(self):
        self.assertEqual(sr.allocate_shared_pool({}, ["A", "B"], 60.0), {"A": 30.0, "B": 30.0})

    def test_shared_cost_without_any_site_raises(self):
        path = self.write_csv([usage_row("2026-01", "ExpressRoute", "SHARED", 60.0)])
        with self.assertRaises(ValueError):
            sr.build_report(path)

    def test_empty_csv_raises(self):
        path = self.write_csv([usage_row("2026-01", "Virtual Machines", "SITE-A", 1.0,
                                         category="Purchase")])
        with self.assertRaises(ValueError):
            sr.build_report(path)


class TestReconciliation(CsvTestCase):
    def test_table_total_equals_trend_total_for_latest_month(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 70.0),
            usage_row("2026-01", "Virtual Network", "SITE-A", 30.0),
            usage_row("2026-01", "Virtual Machines", "SITE-B", 5.0),
            usage_row("2026-01", "Virtual Network", "SITE-B", 10.0),
            usage_row("2026-01", "ExpressRoute", "SHARED", 36.0),
            usage_row("2026-01", "Azure Firewall", "SHARED", 24.0),
        ])
        report = sr.build_report(path)
        table_total = sum(report["latest_direct"][s] + report["latest_shared"][s]
                          for s in report["sites"])
        self.assertAlmostEqual(table_total, report["totals"]["2026-01"], places=2)
        self.assertTrue(report["reconciled"])

    def test_reconciles_when_no_site_has_network_cost(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 10.0),
            usage_row("2026-01", "Virtual Machines", "SITE-B", 20.0),
            usage_row("2026-01", "ExpressRoute", "SHARED", 7.0),
        ])
        report = sr.build_report(path)
        self.assertTrue(report["reconciled"])
        self.assertAlmostEqual(report["table_total"], 37.0)

    def test_sample_export_reconciles(self):
        report = sr.build_report(sr.DEFAULT_CSV_PATH)
        self.assertTrue(report["reconciled"])
        self.assertAlmostEqual(report["shared_pool"], 60.0)
        self.assertAlmostEqual(report["table_total"], report["totals"][report["latest"]], places=2)

    def test_markdown_states_reconciliation(self):
        md = sr.render_markdown(sr.build_report(sr.DEFAULT_CSV_PATH))
        self.assertIn("Reconciliation [OK]: allocated total $276.50 = 2026-12 trend total $276.50", md)


class TestMoMAnomalies(CsvTestCase):
    def test_spike_above_20_percent_is_flagged(self):
        self.assertEqual(sr.classify_mom(100.0, 120.1), (0.201, sr.LABEL_SPIKE))

    def test_increase_below_20_percent_is_normal(self):
        self.assertEqual(sr.classify_mom(100.0, 119.9)[1], sr.LABEL_NORMAL)
        self.assertEqual(sr.classify_mom(100.0, 113.7)[1], sr.LABEL_NORMAL)

    def test_exactly_20_percent_is_not_a_spike(self):
        self.assertEqual(sr.classify_mom(100.0, 120.0)[1], sr.LABEL_NORMAL)

    def test_decrease_beyond_20_percent_is_savings(self):
        self.assertEqual(sr.classify_mom(100.0, 79.9)[1], sr.LABEL_SAVINGS)

    def test_decrease_within_20_percent_is_normal(self):
        self.assertEqual(sr.classify_mom(100.0, 80.0)[1], sr.LABEL_NORMAL)
        self.assertEqual(sr.classify_mom(100.0, 95.0)[1], sr.LABEL_NORMAL)

    def test_no_baseline_is_normal_without_pct(self):
        self.assertEqual(sr.classify_mom(0.0, 50.0), (None, sr.LABEL_NORMAL))

    def test_full_report_flags_each_transition(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 100.0),
            usage_row("2026-02", "Virtual Machines", "SITE-A", 125.0),  # +25% spike
            usage_row("2026-03", "Virtual Machines", "SITE-A", 99.0),   # -20.8% savings
            usage_row("2026-04", "Virtual Machines", "SITE-A", 95.0),   # -4% normal
        ])
        labels = {e["month"]: e["label"] for e in sr.build_report(path)["mom"]}
        self.assertEqual(labels, {
            "2026-02": sr.LABEL_SPIKE,
            "2026-03": sr.LABEL_SAVINGS,
            "2026-04": sr.LABEL_NORMAL,
        })

    def test_sample_export_flags_expected_months(self):
        report = sr.build_report(sr.DEFAULT_CSV_PATH)
        labels = {e["month"]: e["label"] for e in report["mom"]}
        # With SHARED rows included: 2026-11 is +10.9% overall, 2026-12 is -15.6% (both within 20%)
        self.assertEqual(labels["2026-11"], sr.LABEL_NORMAL)
        self.assertEqual(labels["2026-12"], sr.LABEL_NORMAL)
        self.assertEqual(report["sites"], ["SITE-GDN-04", "SITE-KRK-01", "SITE-LDN-03", "SITE-WAW-02"])


class TestGranularAnomalies(CsvTestCase):
    def test_needs_both_percent_and_dollar_threshold(self):
        self.assertTrue(sr.classify_granular(20.0, 35.01)[2])
        self.assertFalse(sr.classify_granular(20.0, 35.0)[2])   # delta exactly $15.00
        self.assertFalse(sr.classify_granular(100.0, 125.0)[2])  # exactly +25%
        self.assertFalse(sr.classify_granular(2.0, 10.0)[2])     # +400% but only $8
        self.assertFalse(sr.classify_granular(100.0, 80.0)[2])   # decreases never alert

    def test_no_baseline_never_alerts(self):
        self.assertEqual(sr.classify_granular(0.0, 50.0), (None, 50.0, False))

    def test_resource_spike_is_caught_while_account_total_is_normal(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Network", "SITE-A", 20.0),
            usage_row("2026-01", "Virtual Machines", "SITE-B", 180.0),
            usage_row("2026-02", "Virtual Network", "SITE-A", 50.0),   # +150%, +$30
            usage_row("2026-02", "Virtual Machines", "SITE-B", 180.0),
        ])
        report = sr.build_report(path)
        self.assertEqual(report["mom"][0]["label"], sr.LABEL_NORMAL)  # +15% account-wide
        levels = {a["level"] for a in report["granular_alerts"]}
        self.assertEqual(levels, {sr.LEVEL_SITE, sr.LEVEL_RESOURCE})
        alert = next(a for a in report["granular_alerts"] if a["level"] == sr.LEVEL_RESOURCE)
        self.assertEqual(alert["site"], "SITE-A")
        self.assertEqual(alert["account_label"], sr.LABEL_NORMAL)
        self.assertAlmostEqual(alert["delta"], 30.0)

    def test_stable_and_small_lines_raise_no_alert(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 100.0),
            usage_row("2026-01", "Key Vault", "SITE-A", 2.0),
            usage_row("2026-02", "Virtual Machines", "SITE-A", 105.0),
            usage_row("2026-02", "Key Vault", "SITE-A", 9.0),  # +350% but only +$7
        ])
        self.assertEqual(sr.build_report(path)["granular_alerts"], [])

    def test_shared_pool_resources_alert_but_not_as_a_site(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 100.0),
            usage_row("2026-01", "Azure Firewall", "SHARED", 20.0),
            usage_row("2026-02", "Virtual Machines", "SITE-A", 100.0),
            usage_row("2026-02", "Azure Firewall", "SHARED", 50.0),
        ])
        alerts = sr.build_report(path)["granular_alerts"]
        self.assertEqual([a["level"] for a in alerts], [sr.LEVEL_RESOURCE])

    def test_sample_export_catches_november_vnet_waw_prod(self):
        report = sr.build_report(sr.DEFAULT_CSV_PATH)
        nov = [a for a in report["granular_alerts"] if a["month"] == "2026-11"]
        res = next(a for a in nov if a["level"] == sr.LEVEL_RESOURCE)
        self.assertIn("vnet-waw-prod", res["name"])
        self.assertAlmostEqual(res["prev_cost"], 20.40)
        self.assertAlmostEqual(res["cur_cost"], 49.80)
        self.assertEqual(res["account_label"], sr.LABEL_NORMAL)
        self.assertTrue(any(a["level"] == sr.LEVEL_SITE and a["site"] == "SITE-WAW-02" for a in nov))

    def test_markdown_has_granular_section(self):
        md = sr.render_markdown(sr.build_report(sr.DEFAULT_CSV_PATH))
        self.assertIn("## Granular Site & Resource Alerts", md)
        self.assertIn("vnet-waw-prod", md)

    def test_markdown_states_when_no_alerts(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 100.0),
            usage_row("2026-02", "Virtual Machines", "SITE-A", 101.0),
        ])
        self.assertIn("No granular site or resource alerts", sr.render_markdown(sr.build_report(path)))


class TestDynamicYAxis(CsvTestCase):
    def test_upper_bound_rounds_up_strictly_above_max(self):
        self.assertEqual(sr.y_axis_upper_bound(327.55), 350)
        self.assertEqual(sr.y_axis_upper_bound(250.0), 300)
        self.assertEqual(sr.y_axis_upper_bound(49.99), 50)
        self.assertEqual(sr.y_axis_upper_bound(0.0), 50)

    def test_markdown_uses_computed_axis_bound(self):
        path = self.write_csv([usage_row("2026-01", "Virtual Machines", "SITE-A", 80.0)])
        md = sr.render_markdown(sr.build_report(path))
        self.assertIn('y-axis "Effective Cost (USD)" 0 --> 100', md)

    def test_sample_report_axis_is_350(self):
        md = sr.render_markdown(sr.build_report(sr.DEFAULT_CSV_PATH))
        self.assertIn('y-axis "Effective Cost (USD)" 0 --> 350', md)


class TestInputNotMutated(CsvTestCase):
    def test_csv_row_dicts_are_not_modified(self):
        path = self.write_csv([usage_row("2026-01", "Virtual Machines", "SITE-A", 10.0)])
        captured = []
        real_reader = csv.DictReader

        class SpyReader(real_reader):
            def __next__(self):
                row = super().__next__()
                captured.append(row)
                return row

        with mock.patch.object(sr.csv, "DictReader", SpyReader):
            records = sr.parse_rows(path)

        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0]["EffectiveCost"], "10.00")  # still the raw string
        self.assertNotIn("Month", captured[0])
        self.assertIsInstance(records[0]["effective"], float)


class TestRegressionEdgeCases(CsvTestCase):
    def test_negative_credit_row_reconciles_to_the_cent(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 100.00),
            usage_row("2026-01", "Virtual Machines", "SITE-A", -15.25),
            usage_row("2026-01", "Virtual Network", "SHARED", 20.00),
        ])
        report = sr.build_report(path)
        self.assertTrue(report["reconciled"])
        self.assertEqual(report["table_total"], 104.75)
        self.assertEqual(report["latest_shared"]["SITE-A"], 20.00)

    def test_multiple_resources_per_site_sum_before_pool_allocation(self):
        row1 = usage_row("2026-01", "Virtual Network", "SITE-A", 30.00)
        row1[3] = "vnet-1"
        row2 = usage_row("2026-01", "Virtual Network", "SITE-A", 30.00)
        row2[3] = "vnet-2"
        row3 = usage_row("2026-01", "Virtual Network", "SITE-B", 20.00)
        row3[3] = "vnet-3"
        row4 = usage_row("2026-01", "Virtual Network", "SHARED", 40.00)
        row4[3] = "hub-gw"
        path = self.write_csv([row1, row2, row3, row4])
        report = sr.build_report(path)
        self.assertEqual(report["latest_shared"], {"SITE-A": 30.00, "SITE-B": 10.00})
        self.assertTrue(report["reconciled"])

    def test_whitespace_and_mixed_case_site_ids_are_normalized(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", " site-a ", 50.00),
            usage_row("2026-01", "Virtual Network", " Shared ", 10.00),
        ])
        report = sr.build_report(path)
        self.assertEqual(report["sites"], ["site-a"])
        self.assertEqual(report["shared_pool"], 10.00)
        self.assertTrue(report["reconciled"])

    def test_markdown_renders_savings_classification(self):
        path = self.write_csv([
            usage_row("2026-01", "Virtual Machines", "SITE-A", 200.00),
            usage_row("2026-02", "Virtual Machines", "SITE-A", 140.00),
        ])
        md = sr.render_markdown(sr.build_report(path))
        self.assertIn(sr.LABEL_SAVINGS, md)
        self.assertIn("-30.0%", md)


if __name__ == "__main__":
    unittest.main()
