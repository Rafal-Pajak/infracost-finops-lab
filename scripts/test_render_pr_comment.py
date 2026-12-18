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
    value = {"deny": list(deny), "warn": list(warn)}
    if not deny:
        value["allow"] = True  # OPA omits the undefined `allow` when deny is non-empty
    return {"result": [{"expressions": [{"value": value, "text": "x"}]}]}


class StatusTests(unittest.TestCase):
    def test_allow(self):
        self.assertEqual(r.opa_status(opa()), ("ALLOW", [], []))

    def test_warn(self):
        self.assertEqual(r.opa_status(opa(warn=["w"])), ("WARN", [], ["w"]))

    def test_deny_wins_over_warn(self):
        self.assertEqual(r.opa_status(opa(deny=["d"], warn=["w"]))[0], "DENY")

    def test_complete_response_with_empty_sets_is_allow(self):
        full = {"result": [{"expressions": [{"value": {"allow": True, "deny": [], "warn": []}}]}]}
        self.assertEqual(r.opa_status(full)[0], "ALLOW")

    def test_unwrapped_value(self):
        self.assertEqual(r.opa_status({"deny": ["d"], "warn": []})[0], "DENY")

    def test_incomplete_responses_are_errors_not_allow(self):
        for partial in ({"allow": True}, {"allow": False}, {"warn": []}, {"deny": []},
                        {"deny": [], "warn": []}, {"allow": True, "deny": []},
                        {"allow": True, "deny": ["d"], "warn": []},
                        {"allow": False, "deny": [], "warn": []},
                        {"allow": "yes", "deny": [], "warn": []}):
            for wrapped in (partial, {"result": [{"expressions": [{"value": partial}]}]}):
                with self.assertRaises(r.OpaResultError, msg=repr(partial)):
                    r.opa_status(wrapped)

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


def _rc(res, delta, status="complete", change="added", project="app"):
    return {"project": project, "resource": res, "change_type": change, "baseline_monthly": 0.0,
            "proposed_monthly": delta, "delta_monthly": delta, "estimate_status": status}


class AttributionTests(unittest.TestCase):
    def _diff(self, changes, projects=None):
        return dict(DIFF, resource_changes=changes,
                    projects=projects or [{"project": "app", "baseline_monthly": 0.0,
                                           "proposed_monthly": 10.0, "delta_monthly": 10.0}])

    def test_resource_thresholds_per_project_and_resource(self):
        d = self._diff([_rc("aws_instance.warn", 20.0), _rc("aws_instance.deny", 31.0, project="db"),
                        _rc("aws_instance.small", 15.0), _rc("aws_instance.edge", 30.0)])
        out = r.render_comment(d, opa())
        self.assertIn("### Threshold Attribution & Estimate Status", out)
        self.assertIn("| resource | `app` | `aws_instance.warn` | `+20.00` | > $15/mo (WARN) | `complete` |", out)
        self.assertIn("| resource | `db` | `aws_instance.deny` | `+31.00` | > $30/mo (DENY) | `complete` |", out)
        self.assertIn("| resource | `app` | `aws_instance.edge` | `+30.00` | > $15/mo (WARN) |", out)
        self.assertNotIn("| resource | `app` | `aws_instance.small`", out)

    def test_project_thresholds(self):
        projects = [{"project": "a", "baseline_monthly": 0, "proposed_monthly": 26, "delta_monthly": 26.0},
                    {"project": "b", "baseline_monthly": 0, "proposed_monthly": 51, "delta_monthly": 51.0},
                    {"project": "c", "baseline_monthly": 0, "proposed_monthly": 25, "delta_monthly": 25.0}]
        out = r.render_comment(self._diff([], projects), opa())
        self.assertIn("| project | `a` | *(project total)* | `+26.00` | > $25/mo (WARN) |", out)
        self.assertIn("| project | `b` | *(project total)* | `+51.00` | > $50/mo (DENY) |", out)
        self.assertNotIn("| project | `c` |", out)

    def test_annualized_extrapolation_label_and_value(self):
        out = r.render_comment(self._diff([_rc("aws_instance.x", 20.0)]), opa())
        self.assertIn("Annualized Extrapolation (12 mo, not a budget)", out)
        self.assertIn("`+240.00 USD/yr`", out)

    def test_unestimated_resources_excluded_from_thresholds(self):
        d = self._diff([_rc("aws_instance.bad", 99.0, "incomplete"),
                        _rc("aws_lambda_function.fn", 40.0, "usage_unestimated"),
                        _rc("aws_instance.ok", 40.0)])
        out = r.render_comment(d, opa())
        self.assertIn("Excluded from threshold calculations until data is complete", out)
        self.assertIn("| `app` | `aws_instance.bad` | `incomplete` |", out)
        self.assertIn("| `app` | `aws_lambda_function.fn` | `usage_unestimated` |", out)
        self.assertNotIn("| resource | `app` | `aws_instance.bad`", out)
        self.assertNotIn("| resource | `app` | `aws_lambda_function.fn`", out)
        self.assertIn("| resource | `app` | `aws_instance.ok` | `+40.00` | > $30/mo (DENY) |", out)

    def test_project_with_unestimated_resource_is_marked_incomplete(self):
        projects = [{"project": "app", "baseline_monthly": 0, "proposed_monthly": 60, "delta_monthly": 60.0}]
        out = r.render_comment(self._diff([_rc("aws_instance.bad", 1.0, "incomplete")], projects), opa())
        self.assertIn("> $50/mo (DENY) | `incomplete` |", out)

    def test_legacy_payload_without_status_is_complete(self):
        legacy = _rc("aws_instance.old", 20.0)
        del legacy["estimate_status"]
        out = r.render_comment(self._diff([legacy]), opa())
        self.assertIn("| resource | `app` | `aws_instance.old` | `+20.00` | > $15/mo (WARN) | `complete` |", out)
        self.assertNotIn("Excluded from threshold", out)

    def test_attribution_does_not_change_verdict(self):
        d = self._diff([_rc("aws_instance.deny", 99.0)])
        self.assertIn("ALLOW", r.render_comment(d, opa()).splitlines()[1])
        self.assertIn("DENY", r.render_comment(d, opa(deny=["d"])).splitlines()[1])

    def test_no_threshold_message(self):
        out = r.render_comment(self._diff([_rc("aws_instance.s", 1.0)]), opa())
        self.assertIn("No per-resource or per-project threshold exceeded", out)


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
