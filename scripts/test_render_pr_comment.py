import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import render_pr_comment as r
import validate_policy_results as v

MANIFEST = v.load_manifest(v.DEFAULT_MANIFEST)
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


def decide(pr_diff=None, infracost=None, ai_k8s=None, input_hashes=None):
    """Evidence (PolicyDecision/v1 dict) built by the real validator from synthetic OPA results."""
    def pick(given, default):  # `{}` is a real (malformed) input, so test for None rather than falsiness
        return default if given is None else given

    results = {"infracost": pick(infracost, opa()), "infracost.ai_k8s": pick(ai_k8s, opa()),
               "infracost.pr_diff": pick(pr_diff, opa())}
    return v.build_decision(MANIFEST, results, input_hashes=input_hashes)


def diff_hash(diff):
    return hashlib.sha256(json.dumps(diff).encode("utf-8")).hexdigest()


def render(diff=DIFF, **kw):
    return r.render_comment(decide(**kw), diff)


class EvidenceValidationTests(unittest.TestCase):
    def test_valid_evidence_accepted(self):
        self.assertEqual(r.validate_evidence(decide())["verdict"], "ALLOW")

    def test_inconsistent_or_foreign_evidence_rejected(self):
        base = decide()
        cases = {
            "not an object": [],
            "wrong schema": dict(base, schema="PolicyDecision/v0"),
            "unknown verdict": dict(base, verdict="PASS"),
            "ALLOW with errors": dict(base, errors=["x"]),
            "ALLOW but incomplete": dict(base, evaluation_complete=False),
            "ALLOW with violations": dict(base, violations=[{"rule_id": "R", "severity": "LOW", "reason": "w"}]),
            "ERROR without errors": dict(base, verdict="ERROR"),
            "WARN with HIGH violation": dict(base, verdict="WARN",
                                             violations=[{"rule_id": "R", "severity": "HIGH", "reason": "d"}]),
            "violations not objects": dict(base, violations=["d"]),
            "no input hashes": {k: v_ for k, v_ in base.items() if k != "input_sha256"},
            "complete is not bool": dict(base, evaluation_complete="yes"),
        }
        for name, bad in cases.items():
            with self.assertRaises(r.EvidenceError, msg=name):
                r.validate_evidence(bad)

    def test_missing_or_unparseable_evidence_file(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(r.EvidenceError):
                r.load_evidence(Path(d) / "absent.json")
            bad = Path(d) / "bad.json"
            bad.write_text("not json", encoding="utf-8")
            with self.assertRaises(r.EvidenceError):
                r.load_evidence(bad)


class OpaContractTests(unittest.TestCase):
    """The renderer's single-result helper still enforces the OPA contract (used by the audit probes)."""

    def test_empty_and_partial_results_raise(self):
        for bad in ({}, {"allow": False}, {"warn": []}, {"deny": []}, {"result": []}):
            with self.assertRaises(r.OpaResultError, msg=repr(bad)):
                r.opa_status(bad)

    def test_complete_results_classify(self):
        self.assertEqual(r.opa_status(opa())[0], "ALLOW")
        self.assertEqual(r.opa_status(opa(warn=["w"]))[0], "WARN")
        self.assertEqual(r.opa_status(opa(deny=["d"], warn=["w"]))[0], "DENY")


class RenderTests(unittest.TestCase):
    def test_marker_first_line_in_all_states(self):
        for ev in (decide(), decide(pr_diff=opa(warn=["w"])), decide(pr_diff=opa(deny=["d"]))):
            self.assertEqual(r.render_comment(ev, DIFF).splitlines()[0], r.MARKER)
        self.assertEqual(r.MARKER, "<!-- finops-pr-diff-bot -->")

    def test_allow_is_policy_verdict_not_ci_pass(self):
        out = render()
        self.assertIn("✅ FinOps Policy Decision: ALLOW", out)
        self.assertIn("**not** an overall CI pass", out)
        self.assertNotIn("Blocking reasons", out)
        self.assertNotIn("### Violations", out)

    def test_warn_lists_violations(self):
        out = render(pr_diff=opa(warn=["warn one", "warn two"]))
        self.assertIn("⚠️ FinOps Policy Decision: WARN", out)
        self.assertIn("- [LOW] `infracost.pr_diff` warn one", out)
        self.assertIn("- [LOW] `infracost.pr_diff` warn two", out)
        self.assertNotIn("[HIGH]", out)

    def test_deny_lists_high_and_low(self):
        out = render(pr_diff=opa(deny=["bad thing"], warn=["meh"]))
        self.assertIn("⛔ FinOps Policy Decision: DENY", out)
        self.assertIn("**This PR is blocked by the FinOps policy gate.**", out)
        self.assertIn("- [HIGH] `infracost.pr_diff` bad thing", out)
        self.assertIn("- [LOW] `infracost.pr_diff` meh", out)

    def test_multiline_message_is_flattened(self):
        self.assertIn("a b c", render(pr_diff=opa(deny=["a\n b\tc"])))

    def test_provenance_line_present(self):
        ev = decide()
        ev.update(head_sha="a" * 40, evaluated_sha="b" * 40, workflow_run_id="42", run_attempt="1",
                  evaluated_at_utc="2026-12-18T10:00:00Z")
        out = r.render_comment(ev, None)
        self.assertIn("head `" + "a" * 40 + "`", out)
        self.assertIn("evaluated `" + "b" * 40 + "`", out)
        self.assertIn("attempt 1", out)

    def test_policy_coverage_table(self):
        out = render()
        self.assertIn("Required policy sets evaluated: 3/3 (complete)", out)
        self.assertIn("| `finops.guardrails.v2027` | TEST_ONLY |", out)

    def test_cost_summary_table(self):
        out = render()
        self.assertIn("### Cost summary", out)
        self.assertIn("| Metric | Value |", out)
        self.assertIn("`$100.00/mo`", out)
        self.assertIn("`$130.00/mo`", out)
        self.assertIn("`+30.00 USD/mo`", out)
        self.assertIn("(+30.00%)", out)
        self.assertIn("| `app` | $100.00 | $130.00 | `+30.00` |", out)
        self.assertIn("aws_instance.web", out)
        self.assertEqual(out.count("## PR FinOps Cost Diff Summary"), 0)

    def test_no_diff_means_no_cost_numbers(self):
        out = r.render_comment(decide(), None)
        self.assertIn("Not shown: no verified PR diff was supplied.", out)
        self.assertNotIn("USD/mo", out)

    def test_run_url(self):
        self.assertIn("[Workflow run](https://x/y)", r.render_comment(decide(), DIFF, "https://x/y"))
        self.assertNotIn("Workflow run", r.render_comment(decide(), DIFF))

    def test_truncation_keeps_marker_and_limit(self):
        # Words, not one long token: a long opaque blob would be redacted by the validator's sanitizer.
        out = render(pr_diff=opa(deny=[f"finding {i} " + "lorem ipsum dolor sit " * 5 for i in range(1000)]))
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
        out = render(d)
        self.assertIn("### Threshold Attribution & Estimate Status", out)
        self.assertIn("| resource | `app` | `aws_instance.warn` | `+20.00` | > $15/mo (WARN) | `complete` |", out)
        self.assertIn("| resource | `db` | `aws_instance.deny` | `+31.00` | > $30/mo (DENY) | `complete` |", out)
        self.assertIn("| resource | `app` | `aws_instance.edge` | `+30.00` | > $15/mo (WARN) |", out)
        self.assertNotIn("| resource | `app` | `aws_instance.small`", out)

    def test_project_thresholds(self):
        projects = [{"project": "a", "baseline_monthly": 0, "proposed_monthly": 26, "delta_monthly": 26.0},
                    {"project": "b", "baseline_monthly": 0, "proposed_monthly": 51, "delta_monthly": 51.0},
                    {"project": "c", "baseline_monthly": 0, "proposed_monthly": 25, "delta_monthly": 25.0}]
        out = render(self._diff([], projects))
        self.assertIn("| project | `a` | *(project total)* | `+26.00` | > $25/mo (WARN) |", out)
        self.assertIn("| project | `b` | *(project total)* | `+51.00` | > $50/mo (DENY) |", out)
        self.assertNotIn("| project | `c` |", out)

    def test_annualized_extrapolation_label_and_value(self):
        out = render(self._diff([_rc("aws_instance.x", 20.0)]))
        self.assertIn("Annualized Extrapolation (12 mo, not a budget)", out)
        self.assertIn("`+240.00 USD/yr`", out)

    def test_unestimated_resources_excluded_from_thresholds(self):
        d = self._diff([_rc("aws_instance.bad", 99.0, "incomplete"),
                        _rc("aws_lambda_function.fn", 40.0, "usage_unestimated"),
                        _rc("aws_instance.ok", 40.0)])
        out = render(d)
        self.assertIn("Excluded from threshold calculations until data is complete", out)
        self.assertIn("| `app` | `aws_instance.bad` | `incomplete` |", out)
        self.assertIn("| `app` | `aws_lambda_function.fn` | `usage_unestimated` |", out)
        self.assertNotIn("| resource | `app` | `aws_instance.bad`", out)
        self.assertNotIn("| resource | `app` | `aws_lambda_function.fn`", out)
        self.assertIn("| resource | `app` | `aws_instance.ok` | `+40.00` | > $30/mo (DENY) |", out)

    def test_project_with_unestimated_resource_is_marked_incomplete(self):
        projects = [{"project": "app", "baseline_monthly": 0, "proposed_monthly": 60, "delta_monthly": 60.0}]
        out = render(self._diff([_rc("aws_instance.bad", 1.0, "incomplete")], projects))
        self.assertIn("> $50/mo (DENY) | `incomplete` |", out)

    def test_legacy_payload_without_status_is_complete(self):
        legacy = _rc("aws_instance.old", 20.0)
        del legacy["estimate_status"]
        out = render(self._diff([legacy]))
        self.assertIn("| resource | `app` | `aws_instance.old` | `+20.00` | > $15/mo (WARN) | `complete` |", out)
        self.assertNotIn("Excluded from threshold", out)

    def test_attribution_does_not_change_verdict(self):
        d = self._diff([_rc("aws_instance.deny", 99.0)])
        self.assertIn("ALLOW", render(d).splitlines()[1])
        self.assertIn("DENY", render(d, pr_diff=opa(deny=["d"])).splitlines()[1])

    def test_no_threshold_message(self):
        out = render(self._diff([_rc("aws_instance.s", 1.0)]))
        self.assertIn("No per-resource or per-project threshold exceeded", out)


class VmDenyScenarioTests(unittest.TestCase):
    """VM 85 -> 90 USD/mo: delta +5 is far below every PR delta limit, but the $80/mo absolute
    per-resource limit in policies/finops_guardrails.rego (Rule 1B) denies it. The verdict must be
    DENY in the PR comment as well as in the validator."""

    MESSAGE = ("FINOPS GUARDRAIL (CI): Resource 'azurerm_linux_virtual_machine.vm' in project 'app' "
               "costs $90/mo, exceeding the $80/mo limit.")
    DIFF = dict(DIFF, baseline_monthly=85.0, proposed_monthly=90.0, delta_monthly=5.0,
                delta_annual=60.0, delta_pct=5.88,
                projects=[{"project": "app", "baseline_monthly": 85.0, "proposed_monthly": 90.0,
                           "delta_monthly": 5.0}],
                resource_changes=[{"project": "app", "resource": "azurerm_linux_virtual_machine.vm",
                                   "change_type": "modified", "baseline_monthly": 85.0,
                                   "proposed_monthly": 90.0, "delta_monthly": 5.0}])

    def test_comment_and_validator_both_deny(self):
        evidence = decide(infracost=opa(deny=[self.MESSAGE]),
                          input_hashes={"infracost.pr_diff": diff_hash(self.DIFF)})
        self.assertEqual(evidence["verdict"], "DENY")
        self.assertEqual(evidence["policy_results"]["infracost"], "DENY")
        self.assertEqual(evidence["policy_results"]["infracost.pr_diff"], "ALLOW")
        out = r.render_comment(evidence, self.DIFF)
        self.assertIn("⛔ FinOps Policy Decision: DENY", out)
        self.assertIn("$80/mo limit", out)
        self.assertIn("`+5.00 USD/mo`", out)

    def test_pr_diff_alone_would_allow_the_change(self):
        evidence = decide()
        self.assertEqual(evidence["verdict"], "ALLOW")
        self.assertIn("✅ FinOps Policy Decision: ALLOW", r.render_comment(evidence, self.DIFF))


class FailClosedTests(unittest.TestCase):
    def test_error_keeps_known_deny_violations_in_comment(self):
        evidence = decide(infracost=opa(deny=["[FINOPS-01] too costly 'aws_instance.a'"]),
                          ai_k8s={})  # malformed result for a required set -> ERROR
        self.assertEqual(evidence["verdict"], "ERROR")
        out = r.render_comment(evidence, DIFF)
        self.assertIn("❌ FinOps Policy Decision: ERROR", out)
        self.assertIn("### Errors", out)
        self.assertIn("infracost.ai_k8s", out)
        self.assertIn("### Violations", out)
        self.assertIn("[HIGH] `FINOPS-01` `aws_instance.a`", out)
        self.assertIn("blocked", out)

    def test_decision_unavailable_text(self):
        out = r.render_unavailable("policy evidence is not valid JSON", "https://x/y")
        self.assertTrue(out.startswith(r.MARKER))
        self.assertIn("UNAVAILABLE", out)
        self.assertIn("Decision unavailable", out)
        self.assertIn("fail closed", out)
        self.assertIn("[Workflow run](https://x/y)", out)


class CliTests(unittest.TestCase):
    def run_cli(self, evidence=None, diff=None, *, evidence_text=None, diff_text=None):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ev_path = d / "evidence.json"
            if evidence_text is not None:
                ev_path.write_text(evidence_text, encoding="utf-8")
            elif evidence is not None:
                ev_path.write_text(json.dumps(evidence), encoding="utf-8")
            argv = ["--evidence-json", str(ev_path), "--output-md", str(d / "out.md")]
            if diff is not None or diff_text is not None:
                diff_file = d / "diff.json"
                diff_file.write_text(diff_text if diff_text is not None else json.dumps(diff), encoding="utf-8")
                argv += ["--diff-json", str(diff_file)]
            with contextlib.redirect_stderr(io.StringIO()):
                rc = r.main(argv)
            return rc, (d / "out.md").read_text(encoding="utf-8")

    def test_writes_comment_for_valid_evidence_with_verified_diff(self):
        ev = decide(pr_diff=opa(deny=["d"]), input_hashes={"infracost.pr_diff": diff_hash(DIFF)})
        rc, out = self.run_cli(ev, DIFF)
        self.assertEqual(rc, 0)
        self.assertIn("FinOps Policy Decision: DENY", out)
        self.assertIn("`+30.00 USD/mo`", out)

    def test_missing_evidence_renders_unavailable_and_fails(self):
        rc, out = self.run_cli(evidence=None, diff=DIFF)
        self.assertEqual(rc, 1)
        self.assertIn("Decision unavailable", out)
        self.assertNotIn("USD/mo", out)

    def test_invalid_evidence_json_renders_unavailable_and_fails(self):
        rc, out = self.run_cli(evidence_text="not json")
        self.assertEqual(rc, 1)
        self.assertIn("UNAVAILABLE", out)

    def test_evidence_is_only_source_of_verdict_not_opa_json(self):
        # Evidence says ALLOW; an OPA-style payload passed as evidence is rejected, never trusted.
        rc, out = self.run_cli(evidence=opa(deny=["d"]), diff=DIFF)
        self.assertEqual(rc, 1)
        self.assertIn("UNAVAILABLE", out)


class DiffVerificationTests(unittest.TestCase):
    def run_cli(self, ev, diff_text):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "ev.json").write_text(json.dumps(ev), encoding="utf-8")
            (d / "diff.json").write_text(diff_text, encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()):
                rc = r.main(["--evidence-json", str(d / "ev.json"), "--diff-json", str(d / "diff.json"),
                             "--output-md", str(d / "out.md")])
            return rc, (d / "out.md").read_text(encoding="utf-8")

    def test_hash_mismatch_fails_closed(self):
        # Evidence was produced from DIFF; the file handed to the renderer is a different (+40) diff.
        ev = decide(input_hashes={"infracost.pr_diff": diff_hash(DIFF)})
        tampered = dict(DIFF, delta_monthly=40.0)
        rc, out = self.run_cli(ev, json.dumps(tampered))
        self.assertEqual(rc, 1)
        self.assertIn("UNAVAILABLE", out)
        self.assertIn("does not match evidence", out)
        self.assertNotIn("+40.00", out)
        self.assertNotIn("FinOps Policy Decision: ALLOW", out)

    def test_byte_level_change_fails_closed(self):
        ev = decide(input_hashes={"infracost.pr_diff": diff_hash(DIFF)})
        rc, out = self.run_cli(ev, json.dumps(DIFF, indent=2))  # same JSON content, different bytes
        self.assertEqual(rc, 1)
        self.assertIn("UNAVAILABLE", out)

    def test_missing_recorded_hash_fails_closed(self):
        for recorded in ({}, {"infracost.pr_diff": "unavailable"}, {"infracost.pr_diff": "f" * 10}):
            ev = decide(input_hashes=recorded)
            rc, out = self.run_cli(ev, json.dumps(DIFF))
            self.assertEqual(rc, 1, repr(recorded))
            self.assertIn("UNAVAILABLE", out, repr(recorded))

    def test_matching_hash_allows_cost_numbers(self):
        ev = decide(input_hashes={"infracost.pr_diff": diff_hash(DIFF)})
        rc, out = self.run_cli(ev, json.dumps(DIFF))
        self.assertEqual(rc, 0)
        self.assertIn("`+30.00 USD/mo`", out)


if __name__ == "__main__":
    unittest.main()
