import csv
import tempfile
import unittest
from pathlib import Path

import unit_economics_report as ue

FOCUS_HEADER = [
    "BillingPeriodStart", "ProviderName", "ServiceName", "ResourceId", "ChargeCategory",
    "BilledCost", "EffectiveCost", "ConsumedQuantity", "ConsumedUnit", "CostCenter",
    "ProductDomain", "Environment", "Tier",
]
TELEMETRY_HEADER = ["BillingPeriodStart", "ProductDomain", "ActiveTenants",
                    "ProcessedTransactions", "AiInferences"]


def node_row(month, domain, eff, billed=None, category="Usage"):
    billed = eff if billed is None else billed
    return [f"{month}-01", "AWS", "Amazon EC2", f"eks/ng-{domain}", category,
            f"{billed:.2f}", f"{eff:.2f}", "100", "Hours", "CC-1", domain, "prod", "tier-1"]


def shared_row(month, eff, domain="SHARED-CONTROL-PLANE"):
    return [f"{month}-01", "AWS", "Amazon EKS", "eks/control-plane", "Usage",
            f"{eff:.2f}", f"{eff:.2f}", "730", "Hours", "CC-0", domain, "prod", "tier-1"]


def ai_row(month, domain, eff, tokens_k, service="Amazon Bedrock"):
    return [f"{month}-01", "AWS", service, "bedrock/model", "Usage",
            f"{eff:.2f}", f"{eff:.2f}", str(tokens_k), "1k_tokens", "CC-1", domain, "prod", "tier-1"]


def tel_row(month, domain, tenants=10, txns=1000, inferences=0):
    return [f"{month}-01", domain, tenants, txns, inferences]


class CsvTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def write(self, name, header, rows):
        path = self.dir / name
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(header)
            writer.writerows(rows)
        return path

    def report(self, focus_rows, tel_rows):
        return ue.build_report(self.write("focus.csv", FOCUS_HEADER, focus_rows),
                               self.write("tel.csv", TELEMETRY_HEADER, tel_rows))


class TestSharedPoolAllocation(unittest.TestCase):
    def test_shares_sum_to_pool_to_the_cent(self):
        shares = ue.allocate_cents(10000, ["a", "b", "c"], {"a": 1, "b": 1, "c": 1})
        self.assertEqual(sum(shares.values()), 10000)
        self.assertEqual(sorted(shares.values()), [3333, 3333, 3334])

    def test_split_is_proportional_to_weights(self):
        self.assertEqual(ue.allocate_cents(1000, ["a", "b"], {"a": 3, "b": 1}), {"a": 750, "b": 250})

    def test_zero_weights_fall_back_to_equal_split(self):
        self.assertEqual(ue.allocate_cents(1000, ["a", "b"], {}), {"a": 500, "b": 500})

    def test_domain_without_weight_gets_no_share(self):
        self.assertEqual(ue.allocate_cents(1000, ["a", "b"], {"a": 5}), {"a": 1000, "b": 0})

    def test_pool_without_domains_raises(self):
        with self.assertRaises(ValueError):
            ue.allocate_cents(100, [], {})
        self.assertEqual(ue.allocate_cents(0, [], {}), {})


class TestReconciliation(CsvTestCase):
    def test_dedicated_plus_allocated_equals_total_effective(self):
        r = self.report(
            [node_row("2026-01", "a", 333.33), node_row("2026-01", "b", 111.11),
             shared_row("2026-01", 100.01), ai_row("2026-01", "a", 12.34, 500)],
            [tel_row("2026-01", "a"), tel_row("2026-01", "b")],
        )
        m = r["by_month"]["2026-01"]
        self.assertTrue(m["reconciled"])
        self.assertEqual(m["allocated_total"], m["effective_total"])
        self.assertEqual(m["effective_total"], 55679)
        self.assertEqual(sum(d["allocated"] for d in m["domains"].values()), m["shared_pool"])

    def test_sample_export_reconciles_every_month(self):
        r = ue.build_report()
        self.assertTrue(r["reconciled"])
        for m in r["months"]:
            self.assertEqual(r["by_month"][m]["allocated_total"], r["by_month"][m]["effective_total"])

    def test_effective_and_billed_are_kept_apart(self):
        r = self.report([node_row("2026-01", "a", 90.0, billed=100.0)], [tel_row("2026-01", "a")])
        m = r["by_month"]["2026-01"]
        self.assertEqual((m["effective_total"], m["billed_total"]), (9000, 10000))

    def test_non_usage_rows_are_ignored(self):
        r = self.report([node_row("2026-01", "a", 50.0), node_row("2026-01", "a", 999.0, category="Tax")],
                        [tel_row("2026-01", "a")])
        self.assertEqual(r["by_month"]["2026-01"]["effective_total"], 5000)

    def test_empty_focus_raises(self):
        with self.assertRaises(ValueError):
            self.report([], [])


