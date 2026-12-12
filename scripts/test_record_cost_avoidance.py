import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import record_cost_avoidance as rca


def rc(resource, baseline, proposed, status="complete", project="proj"):
    return {"project": project, "resource": resource, "change_type": "modified",
            "baseline_monthly": baseline, "proposed_monthly": proposed,
            "delta_monthly": round(proposed - baseline, 2), "estimate_status": status}


def ev(*changes, currency="USD", has_baseline=True, baseline_monthly=100.0):
    return {"currency": currency, "has_baseline": has_baseline, "baseline_monthly": baseline_monthly,
            "resource_changes": list(changes)}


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

    def run_main(self, *args, stdout=None):
        out = stdout if stdout is not None else io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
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
        self.assertEqual(rca.totals(ledger), {"monthly": 137.18, "annual": 1646.16, "count": 2,
                                              "illustrative_monthly": 0.0, "illustrative_count": 0})

    def test_totals_exclude_illustrative(self):
        ledger = {"entries": [{"avoided_monthly": 50.0},
                              {"avoided_monthly": 73.22, "illustrative": True}]}
        self.assertEqual(rca.totals(ledger), {"monthly": 50.0, "annual": 600.0, "count": 1,
                                              "illustrative_monthly": 73.22, "illustrative_count": 1})

    def test_upsert_distinguishes_projects(self):
        ledger = {"version": 1, "entries": []}
        for proj in ("a", "b"):
            self.assertEqual(rca.upsert(ledger, rca.make_entry(1, "r", 100, 50, "x", project=proj)), "added")
        self.assertEqual(rca.upsert(ledger, rca.make_entry(1, "r", 100, 40, "x", project="a")), "updated")
        self.assertEqual(len(ledger["entries"]), 2)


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

    def test_no_reduction_returns_error_and_writes_nothing(self):
        rc = self.run_main("--pr", "5", "--resource", "r", "--baseline-monthly", "10",
                           "--revised-monthly", "10", "--reason", "x")
        self.assertEqual(rc, 1)
        self.assertFalse(self.ledger.exists())

    def test_conflicting_or_incomplete_flags_exit(self):
        with self.assertRaises(SystemExit):
            self.run_main("--pr", "1", "--reason", "x")
        with self.assertRaises(SystemExit):
            self.run_main("--pr", "1", "--resource", "r", "--reason", "x")

    def test_manual_entry_has_manual_source(self):
        self.run_main("--pr", "5", "--resource", "r", "--baseline-monthly", "100",
                      "--revised-monthly", "40", "--reason", "x")
        self.assertEqual(json.loads(self.ledger.read_text())["entries"][0]["source"], "manual")


class TestSeedLedger(unittest.TestCase):
    def test_committed_ledger_is_consistent_with_summary(self):
        ledger = rca.load_ledger(rca.DEFAULT_LEDGER)
        for e in ledger["entries"]:
            self.assertEqual(e["avoided_monthly"], round(e["baseline_monthly"] - e["revised_monthly"], 2))
            self.assertEqual(e["avoided_annual"], round(e["avoided_monthly"] * 12, 2))
        self.assertEqual(rca.DEFAULT_SUMMARY.read_text(encoding="utf-8"), rca.render_summary(ledger))


class TestRegressionEdgeCases(TmpCase):
    def test_pipe_character_in_reason_is_escaped_in_markdown_table(self):
        entry = rca.make_entry(12, "aws_instance.gpu", 300.0, 100.0, "Rule A | Rule B", recorded="2026-12-09")
        ledger = {"version": 1, "entries": [entry]}
        md = rca.render_summary(ledger)
        self.assertIn("Rule A / Rule B", md)
        self.assertNotIn("Rule A | Rule B", md)

    def test_missing_or_corrupt_eval_file_returns_exit_code_1(self):
        good = self.write_json("g.json", ev())
        prov = ("--blocked-sha", "1a2b3c4", "--revised-sha", "5d6e7f8", "--approved-by", "me", "--reason", "t")
        missing = self.dir / "does-not-exist.json"
        self.assertEqual(self.run_main("--pr", "9", "--blocked-eval", str(missing),
                                       "--revised-eval", str(good), *prov), 1)
        corrupt = self.dir / "bad.json"
        corrupt.write_text("{not-valid-json", encoding="utf-8")
        self.assertEqual(self.run_main("--pr", "9", "--blocked-eval", str(corrupt),
                                       "--revised-eval", str(good), *prov), 1)

    def test_corrupt_existing_ledger_returns_exit_code_1(self):
        self.ledger.write_text('{"version": 1, "entries": "not-a-list"}', encoding="utf-8")
        rc = self.run_main(
            "--pr", "9", "--resource", "r", "--baseline-monthly", "50", "--revised-monthly", "20", "--reason", "x"
        )
        self.assertEqual(rc, 1)


