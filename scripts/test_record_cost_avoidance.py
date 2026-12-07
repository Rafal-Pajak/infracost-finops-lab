import json
import tempfile
import unittest
from pathlib import Path

import record_cost_avoidance as rca


def breakdown(**costs):
    return {"projects": [{"breakdown": {"resources": [
        {"name": n, "monthlyCost": c} for n, c in costs.items()]}}]}


class TmpCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.ledger = self.dir / "ledger.json"
        self.summary = self.dir / "summary.md"

    def write_json(self, name, data):
        path = self.dir / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def run_main(self, *args):
        return rca.main([*args, "--ledger", str(self.ledger), "--summary", str(self.summary)])


class TestMakeEntry(unittest.TestCase):
    def test_annualises_monthly_avoidance(self):
        e = rca.make_entry(7, "aws_nat_gateway.x", 140, 60, "r", "2026-12-01")
        self.assertEqual((e["avoided_monthly"], e["avoided_annual"]), (80.0, 960.0))
        self.assertEqual(e["pr"], "7")

    def test_rejects_no_reduction_and_negatives(self):
        with self.assertRaises(ValueError):
            rca.make_entry(1, "r", 50, 50, "x")
        with self.assertRaises(ValueError):
            rca.make_entry(1, "r", 50, 60, "x")
        with self.assertRaises(ValueError):
            rca.make_entry(1, "r", -5, -10, "x")


class TestParseInfracostJson(TmpCase):
    def test_reads_breakdown_resources_and_skips_costless(self):
        data = breakdown(a=10.5, b="20")
        data["projects"][0]["breakdown"]["resources"].append({"name": "free", "monthlyCost": None})
        self.assertEqual(rca.parse_infracost_json(self.write_json("b.json", data)), {"a": 10.5, "b": 20.0})

    def test_entries_from_json_compares_baseline_and_revised(self):
        base = self.write_json("base.json", breakdown(nat=140, vm=50, same=30))
        rev = self.write_json("rev.json", breakdown(nat=60, same=30))
        entries = rca.entries_from_json(9, base, rev, "gate", "2026-12-01")
        self.assertEqual({e["resource"]: e["avoided_monthly"] for e in entries},
                         {"nat": 80.0, "vm": 50.0})  # vm removed entirely; 'same' unchanged

    def test_without_revised_json_full_cost_is_avoided(self):
        base = self.write_json("base.json", breakdown(nat=140))
        self.assertEqual(rca.entries_from_json(9, base, None, "g")[0]["avoided_monthly"], 140.0)


class TestLedger(TmpCase):
    def test_missing_ledger_is_empty(self):
        self.assertEqual(rca.load_ledger(self.ledger)["entries"], [])

    def test_upsert_updates_same_pr_and_resource(self):
        ledger = {"version": 1, "entries": []}
        self.assertEqual(rca.upsert(ledger, rca.make_entry(1, "r", 100, 50, "a")), "added")
        self.assertEqual(rca.upsert(ledger, rca.make_entry(1, "r", 100, 20, "b")), "updated")
        self.assertEqual(rca.upsert(ledger, rca.make_entry(2, "r", 100, 20, "b")), "added")
        self.assertEqual(len(ledger["entries"]), 2)
        self.assertEqual(ledger["entries"][0]["avoided_monthly"], 80.0)

    def test_corrupt_ledger_raises(self):
        self.ledger.write_text('{"nope": 1}')
        with self.assertRaises(ValueError):
            rca.load_ledger(self.ledger)

    def test_totals(self):
        ledger = {"entries": [{"avoided_monthly": 73.22}, {"avoided_monthly": 63.96}]}
        self.assertEqual(rca.totals(ledger), {"monthly": 137.18, "annual": 1646.16, "count": 2})


class TestCli(TmpCase):
    def test_manual_entry_writes_ledger_and_summary(self):
        self.assertEqual(self.run_main("--pr", "5", "--resource", "gcp_vm", "--baseline-monthly", "100",
                                       "--revised-monthly", "40", "--reason", "Right-sized",
                                       "--date", "2026-12-07"), 0)
        ledger = json.loads(self.ledger.read_text())
        self.assertEqual(ledger["entries"][0]["avoided_annual"], 720.0)
        md = self.summary.read_text()
        self.assertIn("`gcp_vm`", md)
        self.assertIn("$60.00/mo", md)

    def test_rerun_is_idempotent(self):
        args = ("--pr", "5", "--resource", "r", "--baseline-monthly", "100", "--revised-monthly", "40",
                "--reason", "x", "--date", "2026-12-07")
        self.run_main(*args)
        first = self.ledger.read_text()
        self.run_main(*args)
        self.assertEqual(self.ledger.read_text(), first)

    def test_json_mode(self):
        base = self.write_json("b.json", breakdown(nat=140))
        rev = self.write_json("r.json", breakdown(nat=60))
        self.assertEqual(self.run_main("--pr", "8", "--baseline-json", str(base), "--revised-json",
                                       str(rev), "--reason", "gate"), 0)
        self.assertEqual(json.loads(self.ledger.read_text())["entries"][0]["avoided_monthly"], 80.0)

    def test_no_reduction_returns_error_and_writes_nothing(self):
        rc = self.run_main("--pr", "5", "--resource", "r", "--baseline-monthly", "10",
                           "--revised-monthly", "10", "--reason", "x")
        self.assertEqual(rc, 1)
        self.assertFalse(self.ledger.exists())

    def test_json_without_reduction_records_nothing(self):
        base = self.write_json("b.json", breakdown(a=10))
        self.assertEqual(self.run_main("--pr", "8", "--baseline-json", str(base), "--revised-json",
                                       str(base), "--reason", "x"), 0)
        self.assertFalse(self.ledger.exists())

    def test_conflicting_or_incomplete_flags_exit(self):
        with self.assertRaises(SystemExit):
            self.run_main("--pr", "1", "--reason", "x")
        with self.assertRaises(SystemExit):
            self.run_main("--pr", "1", "--resource", "r", "--reason", "x")


class TestSeedLedger(unittest.TestCase):
    def test_committed_ledger_is_consistent_with_summary(self):
        ledger = rca.load_ledger(rca.DEFAULT_LEDGER)
        for e in ledger["entries"]:
            self.assertEqual(e["avoided_monthly"], round(e["baseline_monthly"] - e["revised_monthly"], 2))
            self.assertEqual(e["avoided_annual"], round(e["avoided_monthly"] * 12, 2))
        self.assertEqual(rca.DEFAULT_SUMMARY.read_text(encoding="utf-8"), rca.render_summary(ledger))


if __name__ == "__main__":
    unittest.main()