class TestKubernetesControlPlaneAllocation(CsvTestCase):
    def test_pool_is_split_by_dedicated_node_cost(self):
        r = self.report(
            [node_row("2026-01", "a", 300.0), node_row("2026-01", "b", 100.0),
             shared_row("2026-01", 40.0)],
            [tel_row("2026-01", "a"), tel_row("2026-01", "b")],
        )
        doms = r["by_month"]["2026-01"]["domains"]
        self.assertEqual(doms["a"]["allocated"], 3000)
        self.assertEqual(doms["b"]["allocated"], 1000)

    def test_ai_spend_does_not_attract_shared_cost(self):
        # Domain b only has LLM spend and no nodes, so it gets no share of the control plane.
        r = self.report(
            [node_row("2026-01", "a", 100.0), ai_row("2026-01", "b", 500.0, 1000),
             shared_row("2026-01", 20.0)],
            [tel_row("2026-01", "a"), tel_row("2026-01", "b")],
        )
        doms = r["by_month"]["2026-01"]["domains"]
        self.assertEqual((doms["a"]["allocated"], doms["b"]["allocated"]), (2000, 0))

    def test_empty_domain_row_counts_as_shared_pool(self):
        r = self.report([node_row("2026-01", "a", 100.0), shared_row("2026-01", 10.0, domain="")],
                        [tel_row("2026-01", "a")])
        self.assertEqual(r["domains"], ["a"])
        self.assertEqual(r["by_month"]["2026-01"]["shared_pool"], 1000)

    def test_domains_are_discovered_from_data(self):
        r = self.report([node_row("2026-01", "zeta", 10.0), node_row("2026-01", "alpha", 10.0)],
                        [tel_row("2026-01", "zeta"), tel_row("2026-01", "alpha")])
        self.assertEqual(r["domains"], ["alpha", "zeta"])


class TestUnitCosts(CsvTestCase):
    def test_all_unit_costs(self):
        r = self.report(
            [node_row("2026-01", "a", 900.0), shared_row("2026-01", 100.0),
             ai_row("2026-01", "a", 40.0, 10000)],
            [tel_row("2026-01", "a", tenants=20, txns=500000, inferences=8000)],
        )
        u = r["by_month"]["2026-01"]["domains"]["a"]["unit"]
        self.assertAlmostEqual(u["per_tenant"], 1040.0 / 20)  # $1,040 total
        self.assertAlmostEqual(u["per_1k_txn"], 1040.0 / 500000 * 1000)
        self.assertAlmostEqual(u["ai_per_1k_inf"], 40.0 / 8000 * 1000)       # $5.00
        self.assertAlmostEqual(u["per_1k_tokens"], 40.0 / 10000)

    def test_missing_denominators_give_none(self):
        u = ue.unit_costs(10000, 0, 0.0, {"ActiveTenants": 0, "ProcessedTransactions": 100, "AiInferences": 0})
        self.assertIsNone(u["per_tenant"])
        self.assertIsNone(u["ai_per_1k_inf"])
        self.assertIsNone(u["per_1k_tokens"])
        self.assertAlmostEqual(u["per_1k_txn"], 1000.0)
        self.assertIsNone(ue.unit_costs(100, 0, 0.0, None)["per_1k_txn"])

    def test_missing_telemetry_does_not_crash_report(self):
        r = self.report([node_row("2026-01", "a", 10.0)], [])
        self.assertIsNone(r["by_month"]["2026-01"]["domains"]["a"]["unit"]["per_tenant"])

    def test_total_ai_unit_cost_sums_domains_and_has_no_cross_domain_tenant_cost(self):
        r = self.report(
            [ai_row("2026-01", "a", 10.0, 100), ai_row("2026-01", "b", 30.0, 100, service="Azure OpenAI")],
            [tel_row("2026-01", "a", inferences=1000), tel_row("2026-01", "b", inferences=3000)],
        )
        u = r["by_month"]["2026-01"]["unit"]
        self.assertAlmostEqual(u["ai_per_1k_inf"], 10.0)
        self.assertAlmostEqual(u["per_1k_tokens"], 0.2)
        self.assertIsNone(u["per_tenant"])