class TestEvalMode(TmpCase):
    def entries(self, blocked, revised):
        return rca.entries_from_evals(9, self.write_json("b.json", blocked), self.write_json("r.json", revised),
                                      "gate", "2026-12-01", blocked_sha="1a2b3c4", revised_sha="5d6e7f8",
                                      approved_by="alice")

    def test_reduction_recorded_with_provenance(self):
        entries, skipped = self.entries(ev(rc("vm", 10, 110)), ev(rc("vm", 10, 50)))
        self.assertEqual(skipped, [])
        e = entries[0]
        self.assertEqual((e["project"], e["resource"], e["source"]), ("proj", "vm", "pr_diff_eval"))
        self.assertEqual((e["baseline_monthly"], e["revised_monthly"], e["avoided_monthly"]), (110, 50, 60))
        self.assertEqual((e["pre_change_monthly"], e["below_baseline_excluded"]), (10, 0.0))
        self.assertEqual((e["blocked_sha"], e["revised_sha"], e["approved_by"]), ("1a2b3c4", "5d6e7f8", "alice"))

    def test_missing_in_revised_reverts_to_baseline(self):
        entries, skipped = self.entries(ev(rc("vm", 10, 110)), ev())
        self.assertEqual(entries[0]["avoided_monthly"], 100.0)
        self.assertEqual(entries[0]["revised_monthly"], 10)

    def test_floor_at_baseline_and_excluded_amount(self):
        entries, _ = self.entries(ev(rc("vm", 40, 100)), ev(rc("vm", 40, 10)))
        self.assertEqual(entries[0]["avoided_monthly"], 60.0)
        self.assertEqual(entries[0]["below_baseline_excluded"], 30.0)

    def test_non_increasing_complete_resource_is_silently_ignored(self):
        entries, skipped = self.entries(ev(rc("vm", 50, 50), rc("old", 50, 20)), ev())
        self.assertEqual((entries, skipped), ([], []))

    def test_revised_incomplete_is_skipped(self):
        entries, skipped = self.entries(ev(rc("vm", 10, 110)), ev(rc("vm", 10, 0, "incomplete")))
        self.assertEqual((entries, skipped), ([], [("proj", "vm", "revised_incomplete")]))

    def test_usage_unestimated_in_blocked_and_revised(self):
        entries, skipped = self.entries(ev(rc("vm", 0, 0, "usage_unestimated")), ev())
        self.assertEqual((entries, skipped), ([], [("proj", "vm", "blocked_usage_unestimated")]))
        entries, skipped = self.entries(ev(rc("vm", 10, 110)), ev(rc("vm", 10, 50, "usage_unestimated")))
        self.assertEqual((entries, skipped), ([], [("proj", "vm", "revised_usage_unestimated")]))

    def test_new_unestimated_resource_in_revised_is_reported(self):
        entries, skipped = self.entries(ev(rc("vm", 10, 110)), ev(rc("new", 0, 0, "incomplete")))
        self.assertEqual(len(entries), 1)
        self.assertEqual(skipped, [("proj", "new", "revised_incomplete")])

    def test_no_reduction_when_revised_equals_blocked(self):
        entries, skipped = self.entries(ev(rc("vm", 10, 110)), ev(rc("vm", 10, 110)))
        self.assertEqual((entries, skipped), ([], [("proj", "vm", "no_reduction")]))

    def test_resource_baseline_mismatch(self):
        entries, skipped = self.entries(ev(rc("vm", 10, 110)), ev(rc("vm", 20, 50)))
        self.assertEqual((entries, skipped), ([], [("proj", "vm", "baseline_mismatch")]))

    def test_missing_revised_with_complete_estimate_means_full_revert(self):
        entries, _ = self.entries(ev(rc("a", 0, 30), rc("b", 0, 20)), ev())
        self.assertEqual(sorted(e["avoided_monthly"] for e in entries), [20.0, 30.0])

    def test_same_resource_name_in_two_projects(self):
        blocked = ev(rc("vm", 0, 100, project="p1"), rc("vm", 0, 100, project="p2"))
        revised = ev(rc("vm", 0, 40, project="p1"), rc("vm", 0, 90, project="p2"))
        entries, _ = self.entries(blocked, revised)
        self.assertEqual({e["project"]: e["avoided_monthly"] for e in entries}, {"p1": 60.0, "p2": 10.0})
        ledger = {"version": 1, "entries": []}
        for e in entries:
            rca.upsert(ledger, e)
        self.assertEqual(len(ledger["entries"]), 2)

    def test_has_baseline_false_rejected(self):
        with self.assertRaises(ValueError):
            self.entries(ev(rc("vm", 0, 10), has_baseline=False), ev())
        with self.assertRaises(ValueError):
            self.entries(ev(rc("vm", 0, 10)), ev(has_baseline=False))

    def test_mixed_or_missing_currency_rejected(self):
        with self.assertRaises(ValueError):
            self.entries(ev(rc("vm", 0, 10), currency="MIXED"), ev())
        with self.assertRaises(ValueError):
            self.entries(ev(rc("vm", 0, 10), currency=None), ev())

    def test_currency_mismatch_rejected(self):
        with self.assertRaises(ValueError):
            self.entries(ev(rc("vm", 0, 10)), ev(currency="EUR"))

    def test_different_baseline_total_rejected(self):
        with self.assertRaises(ValueError):
            self.entries(ev(rc("vm", 0, 10), baseline_monthly=100.0), ev(baseline_monthly=120.0))

    def test_missing_resource_changes_rejected(self):
        bad = {"currency": "USD", "has_baseline": True}
        with self.assertRaises(ValueError):
            self.entries(bad, ev())


