import json
import tempfile
import unittest
from pathlib import Path

import render_pr_comment as r

DIFF = {
    "currency": "USD", "baseline_monthly": 100.0, "proposed_monthly": 130.0,
    "delta_monthly": 30.0, "delta_annual": 360.0, "delta_pct": 30.0, "has_baseline": True,
    "approved_delta": False, "incomplete_resources": 0,
    "projects": [{"project": "app", "baseline_monthly": 100.0, "proposed_monthly": 130.0, "delta_monthly": 30.0}],
    "resource_changes": [{"project": "app", "resource": "aws_instance.web", "change_type": "modified",
                          "baseline_monthly": 100.0, "proposed_monthly": 130.0, "delta_monthly": 30.0}],
}


def opa(deny=(), warn=()):
    return {"result": [{"expressions": [{"value": {"deny": list(deny), "warn": list(warn)}, "text": "x"}]}]}


class StatusTests(unittest.TestCase):
    def test_allow(self):
        self.assertEqual(r.opa_status(opa()), ("ALLOW", [], []))

    def test_warn(self):
        self.assertEqual(r.opa_status(opa(warn=["w"])), ("WARN", [], ["w"]))

    def test_deny_wins_over_warn(self):
        self.assertEqual(r.opa_status(opa(deny=["d"], warn=["w"]))[0], "DENY")

    def test_absent_sets_are_empty(self):
        self.assertEqual(r.opa_status({"result": [{"expressions": [{"value": {"allow": True}}]}]})[0], "ALLOW")

    def test_unwrapped_value(self):
        self.assertEqual(r.opa_status({"deny": ["d"]})[0], "DENY")

    def test_status_ignores_diff_numbers(self):
        huge = dict(DIFF, delta_monthly=99999.0)
        self.assertIn("ALLOW", r.render_comment(huge, opa()).splitlines()[1])

    def test_malformed_results_raise(self):
        for bad in ([], {"result": []}, {"result": [{"expressions": []}]}, {"deny": "x"},
                    {"deny": [1]}, {"result": [{"expressions": [{"value": 5}]}]}):
            with self.assertRaises(r.OpaResultError, msg=repr(bad)):
                r.opa_status(bad)


class RenderTests(unittest.TestCase):
    def test_marker_first_line_in_all_states(self):
        for res in (opa(), opa(warn=["w"]), opa(deny=["d"])):
            self.assertEqual(r.render_comment(DIFF, res).splitlines()[0], r.MARKER)
        self.assertEqual(r.MARKER, "<!-- finops-pr-diff-bot -->")

    def test_allow_comment(self):
        out = r.render_comment(DIFF, opa())
        self.assertIn("✅ FinOps PR Cost Diff Gate: ALLOW", out)
        self.assertNotIn("Blocking reasons", out)
        self.assertNotIn("### Warnings", out)

    def test_warn_comment_lists_reasons(self):
        out = r.render_comment(DIFF, opa(warn=["warn one", "warn two"]))
        self.assertIn("⚠️ FinOps PR Cost Diff Gate: WARN", out)
        self.assertIn("### Warnings", out)
        self.assertIn("- warn one", out)
        self.assertIn("- warn two", out)
        self.assertNotIn("Blocking reasons", out)

    def test_deny_comment_lists_both(self):
        out = r.render_comment(DIFF, opa(deny=["bad thing"], warn=["meh"]))
        self.assertIn("⛔ FinOps PR Cost Diff Gate: DENY", out)
        self.assertIn("### Blocking reasons (deny)", out)
        self.assertIn("- bad thing", out)
        self.assertIn("- meh", out)

    def test_multiline_message_is_flattened(self):
        self.assertIn("- a b c", r.render_comment(DIFF, opa(deny=["a\n b\tc"])))

    def test_cost_summary_table(self):
        out = r.render_comment(DIFF, opa())
        self.assertIn("### Cost summary", out)
        self.assertIn("| Metric | Value |", out)
        self.assertIn("`$100.00/mo`", out)
        self.assertIn("`$130.00/mo`", out)
        self.assertIn("`+30.00 USD/mo`", out)
        self.assertIn("(+30.00%)", out)
        self.assertIn("| `app` | $100.00 | $130.00 | `+30.00` |", out)
        self.assertIn("aws_instance.web", out)
        self.assertEqual(out.count("## PR FinOps Cost Diff Summary"), 0)

    def test_run_url(self):
        self.assertIn("[Workflow run](https://x/y)", r.render_comment(DIFF, opa(), "https://x/y"))
        self.assertNotIn("Workflow run", r.render_comment(DIFF, opa()))

    def test_truncation_keeps_marker_and_limit(self):
        out = r.render_comment(DIFF, opa(deny=["x" * 100 for _ in range(1000)]))
        self.assertLessEqual(len(out), r.MAX_COMMENT_CHARS + 200)
        self.assertTrue(out.startswith(r.MARKER))
        self.assertIn("truncated", out)


class CliTests(unittest.TestCase):
    def _run(self, diff, opa_obj):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "diff.json").write_text(json.dumps(diff))
            (d / "opa.json").write_text(opa_obj if isinstance(opa_obj, str) else json.dumps(opa_obj))
            rc = r.main(["--diff-json", str(d / "diff.json"), "--opa-json", str(d / "opa.json"),
                         "--output-md", str(d / "out.md")])
            out = (d / "out.md").read_text(encoding="utf-8") if (d / "out.md").exists() else None
            return rc, out

    def test_cli_writes_comment(self):
        rc, out = self._run(DIFF, opa(deny=["d"]))
        self.assertEqual(rc, 0)
        self.assertIn(r.MARKER, out)
        self.assertIn("DENY", out)

    def test_cli_fails_on_bad_opa_json(self):
        self.assertEqual(self._run(DIFF, "not json")[0], 1)
        self.assertEqual(self._run(DIFF, {"result": []})[0], 1)

    def test_cli_fails_on_bad_diff(self):
        self.assertEqual(self._run({}, opa())[0], 1)
        self.assertEqual(self._run([], opa())[0], 1)


if __name__ == "__main__":
    unittest.main()
