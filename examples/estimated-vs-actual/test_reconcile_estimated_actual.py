import contextlib
import csv
import io
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

import reconcile_estimated_actual as rec

HEADER = ["x_LineItemId", "BillingPeriodStart", "BillingPeriodEnd", "BillingCurrency", "SubAccountId", "ResourceId",
          "ChargeCategory", "x_CostComponent", "ListCost", "EffectiveCost", "x_Environment"]
ACCT = "111"


def line(lid, rid, comp, lst, eff=None, cur="USD", cat="Usage", start="2026-10-01", end="2026-11-01",
         acct=ACCT, env="prod"):
    return [lid, start, end, cur, acct, rid, cat, comp, lst, eff if eff is not None else lst, env]


def mapping_entry(address, rid, comps=("compute",), owner="team-a", acct=ACCT, env="prod"):
    return {"address": address, "resource_id": rid, "owner": owner, "modelled_components": list(comps),
            "sub_account_id": acct, "environment": env}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_rec(self, estimates, mappings, focus, currency="USD", **kw):
        """estimates: {address: monthlyCost str|None}; mappings: [entry]; focus: [line]."""
        est = {"version": "0.2", "currency": currency, "projects": [{"name": "p", "breakdown": {"resources": [
            {"name": a, "resourceType": a.split(".")[0], "monthlyCost": c} for a, c in estimates.items()]}}]}
        (self.dir / "e.json").write_text(json.dumps(est))
        (self.dir / "m.json").write_text(json.dumps({"schema": "EstimateActualMapping/v1", "period": "2026-10",
                                                      "resources": mappings}))
        with open(self.dir / "a.csv", "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(HEADER)
            w.writerows(focus)
        return rec.reconcile(self.dir / "e.json", self.dir / "a.csv", self.dir / "m.json", **kw)

    def one(self, estimate, actual, comps=("compute",), **kw):
        report = self.run_rec({"aws_instance.a": estimate}, [mapping_entry("aws_instance.a", "i-a", comps)],
                              [line("L1", "i-a", "compute", actual)], **kw)
        return report["rows"][0]


class TestClassification(Case):
    def test_exact_match(self):
        r = self.one("100.00", "100.00")
        self.assertEqual((r["status"], r["variance_cents"], r["action"]), (rec.EXACT_MATCH, 0, rec.OK))

    def test_variance_is_actual_minus_estimate(self):
        r = self.one("150.00", "151.00")
        self.assertEqual((r["variance_cents"], str(r["variance_pct"]), r["status"]), (100, "0.7", rec.WITHIN_TOLERANCE))
        r = self.one("120.00", "115.00")
        self.assertEqual((r["variance_cents"], str(r["variance_pct"])), (-500, "-4.2"))

    def test_materiality_needs_both_20_percent_and_20_currency_units(self):
        # 20% of $100 = $20: exactly at both limits is material (>=)
        self.assertEqual(self.one("100.00", "120.00")["status"], rec.USAGE_DELTA)
        # one cent below either limit is within tolerance
        self.assertEqual(self.one("100.00", "119.99")["status"], rec.WITHIN_TOLERANCE)
        # 30% but only $15: below the absolute limit
        self.assertEqual(self.one("50.00", "65.00")["status"], rec.WITHIN_TOLERANCE)
        # $50 but only 10%: below the percentage limit
        self.assertEqual(self.one("500.00", "550.00")["status"], rec.WITHIN_TOLERANCE)
        # 20% of $200 = $40 -> exactly at the boundary, and just below
        self.assertEqual(self.one("200.00", "240.00")["status"], rec.USAGE_DELTA)
        self.assertEqual(self.one("200.00", "239.99")["status"], rec.WITHIN_TOLERANCE)

    def test_negative_deviations_use_the_same_thresholds(self):
        self.assertEqual(self.one("100.00", "80.00")["status"], rec.USAGE_DELTA)
        self.assertEqual(self.one("100.00", "80.01")["status"], rec.WITHIN_TOLERANCE)

    def test_custom_thresholds(self):
        self.assertEqual(self.one("100.00", "110.00", pct_threshold=10, abs_threshold=10)["status"], rec.USAGE_DELTA)
        self.assertEqual(self.one("100.00", "110.00", pct_threshold="10.1", abs_threshold=10)["status"], rec.WITHIN_TOLERANCE)
        with self.assertRaises(ValueError):
            self.one("1.00", "1.00", pct_threshold=-1)

    def test_investigate_rows_carry_owner_and_data_source(self):
        r = self.one("100.00", "300.00")
        self.assertEqual((r["action"], r["owner"]), (rec.INVESTIGATE, "team-a"))
        self.assertIn("e.json", r["data_source"])
        self.assertIn("a.csv", r["data_source"])

    def test_usage_discount_unmodelled_split_adds_up(self):
        report = self.run_rec(
            {"aws_instance.a": "100.00"}, [mapping_entry("aws_instance.a", "i-a", ("compute",))],
            [line("L1", "i-a", "compute", "130.00", "104.00"), line("L2", "i-a", "egress", "40.00")])
        r = report["rows"][0]
        self.assertEqual((r["usage_delta_cents"], r["discount_delta_cents"], r["unmodelled_cents"]), (3000, -2600, 4000))
        self.assertEqual(r["usage_delta_cents"] + r["discount_delta_cents"] + r["unmodelled_cents"], r["variance_cents"])
        self.assertEqual(r["status"], rec.UNMODELLED_COST)  # largest absolute driver

    def test_each_cause_is_named(self):
        usage = self.run_rec({"aws_instance.a": "100.00"}, [mapping_entry("aws_instance.a", "i-a")],
                             [line("L1", "i-a", "compute", "200.00")])["rows"][0]
        discount = self.run_rec({"aws_instance.a": "100.00"}, [mapping_entry("aws_instance.a", "i-a")],
                                [line("L1", "i-a", "compute", "100.00", "60.00")])["rows"][0]
        unmodelled = self.run_rec({"aws_instance.a": "100.00"}, [mapping_entry("aws_instance.a", "i-a")],
                                  [line("L1", "i-a", "compute", "100.00"), line("L2", "i-a", "egress", "50.00")])["rows"][0]
        self.assertEqual((usage["status"], discount["status"], unmodelled["status"]),
                         (rec.USAGE_DELTA, rec.DISCOUNT_DELTA, rec.UNMODELLED_COST))

    def test_zero_estimate_is_no_baseline_without_a_percentage(self):
        r = self.one("0.00", "12.00")
        self.assertEqual((r["status"], r["variance_cents"], r["variance_pct"], r["action"]),
                         (rec.NO_BASELINE, 1200, None, rec.OK))
        self.assertEqual(self.one("0.00", "25.00")["action"], rec.INVESTIGATE)
        self.assertEqual(self.one("0.00", "0.00")["status"], rec.EXACT_MATCH)


class TestUnmappedAndScope(Case):
    def test_estimate_without_mapping_or_actual_is_unmapped_estimate(self):
        report = self.run_rec({"aws_instance.a": "10.00", "aws_instance.b": "20.00"},
                              [mapping_entry("aws_instance.a", "i-a")], [line("L1", "i-a", "compute", "10.00")])
        by = {r["address"]: r for r in report["rows"]}
        self.assertEqual(by["aws_instance.b"]["status"], rec.UNMAPPED_ESTIMATE)
        self.assertIsNone(by["aws_instance.b"]["variance_cents"])
        # mapped but absent from the bill
        report = self.run_rec({"aws_instance.a": "10.00"}, [mapping_entry("aws_instance.a", "i-a")], [])
        self.assertEqual(report["rows"][0]["status"], rec.UNMAPPED_ESTIMATE)
        self.assertIn("no FOCUS usage lines", report["rows"][0]["note"])

    def test_actual_without_mapping_is_unmapped_actual_and_not_compared(self):
        report = self.run_rec({"aws_instance.a": "10.00"}, [mapping_entry("aws_instance.a", "i-a")],
                              [line("L1", "i-a", "compute", "10.00"), line("L2", "i-zzz", "compute", "99.00")])
        self.assertEqual([(u["resource_id"], u["actual_cents"], u["reason"]) for u in report["unmapped_actual"]],
                         [("i-zzz", 9900, "NOT_IN_MAPPING")])
        self.assertEqual(report["totals"]["compared"]["actual_cents"], 1000)

    def test_same_resource_id_in_another_account_or_environment_is_not_attributed(self):
        for kw in ({"acct": "999"}, {"env": "dev"}):
            report = self.run_rec({"aws_instance.a": "10.00"}, [mapping_entry("aws_instance.a", "i-a")],
                                  [line("L1", "i-a", "compute", "10.00", **kw)])
            self.assertEqual(report["rows"][0]["status"], rec.UNMAPPED_ESTIMATE)
            self.assertEqual(report["unmapped_actual"][0]["reason"], "SCOPE_MISMATCH")

    def test_no_fuzzy_matching(self):
        report = self.run_rec({"aws_instance.a": "10.00"}, [mapping_entry("aws_instance.a", "i-a")],
                              [line("L1", "I-A", "compute", "10.00"), line("L2", "i-a-2", "compute", "10.00")])
        self.assertEqual(report["rows"][0]["status"], rec.UNMAPPED_ESTIMATE)
        self.assertEqual(len(report["unmapped_actual"]), 2)

    def test_unpriced_estimate_is_incomplete_not_zero(self):
        report = self.run_rec({"aws_instance.a": None}, [mapping_entry("aws_instance.a", "i-a")],
                              [line("L1", "i-a", "compute", "10.00")])
        self.assertEqual(report["rows"][0]["status"], rec.INCOMPLETE_ESTIMATE)
        self.assertIsNone(report["rows"][0]["variance_cents"])

    def test_partial_month_is_flagged_not_compared(self):
        report = self.run_rec({"aws_instance.a": "60.00"}, [mapping_entry("aws_instance.a", "i-a")],
                              [line("L1", "i-a", "compute", "31.00", start="2026-10-16")])
        r = report["rows"][0]
        self.assertEqual((r["status"], r["variance_cents"], r["action"]), (rec.PARTIAL_PERIOD, -2900, rec.REVIEW))
        self.assertEqual(report["totals"]["compared"]["estimate_cents"], 0)
        self.assertTrue(report["reconciled"])

    def test_invalid_inputs_raise(self):
        with self.assertRaises(ValueError):  # two addresses on one resource id
            self.run_rec({"aws_instance.a": "1", "aws_instance.b": "1"},
                         [mapping_entry("aws_instance.a", "i-a"), mapping_entry("aws_instance.b", "i-a")], [])
        with self.assertRaises(ValueError):  # mapping names an address that is not in the estimate
            self.run_rec({"aws_instance.a": "1"}, [mapping_entry("aws_instance.zzz", "i-z")], [])
        with self.assertRaises(ValueError):  # line id reused with different content
            self.run_rec({"aws_instance.a": "1"}, [mapping_entry("aws_instance.a", "i-a")],
                         [line("L1", "i-a", "compute", "1.00"), line("L1", "i-a", "compute", "2.00")])
        with self.assertRaises(ValueError):
            self.run_rec({"aws_instance.a": "abc"}, [mapping_entry("aws_instance.a", "i-a")], [])
        with self.assertRaises(ValueError):
            self.run_rec({"aws_instance.a": "1"}, [mapping_entry("aws_instance.a", "i-a")],
                         [line("L1", "i-a", "compute", "nan")])


class TestCurrency(Case):
    def test_actual_in_another_currency_is_a_mismatch_and_not_converted(self):
        report = self.run_rec({"aws_instance.a": "100.00"}, [mapping_entry("aws_instance.a", "i-a")],
                              [line("L1", "i-a", "compute", "92.00", cur="EUR")])
        r = report["rows"][0]
        self.assertEqual((r["status"], r["actual_cents"], r["actual_currencies"], r["variance_cents"]),
                         (rec.CURRENCY_MISMATCH, 9200, ["EUR"], None))
        self.assertEqual(report["totals"]["compared"]["actual_cents"], 0)
        self.assertEqual(report["totals"]["by_currency"]["EUR"], {"source_cents": 9200, "compared_cents": 0,
                                                                  "deferred_cents": 9200, "reconciled": True})

    def test_mixed_currencies_on_one_resource_are_never_summed(self):
        report = self.run_rec({"aws_instance.a": "100.00"}, [mapping_entry("aws_instance.a", "i-a")],
                              [line("L1", "i-a", "compute", "50.00"), line("L2", "i-a", "compute", "50.00", cur="EUR")])
        r = report["rows"][0]
        self.assertEqual((r["status"], r["actual_cents"]), (rec.CURRENCY_MISMATCH, None))
        self.assertTrue(report["reconciled"])


class TestRoundingAndTotals(Case):
    def test_half_up_cents_via_dollars_to_cents(self):
        report = self.run_rec({"aws_instance.a": "0.005"}, [mapping_entry("aws_instance.a", "i-a")],
                              [line("L1", "i-a", "compute", "1.005"), line("L2", "i-a", "compute", "0.004")])
        r = report["rows"][0]
        self.assertEqual((r["estimate_cents"], r["actual_cents"]), (1, 101))  # 0.005 -> 1c, 1.005 -> 101c, 0.004 -> 0c
        self.assertEqual(rec.dollars_to_cents("0.005"), 1)

    def test_variance_is_exact_integer_cents_not_float(self):
        r = self.one("0.10", "0.30")
        self.assertEqual(r["variance_cents"], 20)
        self.assertEqual(str(self.one("3.00", "3.10")["variance_pct"]), "3.3")

    def test_percentage_rounds_half_up_to_one_decimal(self):
        self.assertEqual(str(rec._pct(1, 8)), "12.5")
        self.assertEqual(str(rec._pct(1, 16)), "6.3")   # 6.25 -> 6.3
        self.assertEqual(str(rec._pct(-1, 16)), "-6.3")

    def test_duplicates_and_non_usage_are_counted_once_and_listed(self):
        report = self.run_rec({"aws_instance.a": "10.00"}, [mapping_entry("aws_instance.a", "i-a")],
                              [line("L1", "i-a", "compute", "10.00"), line("L1", "i-a", "compute", "10.00"),
                               line("L2", "i-a", "tax", "5.00", cat="Tax")])
        self.assertEqual(report["rows"][0]["actual_cents"], 1000)
        self.assertEqual([d["line_id"] for d in report["duplicates"]], ["L1"])
        self.assertEqual([x["line_id"] for x in report["excluded_non_usage"]], ["L2"])

    def test_sums_reconcile_to_source(self):
        report = rec.reconcile()
        self.assertTrue(report["reconciled"])
        t = report["totals"]
        self.assertEqual(t["estimate_source_cents"], t["estimate_compared_cents"] + t["estimate_deferred_cents"])
        for currency, c in t["by_currency"].items():
            self.assertEqual(c["source_cents"], c["compared_cents"] + c["deferred_cents"], currency)


class TestSample(unittest.TestCase):
    def setUp(self):
        self.report = rec.reconcile()
        self.by = {r["address"]: r for r in self.report["rows"]}

    def test_every_status_in_the_taxonomy_appears(self):
        statuses = {r["status"] for r in self.report["rows"]} | {u["status"] for u in self.report["unmapped_actual"]}
        self.assertEqual(statuses, {rec.EXACT_MATCH, rec.WITHIN_TOLERANCE, rec.USAGE_DELTA, rec.UNMODELLED_COST,
                                    rec.DISCOUNT_DELTA, rec.NO_BASELINE, rec.UNMAPPED_ESTIMATE, rec.UNMAPPED_ACTUAL,
                                    rec.CURRENCY_MISMATCH, rec.PARTIAL_PERIOD, rec.INCOMPLETE_ESTIMATE})

    def test_known_sample_results(self):
        self.assertEqual(self.by["aws_instance.web"]["variance_cents"], 100)
        self.assertEqual(self.by["aws_nat_gateway.egress"]["status"], rec.UNMODELLED_COST)
        self.assertEqual(self.by["aws_nat_gateway.egress"]["unmodelled_cents"], 13500)
        self.assertEqual(self.by["aws_bedrockagent_agent.assistant"]["status"], rec.USAGE_DELTA)
        self.assertEqual(self.by["aws_instance.batch"]["status"], rec.DISCOUNT_DELTA)
        self.assertEqual(self.by["aws_instance.batch"]["discount_delta_cents"], -6000)
        self.assertEqual(self.by["aws_instance.exact"]["status"], rec.EXACT_MATCH)
        self.assertEqual(len(self.report["duplicates"]), 1)
        self.assertEqual(len(self.report["excluded_non_usage"]), 1)

    def test_every_investigate_row_names_an_owner(self):
        for r in self.report["rows"]:
            if r["action"] == rec.INVESTIGATE:
                self.assertTrue(r["owner"], r["address"])

    def test_sample_total(self):
        t = self.report["totals"]["compared"]
        self.assertEqual((t["estimate_cents"], t["actual_cents"], t["variance_cents"]), (116500, 143800, 27300))
        self.assertEqual(t["action"], rec.INVESTIGATE)


class TestOutputs(unittest.TestCase):
    def test_markdown_sections_and_content(self):
        md = rec.render_markdown(rec.reconcile())
        for heading in ("# Estimated vs. Actual Cost Reconciliation", "## Compared resources",
                        "## Not compared", "## Counted once", "## Reconciliation to source"):
            self.assertIn(heading, md)
        for status in ("USAGE_DELTA", "UNMODELLED_COST", "DISCOUNT_DELTA", "NO_BASELINE", "CURRENCY_MISMATCH",
                       "UNMAPPED_ESTIMATE", "UNMAPPED_ACTUAL", "PARTIAL_PERIOD"):
            self.assertIn(status, md)
        self.assertIn("[OK]", md)
        self.assertNotIn("MISMATCH]", md)
        self.assertIn("Illustrative sample", md)

    def test_csv_output_round_trips(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "out.csv"
            rec.write_csv(rec.reconcile(), path)
            with open(path, encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))
        self.assertEqual(tuple(rows[0]), rec.CSV_COLUMNS)
        by = {r["address"]: r for r in rows if r["address"]}
        self.assertEqual(by["aws_instance.web"]["variance_cents"], "100")
        self.assertEqual(by["aws_s3_bucket.new"]["variance_pct"], "")           # no artificial percentage
        self.assertEqual(by["aws_instance.legacy"]["variance_cents"], "")        # not a zero
        self.assertEqual({r["status"] for r in rows if not r["address"]}, {rec.UNMAPPED_ACTUAL})

    def test_cli_writes_files_and_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            md, csv_path = Path(d) / "r.md", Path(d) / "r.csv"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(rec.main(["--output-md", str(md), "--output-csv", str(csv_path)]), 0)
                self.assertEqual(rec.main(["--fail-on-investigate"]), 1)
            self.assertEqual(md.read_text(encoding="utf-8"), rec.render_markdown(rec.reconcile()))
            self.assertTrue(csv_path.read_text(encoding="utf-8").startswith("address,"))
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(rec.main(["--estimate", str(Path(d) / "missing.json")]), 2)

    def test_decimal_thresholds_from_cli(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rec.main(["--pct-threshold", "1000", "--abs-threshold", "100000", "--fail-on-investigate"]), 0)


if __name__ == "__main__":
    unittest.main()