class TestEvalCli(TmpCase):
    def args(self, **over):
        blocked = self.write_json("b.json", ev(rc("vm", 10, 110), rc("odd", 0, 0, "incomplete")))
        revised = self.write_json("r.json", ev(rc("vm", 10, 50)))
        flags = {"--pr": "8", "--blocked-eval": str(blocked), "--revised-eval": str(revised),
                 "--blocked-sha": "1a2b3c4", "--revised-sha": "5d6e7f8", "--approved-by": "alice",
                 "--reason": "gate", "--date": "2026-12-09"}
        flags.update(over)
        return [x for kv in flags.items() for x in kv if x is not None]

    def test_records_entry_and_prints_skipped(self):
        out = io.StringIO()
        self.assertEqual(self.run_main(*self.args(), stdout=out), 0)
        self.assertIn("[skipped] proj/odd: blocked_incomplete", out.getvalue())
        e = json.loads(self.ledger.read_text())["entries"][0]
        self.assertEqual((e["avoided_monthly"], e["approved_by"]), (60.0, "alice"))

    def test_provenance_flags_are_mandatory(self):
        for flag in ("--blocked-sha", "--revised-sha", "--approved-by"):
            with self.subTest(flag=flag), self.assertRaises(SystemExit):
                args = self.args()
                i = args.index(flag)
                del args[i:i + 2]
                self.run_main(*args)
        self.assertFalse(self.ledger.exists())

    def test_requires_both_evals_and_rejects_mixing_with_manual(self):
        with self.assertRaises(SystemExit):
            args = self.args()
            i = args.index("--revised-eval")
            del args[i:i + 2]
            self.run_main(*args)
        with self.assertRaises(SystemExit):
            self.run_main(*self.args(), "--resource", "r", "--baseline-monthly", "1", "--revised-monthly", "0")

    def test_invalid_eval_returns_1(self):
        bad = self.write_json("bad.json", ev(has_baseline=False))
        self.assertEqual(self.run_main(*self.args(**{"--blocked-eval": str(bad)})), 1)
        self.assertFalse(self.ledger.exists())

    def test_illustrative_excluded_from_summary_total(self):
        ledger = {"version": 1, "entries": [
            rca.make_entry("lab-seed-test", "seed", 100, 0, "x", "2026-12-07", illustrative=True),
            rca.make_entry("1", "real", 100, 60, "x", "2026-12-07")]}
        md = rca.render_summary(ledger)
        self.assertIn("**Total avoided: `$40.00/mo`", md)
        self.assertIn("`$100.00/mo` across 1", md)


