"""Unit tests for scripts/evaluate_pr_diff.py."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
