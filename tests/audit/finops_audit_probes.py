#!/usr/bin/env python3
"""Independent regression probes for infracost-finops-lab, baseline 7dfddcc.

Run from the root of a TRUSTED checkout with Python 3.12 and OPA 1.1.0 on PATH.
    python3 /path/to/finops_audit_probes.py -v

These are regression tests and must all pass on main (CI step: Run Independent Audit Regression Probes).
Only synthetic data and the sample CSVs are used. No network, Terraform, MCP SDK,
cloud account or apply is needed. Temporary Terraform snippets exercise the
line-based planner only. They are not intended for deployment. If the Rego
package is renamed, update HCL_RULE or supply the query in the environment.
The tests import Python from the checkout. Use a disposable offline environment.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path.cwd()
if not (ROOT / "tools/finops_readonly.py").is_file():
    sys.exit("Run this script from the root of infracost-finops-lab.")
sys.path[:0] = [str(ROOT / sub) for sub in
                ("tools", "scripts", "examples/ai-k8s-unit-economics", ".")]
import finops_readonly as ro
import generate_remediation_pr as gen
import render_pr_comment as comment
import unit_economics_report as ue
import validate_policy_results as vpr
from finops_core import dollars_to_cents

HCL_RULE = os.getenv("HCL_RULE", "data.finops.guardrails.v2027.deny_ai_without_guardrails")
REGISTER = ("| OPT-001 | Azure (dev-app) | Rightsize VMs from `Standard_D4s_v5` "
            "to `Standard_B2ls_v2` for dev | $10 | $120 | Low | Low | Approved | Test |\n")


def vm(env):
    return f'''resource "azurerm_linux_virtual_machine" "{env}" {{
  size = "Standard_D4s_v5"
  tags = {{ Environment = "{env}", Owner = "team", CostCenter = "CC-1" }}
}}
'''


def evaluate(query, payload):
    cmd = [os.getenv("OPA", "opa"), "eval", "--format", "json", "--stdin-input",
           "--strict-builtin-errors", "-d", "policies", query]
    result = subprocess.run(cmd, text=True, capture_output=True,
                            input=json.dumps(payload), timeout=15, check=True)
    expressions = json.loads(result.stdout).get("result", [])
    if not expressions:
        return None
    return expressions[0]["expressions"][0]["value"]


class Remediation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "docs").mkdir()
        (self.root / "azure").mkdir()
        (self.root / "docs/opportunity-register.md").write_text(REGISTER, encoding="utf-8")
        self.tf = self.root / "azure/main.tf"
        self.tf.write_text(vm("dev"), encoding="utf-8")

    def test_non_empty_intent(self):
        before = self.tf.read_bytes()
        plan = json.loads(ro.remediation_plan(self.root, "OPT-001"))
        self.assertEqual(self.tf.read_bytes(), before)
        self.assertIs(plan["read_only"], True)
        self.assertIs(plan["auto_merge"], False)
        self.assertEqual(plan["affected_files"], ["azure/main.tf"])
        self.assertIn('+  size = "Standard_B2ls_v2"', plan["unified_diff"])

    def test_dev_does_not_target_prod(self):
        self.tf.write_text(vm("dev") + vm("prod"), encoding="utf-8")
        try:
            action = gen.extract_remediation(gen.parse_register(REGISTER)[0])
            changes = gen.plan_action_changes(self.root / "azure", action)
        except gen.RemediationError:
            return  # Rejecting an ambiguous request is acceptable.
        if self.tf in changes:
            self.assertIn(vm("prod"), changes[self.tf][1])

    def test_prod_via_common_tags_untouched_by_dev_opportunity(self):
        locals_ = 'locals {\n  common_tags = { Environment = "prod" }\n}\n'
        body = locals_ + 'resource "azurerm_linux_virtual_machine" "vm_app_prod_01" {\n' \
            '  size = "Standard_D4s_v5"\n  tags = local.common_tags\n}\n'
        self.tf.write_text(body, encoding="utf-8")
        try:
            plan = json.loads(ro.remediation_plan(self.root, "OPT-001"))
        except gen.RemediationError:
            return
        self.assertEqual(plan["affected_files"], [])
        self.assertEqual(self.tf.read_text(encoding="utf-8"), body)

    def test_unrecognized_environment_blocked_for_mcp(self):
        (self.root / "docs/opportunity-register.md").write_text(
            REGISTER.replace(" for dev", "").replace("dev-app", "app"), encoding="utf-8")
        with self.assertRaises(gen.RemediationError):
            ro.remediation_plan(self.root, "OPT-001")

    def test_two_dev_resources_same_sku_ambiguous(self):
        self.tf.write_text(vm("dev") + vm("dev2"), encoding="utf-8")
        with self.assertRaises(gen.RemediationError) as ctx:
            ro.remediation_plan(self.root, "OPT-001")
        self.assertIn("AMBIGUOUS_TARGET", str(ctx.exception))

    def test_duplicate_register_entry_rejected(self):
        with self.assertRaises((ValueError, gen.RemediationError)):
            gen.find_opportunity(gen.parse_register(REGISTER * 2), "OPT-001")


class Policy(unittest.TestCase):
    def ai(self, tags):
        rc = {"type": "aws_bedrockagent_agent", "address": "aws_bedrockagent_agent.lab",
              "change": {"actions": ["create"], "after": {"tags": tags}, "after_unknown": {}}}
        result = evaluate(HCL_RULE, {"format_version": "1.2", "resource_changes": [rc]})
        self.assertIsInstance(result, list, "Missing Rego decision or wrong query")
        return result

    def test_no_tags_denied(self):
        self.assertTrue(self.ai({}))

    def test_one_tag_denied(self):
        self.assertTrue(self.ai({"ai-budget-tier": "standard"}))

    def test_missing_budget_denied(self):
        self.assertTrue(self.ai({"ai-caching-enabled": "false"}))

    def test_valid_tags_accepted(self):
        self.assertEqual(self.ai({"ai-caching-enabled": "true", "ai-budget-tier": "standard"}), [])

    def test_empty_cost_input_cannot_authorize(self):
        self.assertIsNot(evaluate("data.infracost.pr_diff.allow", {}), True)

    def test_empty_opa_output_cannot_authorize(self):
        try:
            status = comment.opa_status({})[0]
        except comment.OpaResultError:
            return
        self.assertNotIn(status, ("ALLOW", "WARN"))


class FailClosedDecision(unittest.TestCase):
    """P5.2: incomplete evidence must never become ALLOW."""

    def test_partial_opa_responses_are_error_in_renderer(self):
        for partial in ({"allow": False}, {"warn": []}, {"deny": []}):
            with self.assertRaises(comment.OpaResultError, msg=repr(partial)):
                comment.opa_status(partial)

    def test_partial_opa_responses_are_error_in_validator(self):
        manifest = vpr.load_manifest(ROOT / "policies/manifest.json")
        ok = {"allow": True, "deny": [], "warn": []}
        for partial in ({"allow": False}, {"warn": []}, {"deny": []}):
            decision = vpr.build_decision(manifest, {
                "infracost": ok, "infracost.ai_k8s": ok, "infracost.pr_diff": partial})
            self.assertEqual(decision["policy_results"]["infracost.pr_diff"], "ERROR", repr(partial))
            self.assertEqual(decision["verdict"], "ERROR")

    def test_empty_input_cannot_allow_infracost_sets(self):
        for query in ("data.infracost.allow", "data.infracost.ai_k8s.allow"):
            self.assertIsNot(evaluate(query, {}), True, query)

    def test_missing_manifest_policy_set_is_error(self):
        manifest = vpr.load_manifest(ROOT / "policies/manifest.json")
        ok = {"allow": True, "deny": [], "warn": []}
        required = [s["id"] for s in manifest["policy_sets"] if s["required"]]
        self.assertGreaterEqual(len(required), 3)
        for missing in required:
            results = {i: ok for i in required if i != missing}
            decision = vpr.build_decision(manifest, results)
            self.assertEqual(decision["verdict"], "ERROR", missing)
            self.assertFalse(decision["evaluation_complete"])
            self.assertEqual(decision["policy_results"][missing], "ERROR")

    def test_wrong_set_id_does_not_satisfy_manifest(self):
        manifest = vpr.load_manifest(ROOT / "policies/manifest.json")
        ok = {"allow": True, "deny": [], "warn": []}
        results = {"infracost": ok, "infracost.ai_k8s": ok, "infracost.other": ok}
        self.assertEqual(vpr.build_decision(manifest, results)["verdict"], "ERROR")

    def test_hcl_set_without_plan_is_test_only_not_allow(self):
        manifest = vpr.load_manifest(ROOT / "policies/manifest.json")
        ok = {"allow": True, "deny": [], "warn": []}
        results = {i: ok for i in ("infracost", "infracost.ai_k8s", "infracost.pr_diff")}
        self.assertEqual(vpr.build_decision(manifest, results)["policy_results"]["finops.guardrails.v2027"], "TEST_ONLY")
        required = vpr.build_decision(manifest, results, require=["finops.guardrails.v2027"])
        self.assertEqual(required["verdict"], "ERROR")


class Exceptions(unittest.TestCase):
    """P5.3: the checked-in registry through the real OPA module with a fixed clock."""

    def decide(self, now, violations, approvers=("finops-approver",), complete=True):
        gov = ROOT / "governance"
        payload = {"now": now, "evaluation_complete": complete, "violations": violations,
                   "registry": json.loads((gov / "exceptions.json").read_text()),
                   "catalog": json.loads((gov / "control-catalog.json").read_text()),
                   "approvers": list(approvers)}
        return evaluate("data.governance.exceptions.status", payload)

    VIOLATION = {"policy_id": "FINOPS-HCL-01", "resource": "aws_ebs_volume.legacy_data", "environment": "prod"}

    def test_scoped_exception_allows_only_its_scope(self):
        self.assertEqual(self.decide("2027-01-15T00:00:00Z", [self.VIOLATION]), "ALLOW")
        other = dict(self.VIOLATION, resource="aws_ebs_volume.other")
        self.assertEqual(self.decide("2027-01-15T00:00:00Z", [other]), "DENY")

    def test_expired_or_unapproved_exception_denies(self):
        self.assertEqual(self.decide("2027-03-31T23:59:59Z", [self.VIOLATION]), "DENY")
        self.assertEqual(self.decide("2027-01-15T00:00:00Z", [self.VIOLATION], approvers=()), "DENY")

    def test_incomplete_evaluation_is_error_despite_exception(self):
        self.assertEqual(self.decide("2027-01-15T00:00:00Z", [self.VIOLATION], complete=False), "ERROR")


class Money(unittest.TestCase):
    def test_rounding_matches_canonical_contract(self):
        values = ("0.005", "1.005", "-1.005")
        self.assertEqual(list(map(ue.to_cents, values)), list(map(dollars_to_cents, values)))

    def test_nonfinite_price_rejected(self):
        with self.assertRaises(ValueError):
            ue.calculate_tokenomics_cost(1, 0, 0, 0, float("nan"), 0, 0, 0)

    def test_fractional_token_count_rejected(self):
        for bad in (1.5, True, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError, msg=repr(bad)):
                ue.calculate_tokenomics_cost(bad, 0, 0, 0, 1e-6, 1e-6, 1e-6, 1e-6)

    def test_missing_component_propagates(self):
        self.assertIsNone(ue.calculate_tokenomics_cost(1, None, 2, 0, 1, 1, 1, 1))

    def test_sample_reconciliation_unchanged(self):
        report = ue.build_report()
        self.assertTrue(report["reconciled"])
        self.assertEqual([report["by_month"][m]["effective_total"] for m in report["months"]],
                         [294006, 323399, 372026])


if __name__ == "__main__":
    unittest.main()