class TestProvenanceValidation(TmpCase):
    def base_eval_args(self, **over):
        blocked = self.write_json("b.json", ev(rc("vm", 10, 110)))
        revised = self.write_json("r.json", ev(rc("vm", 10, 50)))
        flags = {
            "--pr": "42",
            "--blocked-eval": str(blocked),
            "--revised-eval": str(revised),
            "--blocked-sha": "1a2b3c4d",
            "--revised-sha": "9f8e7d6c",
            "--blocked-run-id": "123456789",
            "--revised-run-id": "123456999",
            "--approved-by": "alice",
            "--reason": "OPA guardrail",
            "--date": "2026-12-12",
        }
        flags.update(over)
        return [x for kv in flags.items() for x in kv if x is not None]

    def test_valid_provenance_normalizes_sha_and_records_run_ids(self):
        rc_code = self.run_main(*self.base_eval_args(
            **{"--blocked-sha": "1A2B3C4D", "--revised-sha": "9F8E7D6C5B4A321098765432109876543210ABCD"}
        ))
        self.assertEqual(rc_code, 0)
        entry = json.loads(self.ledger.read_text(encoding="utf-8"))["entries"][0]
        self.assertEqual(entry["blocked_sha"], "1a2b3c4d")
        self.assertEqual(entry["revised_sha"], "9f8e7d6c5b4a321098765432109876543210abcd")
        self.assertEqual(entry["blocked_run_id"], "123456789")
        self.assertEqual(entry["revised_run_id"], "123456999")

    def test_rejects_invalid_pr_numbers(self):
        for bad_pr in ("0", "-5", "042", "abc", "42;rm", ""):
            with self.subTest(pr=bad_pr):
                rc_code = self.run_main(
                    "--pr", bad_pr, "--resource", "r",
                    "--baseline-monthly", "100", "--revised-monthly", "50", "--reason", "x"
                )
                self.assertEqual(rc_code, 1)
        self.assertFalse(self.ledger.exists())

    def test_rejects_invalid_shas(self):
        for bad_sha in ("123456", "g123456", "1" * 41, "1a2b3c4;id", "../etc"):
            with self.subTest(sha=bad_sha):
                self.assertEqual(self.run_main(*self.base_eval_args(**{"--blocked-sha": bad_sha})), 1)
                self.assertEqual(self.run_main(*self.base_eval_args(**{"--revised-sha": bad_sha})), 1)
        self.assertFalse(self.ledger.exists())

    def test_rejects_invalid_or_unpaired_run_ids(self):
        for bad_id in ("0", "-1", "0123", "run-12", "123;echo"):
            with self.subTest(run_id=bad_id):
                self.assertEqual(self.run_main(*self.base_eval_args(**{"--blocked-run-id": bad_id})), 1)
                self.assertEqual(self.run_main(*self.base_eval_args(**{"--revised-run-id": bad_id})), 1)
        with self.assertRaises(SystemExit):
            self.run_main(*self.base_eval_args(**{"--revised-run-id": None}))
        self.assertFalse(self.ledger.exists())

    def test_rejects_invalid_date(self):
        rc_code = self.run_main(
            "--pr", "42", "--resource", "r",
            "--baseline-monthly", "100", "--revised-monthly", "50",
            "--reason", "x", "--date", "2026-13-45"
        )
        self.assertEqual(rc_code, 1)


if __name__ == "__main__":
    unittest.main()