class TestSpendClassification(unittest.TestCase):
    def test_good_spend_when_spend_rises_and_unit_cost_falls(self):
        spend, unit, label = ue.classify_spend(100.0, 130.0, 1000, 2000)
        self.assertEqual((spend, label), (0.3, ue.LABEL_GOOD))
        self.assertLess(unit, 0)

    def test_good_spend_when_unit_cost_exactly_flat(self):
        self.assertEqual(ue.classify_spend(100.0, 120.0, 1000, 1200)[2], ue.LABEL_GOOD)

    def test_bad_spend_when_unit_cost_rises_over_10_percent(self):
        spend, unit, label = ue.classify_spend(100.0, 130.0, 1000, 1100)
        self.assertEqual(label, ue.LABEL_BAD)
        self.assertGreater(unit, 0.10)

    def test_exactly_10_percent_unit_cost_rise_is_not_bad(self):
        self.assertEqual(ue.classify_spend(100.0, 110.0, 1000, 1000)[2], ue.LABEL_NORMAL)

    def test_small_unit_cost_rise_is_normal(self):
        self.assertEqual(ue.classify_spend(100.0, 108.0, 1000, 1030)[2], ue.LABEL_NORMAL)

    def test_optimized_when_spend_falls_and_volume_holds(self):
        self.assertEqual(ue.classify_spend(100.0, 90.0, 1000, 1000)[2], ue.LABEL_OPTIMIZED)

    def test_optimized_when_spend_falls_and_volume_grows(self):
        self.assertEqual(ue.classify_spend(100.0, 90.0, 1000, 1200)[2], ue.LABEL_OPTIMIZED)

    def test_spend_and_volume_both_falling_is_normal(self):
        self.assertEqual(ue.classify_spend(100.0, 90.0, 1000, 800)[2], ue.LABEL_NORMAL)

    def test_flat_spend_is_normal(self):
        self.assertEqual(ue.classify_spend(100.0, 100.0, 1000, 2000)[2], ue.LABEL_NORMAL)

    def test_no_baseline_or_volume_is_insufficient_data(self):
        self.assertEqual(ue.classify_spend(0.0, 10.0, 100, 100)[2], ue.LABEL_NO_DATA)
        self.assertEqual(ue.classify_spend(100.0, 110.0, 0, 100)[2], ue.LABEL_NO_DATA)
        self.assertEqual(ue.classify_spend(100.0, 110.0, 100, 0)[2], ue.LABEL_NO_DATA)


class TestDomainTransitions(CsvTestCase):
    def test_each_domain_is_judged_on_its_own_driver(self):
        # search-ai is judged on AI inferences, not on transactions.
        r = self.report(
            [node_row("2026-01", "search-ai", 100.0), node_row("2026-02", "search-ai", 130.0)],
            [tel_row("2026-01", "search-ai", txns=1000, inferences=1000),
             tel_row("2026-02", "search-ai", txns=1000, inferences=2000)],
        )
        t = r["transitions"][0]
        self.assertEqual((t["driver"], t["label"]), ("AiInferences", ue.LABEL_GOOD))

    def test_unknown_domain_uses_default_driver(self):
        r = self.report(
            [node_row("2026-01", "new-dom", 100.0), node_row("2026-02", "new-dom", 150.0)],
            [tel_row("2026-01", "new-dom", txns=1000), tel_row("2026-02", "new-dom", txns=1100)],
        )
        t = r["transitions"][0]
        self.assertEqual((t["driver"], t["label"]), (ue.DEFAULT_DRIVER, ue.LABEL_BAD))

    def test_sample_export_tells_the_intended_story(self):
        r = ue.build_report()
        labels = {(t["month"], t["domain"]): t["label"] for t in r["transitions"]}
        self.assertEqual(labels[("2026-11", "search-ai")], ue.LABEL_GOOD)
        self.assertEqual(labels[("2026-12", "search-ai")], ue.LABEL_GOOD)
        self.assertEqual(labels[("2026-11", "checkout")], ue.LABEL_GOOD)
        self.assertEqual(labels[("2026-11", "analytics")], ue.LABEL_OPTIMIZED)
        self.assertEqual(labels[("2026-12", "analytics")], ue.LABEL_BAD)

    def test_sample_export_total_spend_rises_while_unit_cost_falls(self):
        r = ue.build_report()
        first, last = r["by_month"][r["months"][0]], r["by_month"][r["months"][-1]]
        self.assertGreater(last["effective_total"], first["effective_total"])
        self.assertLess(last["unit"]["per_1k_txn"], first["unit"]["per_1k_txn"])
        self.assertLess(last["unit"]["ai_per_1k_inf"], first["unit"]["ai_per_1k_inf"])
        self.assertLess(last["unit"]["per_1k_tokens"], first["unit"]["per_1k_tokens"])


class TestMarkdown(unittest.TestCase):
    def test_sections_and_reconciliation_present(self):
        md = ue.render_markdown(ue.build_report())
        for heading in ("## Total Spend vs. Unit Cost", "## Month-over-Month Spend Classification",
                        "## Unit Costs by Product Domain", "## Reconciliation"):
            self.assertIn(heading, md)
        self.assertIn("Reconciliation [OK] 2026-12", md)
        self.assertIn("```mermaid", md)
        self.assertIn(ue.LABEL_BAD, md)

    def test_committed_summary_is_up_to_date(self):
        self.assertEqual(ue.DEFAULT_MD_PATH.read_text(encoding="utf-8"),
                         ue.render_markdown(ue.build_report()))


