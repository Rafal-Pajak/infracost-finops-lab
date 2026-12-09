"""Unit tests for scripts/evaluate_pr_diff.py."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluate_pr_diff as epd  # noqa: E402


def write_infracost(path, projects, currency="USD"):
    payload = {"currency": currency, "projects": projects}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class TestEvaluatePrDiff(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_computes_added_modified_and_removed_resources(self):
        base = write_infracost(
            self.dir / "base.json",
            [{"name": "aws-prod", "breakdown": {"resources": [
                {"name": "aws_nat_gateway.nat", "monthlyCost": "63.96"},
                {"name": "aws_instance.legacy", "monthlyCost": "20.00"},
            ]}}],
        )
        prop = write_infracost(
            self.dir / "prop.json",
            [{"name": "aws-prod", "breakdown": {"resources": [
                {"name": "aws_nat_gateway.nat", "monthlyCost": "95.94"},
                {"name": "aws_s3_bucket.logs", "monthlyCost": "5.02"},
            ]}}],
        )
        diff = epd.evaluate_diff(base, prop)
        self.assertEqual(diff["currency"], "USD")
        self.assertEqual(diff["baseline_monthly"], 83.96)
        self.assertEqual(diff["proposed_monthly"], 100.96)
        self.assertEqual(diff["delta_monthly"], 17.00)
        self.assertEqual(diff["delta_annual"], 204.00)
        changes = {c["resource"]: c["change_type"] for c in diff["resource_changes"]}
        self.assertEqual(changes, {
            "aws_instance.legacy": "removed",
            "aws_nat_gateway.nat": "modified",
            "aws_s3_bucket.logs": "added",
        })

    def test_resource_change_contract_and_delta_semantics(self):
        base = write_infracost(
            self.dir / "base.json",
            [{"name": "p", "breakdown": {"resources": [
                {"name": "aws_instance.web", "monthlyCost": "20.00"},
                {"name": "aws_instance.old", "monthlyCost": "50.00"},
            ]}}],
        )
        prop = write_infracost(
            self.dir / "prop.json",
            [{"name": "p", "breakdown": {"resources": [
                {"name": "aws_instance.web", "monthlyCost": "55.00"},
                {"name": "aws_instance.new", "monthlyCost": "45.00"},
            ]}}],
        )
        diff = epd.evaluate_diff(base, prop)
        keys = {"project", "resource", "change_type", "baseline_monthly", "proposed_monthly", "delta_monthly",
                "estimate_status"}
        by_res = {c["resource"]: c for c in diff["resource_changes"]}
        for c in by_res.values():
            self.assertEqual(set(c), keys)
            self.assertIn(c["change_type"], {"added", "modified", "removed"})
        self.assertEqual(by_res["aws_instance.web"]["delta_monthly"], 35.0)
        self.assertEqual(by_res["aws_instance.new"]["change_type"], "added")
        self.assertEqual(by_res["aws_instance.new"]["baseline_monthly"], 0.0)
        self.assertEqual(by_res["aws_instance.new"]["delta_monthly"], 45.0)
        self.assertEqual(by_res["aws_instance.old"]["delta_monthly"], -50.0)

    def test_moved_resource_is_removed_plus_added(self):
        base = write_infracost(
            self.dir / "base.json",
            [{"name": "p", "breakdown": {"resources": [{"name": "aws_instance.a", "monthlyCost": "40.00"}]}}],
        )
        prop = write_infracost(
            self.dir / "prop.json",
            [{"name": "p", "breakdown": {"resources": [{"name": "aws_instance.b", "monthlyCost": "40.00"}]}}],
        )
        diff = epd.evaluate_diff(base, prop)
        by_res = {c["resource"]: c for c in diff["resource_changes"]}
        self.assertEqual(by_res["aws_instance.a"]["change_type"], "removed")
        self.assertEqual(by_res["aws_instance.b"]["change_type"], "added")
        self.assertEqual(by_res["aws_instance.b"]["delta_monthly"], by_res["aws_instance.b"]["proposed_monthly"])

    def test_zero_baseline_sets_delta_pct_to_none(self):
        base = write_infracost(self.dir / "base.json", [{"name": "p", "breakdown": {"resources": []}}])
        prop = write_infracost(
            self.dir / "prop.json",
            [{"name": "p", "breakdown": {"resources": [{"name": "aws_eip.ip", "monthlyCost": "3.65"}]}}],
        )
        diff = epd.evaluate_diff(base, prop)
        self.assertIsNone(diff["delta_pct"])
        self.assertEqual(diff["delta_monthly"], 3.65)

    def test_non_usd_currency_returns_exit_code_1(self):
        base = write_infracost(
            self.dir / "base.json",
            [{"name": "p", "breakdown": {"resources": [{"name": "aws_eip.ip", "monthlyCost": "3.65"}]}}],
            currency="EUR",
        )
        prop = write_infracost(
            self.dir / "prop.json",
            [{"name": "p", "breakdown": {"resources": [{"name": "aws_eip.ip", "monthlyCost": "3.65"}]}}],
            currency="USD",
        )
        out_json = self.dir / "diff.json"
        rc = epd.main([
            "--baseline-json", str(base),
            "--proposed-json", str(prop),
            "--output-json", str(out_json),
        ])
        self.assertEqual(rc, 1)

    def test_cli_writes_json_and_markdown_summary(self):
        base = write_infracost(
            self.dir / "base.json",
            [{"name": "azure-prod", "breakdown": {"resources": [{"name": "azurerm_linux_virtual_machine.v", "monthlyCost": "40.00"}]}}],
        )
        prop = write_infracost(
            self.dir / "prop.json",
            [{"name": "azure-prod", "breakdown": {"resources": [{"name": "azurerm_linux_virtual_machine.v", "monthlyCost": "25.00"}]}}],
        )
        out_json = self.dir / "diff.json"
        out_md = self.dir / "diff.md"
        rc = epd.main([
            "--baseline-json", str(base),
            "--proposed-json", str(prop),
            "--output-json", str(out_json),
            "--output-md", str(out_md),
        ])
        self.assertEqual(rc, 0)
        parsed = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(parsed["delta_monthly"], -15.0)
        self.assertIn("PR FinOps Cost Diff Summary", out_md.read_text(encoding="utf-8"))

    def _res(self, name, **extra):
        return {"name": name, **extra}

    def _one(self, name, resources, summary=None, **top):
        payload = {"currency": "USD", "projects": [{"name": "p", "breakdown": {"resources": resources}}], **top}
        if summary is not None:
            payload["summary"] = summary
        path = self.dir / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def test_detects_incomplete_from_summary_and_null_cost_resources(self):
        base = self._one("base.json", [self._res("aws_instance.a", monthlyCost="10")])
        prop = self._one(
            "prop.json",
            [
                self._res("aws_instance.a", monthlyCost="10"),
                self._res("aws_instance.b", monthlyCost=None, isSupported=False),
                self._res("aws_instance.c", monthlyCost=None, free=True),
                self._res("aws_instance.d", monthlyCost=None, hourlyCost="0.01"),
                self._res("aws_vpc.main", monthlyCost=None),
                self._res("azurerm_resource_group.rg", monthlyCost=None),
            ],
            summary={"totalUnsupportedResources": 2, "totalUnpricedResources": 0},
        )
        diff = epd.evaluate_diff(base, prop)
        self.assertEqual(diff["incomplete_resources"], 3)  # 2 unsupported + 1 null-priced
        self.assertEqual(diff["incomplete_detail"], {"baseline": 0, "proposed": 3, "manual": 0})

    def test_unpriced_summary_is_not_double_counted_with_null_resources(self):
        base = self._one("base.json", [self._res("aws_instance.a", monthlyCost="1")])
        prop = self._one(
            "prop.json",
            [self._res("aws_instance.a", monthlyCost="1"), self._res("aws_instance.b", monthlyCost=None, isSupported=False)],
            summary={"totalUnpricedResources": 1},
        )
        self.assertEqual(epd.evaluate_diff(base, prop)["incomplete_resources"], 1)

    def test_complete_estimate_reports_zero_incomplete(self):
        base = self._one("base.json", [self._res("aws_instance.a", monthlyCost="1")])
        self.assertEqual(epd.evaluate_diff(base, base)["incomplete_resources"], 0)

    def test_manual_incomplete_floor_applies(self):
        base = self._one("base.json", [self._res("aws_instance.a", monthlyCost="1")])
        self.assertEqual(epd.evaluate_diff(base, base, incomplete_resources=4)["incomplete_resources"], 4)

    def test_missing_empty_and_projectless_baseline_have_no_baseline(self):
        prop = self._one("prop.json", [self._res("aws_instance.a", monthlyCost="20")])
        empty = self.dir / "empty.json"
        empty.write_text("  \n", encoding="utf-8")
        projectless = self.dir / "none.json"
        projectless.write_text(json.dumps({"currency": "USD", "projects": []}), encoding="utf-8")
        for baseline in (self.dir / "missing.json", empty, projectless):
            diff = epd.evaluate_diff(baseline, prop)
            self.assertFalse(diff["has_baseline"], baseline.name)
            self.assertEqual(diff["baseline_monthly"], 0.0)
            self.assertEqual(diff["delta_monthly"], 20.0)
            self.assertIsNone(diff["delta_pct"])

    def test_zero_cost_baseline_is_still_a_baseline(self):
        base = self._one("base.json", [])
        prop = self._one("prop.json", [self._res("aws_instance.a", monthlyCost="20")])
        diff = epd.evaluate_diff(base, prop)
        self.assertTrue(diff["has_baseline"])
        self.assertEqual(diff["baseline_monthly"], 0.0)

    def test_markdown_distinguishes_missing_baseline_from_zero(self):
        prop = self._one("prop.json", [self._res("aws_instance.a", monthlyCost="20")])
        missing_md = epd.render_markdown(epd.evaluate_diff(self.dir / "missing.json", prop))
        zero_md = epd.render_markdown(epd.evaluate_diff(self._one("base.json", []), prop))
        self.assertIn("no baseline", missing_md)
        self.assertNotIn("no baseline", zero_md)
        self.assertIn("$0.00/mo", zero_md)

    def test_malformed_baseline_is_still_an_error(self):
        bad = self.dir / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        prop = self._one("prop.json", [])
        rc = epd.main(["--baseline-json", str(bad), "--proposed-json", str(prop),
                       "--output-json", str(self.dir / "o.json")])
        self.assertEqual(rc, 1)

    def test_resolve_approved_delta_sources(self):
        self.assertFalse(epd.resolve_approved_delta(env={}))
        self.assertTrue(epd.resolve_approved_delta(True, env={}))
        self.assertTrue(epd.resolve_approved_delta(env={"FINOPS_APPROVED_DELTA": "true"}))
        self.assertFalse(epd.resolve_approved_delta(env={"FINOPS_APPROVED_DELTA": "false"}))
        self.assertFalse(epd.resolve_approved_delta(env={"FINOPS_APPROVED_DELTA": "maybe"}))

        event = self.dir / "event.json"
        event.write_text(json.dumps({"pull_request": {"labels": [{"name": "finops-approved-delta"}]}}))
        self.assertTrue(epd.resolve_approved_delta(env={}, metadata_path=event))
        simple = self.dir / "simple.json"
        simple.write_text(json.dumps({"labels": ["bug"]}))
        self.assertFalse(epd.resolve_approved_delta(env={}, metadata_path=simple))

    def test_cli_approved_delta_from_flag_label_and_env(self):
        base = self._one("base.json", [self._res("aws_instance.a", monthlyCost="1")])
        prop = self._one("prop.json", [self._res("aws_instance.a", monthlyCost="1")])
        event = self.dir / "event.json"
        event.write_text(json.dumps({"pull_request": {"labels": [{"name": "finops-approved-delta"}]}}))
        cases = [
            ([], {}, False),
            (["--approved-delta"], {}, True),
            (["--pr-metadata-json", str(event)], {}, True),
            ([], {"FINOPS_APPROVED_DELTA": "1"}, True),
        ]
        for extra, env, expected in cases:
            out = self.dir / "o.json"
            with mock.patch.dict("os.environ", env, clear=False):
                if not env:
                    os.environ.pop("FINOPS_APPROVED_DELTA", None)
                rc = epd.main(["--baseline-json", str(base), "--proposed-json", str(prop),
                               "--output-json", str(out), *extra])
            self.assertEqual(rc, 0)
            self.assertIs(json.loads(out.read_text())["approved_delta"], expected, extra)

    def test_estimate_status_complete_incomplete_and_usage(self):
        base = self._one("base.json", [self._res("aws_instance.a", monthlyCost="10")])
        prop = self._one("prop.json", [
            self._res("aws_instance.a", monthlyCost="40"),
            self._res("aws_instance.free", monthlyCost=None, free=True),
            self._res("aws_instance.bad", monthlyCost=None, isSupported=False),
            self._res("aws_lambda_function.fn", monthlyCost=None, costComponents=[
                {"name": "Requests", "usageBased": True, "monthlyCost": None}]),
        ])
        diff = epd.evaluate_diff(base, prop)
        by_res = {c["resource"]: c for c in diff["resource_changes"]}
        self.assertEqual(by_res["aws_instance.a"]["estimate_status"], "complete")
        self.assertEqual(by_res["aws_instance.bad"]["estimate_status"], "incomplete")
        self.assertEqual(by_res["aws_lambda_function.fn"]["estimate_status"], "usage_unestimated")
        self.assertNotIn("aws_instance.free", by_res)  # free and unchanged: complete, no delta
        self.assertEqual(by_res["aws_instance.bad"]["delta_monthly"], 0.0)
        self.assertEqual(by_res["aws_instance.bad"]["change_type"], "added")
        self.assertEqual(diff["incomplete_resources"], 2)

    def test_priced_usage_component_is_complete(self):
        base = self._one("base.json", [self._res("aws_instance.a", monthlyCost="1")])
        prop = self._one("prop.json", [self._res("aws_instance.a", monthlyCost="5", costComponents=[
            {"name": "Usage", "usageBased": True, "monthlyCost": "5"}])])
        diff = epd.evaluate_diff(base, prop)
        self.assertEqual(diff["resource_changes"][0]["estimate_status"], "complete")
        self.assertEqual(diff["incomplete_resources"], 0)

    def test_worst_status_wins_between_baseline_and_proposed(self):
        base = self._one("base.json", [self._res("aws_lambda_function.fn", monthlyCost="5")])
        prop = self._one("prop.json", [self._res("aws_lambda_function.fn", costComponents=[
            {"usageBased": True, "monthlyCost": None}])])
        change = epd.evaluate_diff(base, prop)["resource_changes"][0]
        self.assertEqual(change["estimate_status"], "usage_unestimated")

    def test_hybrid_resource_with_base_cost_is_complete(self):
        base = self._one("base.json", [self._res("aws_nat_gateway.gw", monthlyCost="32.85")])
        prop = self._one("prop.json", [self._res("aws_nat_gateway.gw", monthlyCost="32.85", costComponents=[
            {"name": "NAT gateway", "monthlyCost": "32.85"},
            {"name": "Data processed", "usageBased": True, "monthlyCost": None},
        ])])
        diff = epd.evaluate_diff(base, prop)
        self.assertEqual(diff["incomplete_resources"], 0)
        self.assertEqual(diff["resource_changes"], [])


if __name__ == "__main__":
    unittest.main()