class TestMain(CsvTestCase):
    def test_main_writes_report_and_returns_zero(self):
        out = self.dir / "out.md"
        self.assertEqual(ue.main(["--output", str(out)]), 0)
        self.assertIn("# AI & Shared Kubernetes Unit Economics Summary", out.read_text(encoding="utf-8"))


class TestRegressionEdgeCases(CsvTestCase):
    def test_zero_token_quantity_with_ai_cost_returns_none_without_error(self):
        report = self.report(
            [ai_row("2026-01", "search-ai", 50.00, tokens_k=0)],
            [tel_row("2026-01", "search-ai", tenants=10, txns=1000, inferences=500)],
        )
        dom = report["by_month"]["2026-01"]["domains"]["search-ai"]
        self.assertIsNone(dom["unit"]["per_1k_tokens"])
        self.assertAlmostEqual(dom["unit"]["ai_per_1k_inf"], 100.00)

    def test_negative_credit_adjustment_reconciles_to_the_cent(self):
        report = self.report(
            [
                node_row("2026-01", "checkout", 120.00),
                node_row("2026-01", "checkout", -19.99),
                shared_row("2026-01", 30.00),
            ],
            [tel_row("2026-01", "checkout", tenants=5, txns=2000, inferences=0)],
        )
        self.assertTrue(report["reconciled"])
        self.assertEqual(report["by_month"]["2026-01"]["effective_total"], 13001)

    def test_equal_split_in_full_report_when_no_domain_has_node_cost(self):
        rds_row = node_row("2026-01", "checkout", 80.00)
        rds_row[2] = "Amazon RDS"
        s3_row = node_row("2026-01", "analytics", 40.00)
        s3_row[2] = "Amazon S3"
        report = self.report([rds_row, s3_row, shared_row("2026-01", 10.01)], [])
        m = report["by_month"]["2026-01"]
        self.assertEqual(m["domains"]["analytics"]["allocated"] + m["domains"]["checkout"]["allocated"], 1001)
        self.assertTrue(m["reconciled"])

    def test_multi_month_missing_telemetry_classifies_as_insufficient_data(self):
        report = self.report(
            [node_row("2026-01", "checkout", 100.00), node_row("2026-02", "checkout", 150.00)],
            [],
        )
        self.assertEqual(len(report["transitions"]), 1)
        self.assertEqual(report["transitions"][0]["label"], ue.LABEL_NO_DATA)


if __name__ == "__main__":
    unittest.main()


class TestTokenomicsCost(unittest.TestCase):
    P_IN, P_CACHED, P_OUT, P_REASON = 3e-6, 3e-7, 15e-6, 12e-6

    def cost(self, i, c, o, r):
        return ue.calculate_tokenomics_cost(i, c, o, r, self.P_IN, self.P_CACHED,
                                            self.P_OUT, self.P_REASON)

    def test_only_input(self):
        # 1,000,000 x $3/1M = $3.00
        self.assertAlmostEqual(self.cost(1_000_000, 0, 0, 0), 3.00, places=9)

    def test_cache_hit_lowers_cost(self):
        # 100k x 3e-6 + 900k x 3e-7 = 0.30 + 0.27 = $0.57 (vs $3.00 with no cache)
        cached = self.cost(100_000, 900_000, 0, 0)
        self.assertAlmostEqual(cached, 0.57, places=9)
        self.assertLess(cached, self.cost(1_000_000, 0, 0, 0))

    def test_reasoning_without_output_uses_own_rate(self):
        # 1,000 x 3e-6 + 20,000 x 12e-6 = 0.003 + 0.240 = $0.243
        self.assertAlmostEqual(self.cost(1_000, 0, 0, 20_000), 0.243, places=9)

    def test_missing_data_is_none_not_zero(self):
        self.assertIsNone(self.cost(1_000, 0, None, 0))
        self.assertIsNone(ue.calculate_tokenomics_cost(1_000, 0, 0, 0, self.P_IN, self.P_CACHED,
                                                       None, self.P_REASON))
        self.assertIsNot(self.cost(None, None, None, None), 0.0)
        parts = ue.tokenomics_cost_components(1_000, 0, None, 0, self.P_IN, self.P_CACHED,
                                              self.P_OUT, self.P_REASON)
        self.assertIsNone(parts["output"])
        self.assertAlmostEqual(parts["input"], 0.003, places=9)

    def test_negative_input_rejected(self):
        with self.assertRaises(ValueError):
            self.cost(-1, 0, 0, 0)
