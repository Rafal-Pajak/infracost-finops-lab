import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_policy_results as v  # noqa: E402

MANIFEST = v.load_manifest(v.DEFAULT_MANIFEST)
ALL_IDS = ("infracost", "infracost.ai_k8s", "infracost.pr_diff", "finops.guardrails.v2027")


def ok(deny=(), warn=()):
    value = {"deny": list(deny), "warn": list(warn)}
    if not deny:
        value["allow"] = True
    return {"result": [{"expressions": [{"value": value}]}]}


def hcl(deny=(), warn=()):
    value = {"deny_implicit_gp2": list(deny), "deny_ai_without_guardrails": [], "warn_legacy_instance_generation": list(warn)}
    return {"result": [{"expressions": [{"value": value}]}]}


def results(**over):
    base = {"infracost": ok(), "infracost.ai_k8s": ok(), "infracost.pr_diff": ok()}
    base.update({k.replace("__", "."): val for k, val in over.items()})
    return base


def decide(res, **kw):
    return v.build_decision(MANIFEST, res, **kw)


class ManifestTests(unittest.TestCase):
    def test_manifest_lists_the_four_policy_sets(self):
        self.assertEqual([s["id"] for s in MANIFEST["policy_sets"]], list(ALL_IDS))

    def test_manifest_rego_files_exist(self):
        for s in MANIFEST["policy_sets"]:
            for rel in s["rego"]:
                self.assertTrue((v.ROOT / rel).is_file(), rel)

    def test_invalid_manifest_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m.json"
            for bad in ("{", "{}", json.dumps({"schema": "PolicyManifest/v1", "policy_sets": []})):
                p.write_text(bad)
                with self.assertRaises(v.PolicyValidationError):
                    v.load_manifest(p)


class DecisionTests(unittest.TestCase):
    def test_all_clear_is_allow_and_hcl_is_test_only(self):
        d = decide(results())
        self.assertEqual(d["verdict"], "ALLOW")
        self.assertTrue(d["evaluation_complete"])
        self.assertEqual(d["policy_results"]["finops.guardrails.v2027"], "TEST_ONLY")
        self.assertEqual((d["policies_expected"], d["policies_evaluated"], d["policies_skipped"]), (3, 3, 1))

    def test_with_plan_all_four_evaluated(self):
        d = decide(results(finops__guardrails__v2027=hcl()))
        self.assertEqual(d["policy_results"]["finops.guardrails.v2027"], "ALLOW")
        self.assertEqual(d["policies_skipped"], 0)

    def test_warn_only_is_warn(self):
        self.assertEqual(decide(results(infracost=ok(warn=["w"])))["verdict"], "WARN")

    def test_precedence_error_over_deny_over_warn_over_allow(self):
        self.assertEqual(v.worst("ALLOW", "WARN"), "WARN")
        self.assertEqual(v.worst("WARN", "DENY", "ALLOW"), "DENY")
        self.assertEqual(v.worst("DENY", "ERROR", "WARN"), "ERROR")
        d = decide(results(infracost=ok(deny=["[X-1] bad 'aws_instance.a'"]), infracost__pr_diff={"allow": False}))
        self.assertEqual(d["verdict"], "ERROR")
        self.assertEqual(d["policy_results"]["infracost"], "DENY")

    def test_known_deny_is_kept_when_another_set_errors(self):
        d = decide(results(infracost=ok(deny=["[FINOPS-01] too costly 'aws_instance.a'"]), infracost__ai_k8s={}))
        self.assertEqual(d["verdict"], "ERROR")
        self.assertEqual([x["rule_id"] for x in d["violations"]], ["FINOPS-01"])
        self.assertEqual(d["violations"][0]["resource"], "aws_instance.a")

    def test_deny_beats_warn(self):
        d = decide(results(infracost=ok(deny=["d"]), infracost__ai_k8s=ok(warn=["w"])))
        self.assertEqual(d["verdict"], "DENY")
        self.assertEqual(len(d["violations"]), 2)

    def test_incomplete_responses_are_error(self):
        for bad in ({"allow": False}, {"warn": []}, {"deny": []}, {"allow": True}, {}, [], {"deny": "x", "warn": []},
                    {"allow": True, "deny": ["d"], "warn": []}, {"allow": False, "deny": [], "warn": []},
                    {"result": []}):
            d = decide(results(infracost__pr_diff=bad))
            self.assertEqual(d["policy_results"]["infracost.pr_diff"], "ERROR", repr(bad))
            self.assertEqual(d["verdict"], "ERROR")
            self.assertFalse(d["evaluation_complete"])

    def test_missing_required_set_is_error_by_id_not_count(self):
        res = results()
        del res["infracost.ai_k8s"]
        res["bogus.extra"] = ok()  # same count as expected, wrong identity
        d = decide(res)
        self.assertEqual(len(res), 3)
        self.assertEqual(d["verdict"], "ERROR")
        self.assertEqual(d["policy_results"]["infracost.ai_k8s"], "ERROR")
        self.assertEqual(d["policy_results"]["bogus.extra"], "ERROR")
        self.assertFalse(d["evaluation_complete"])
        self.assertEqual(d["policy_ids_skipped"], ["finops.guardrails.v2027", "infracost.ai_k8s"])

    def test_required_hcl_without_plan_is_error(self):
        d = decide(results(), require=["finops.guardrails.v2027"])
        self.assertEqual(d["policy_results"]["finops.guardrails.v2027"], "ERROR")
        self.assertEqual(d["verdict"], "ERROR")

    def test_unknown_required_set_is_error(self):
        self.assertEqual(decide(results(), require=["nope"])["verdict"], "ERROR")

    def test_unreadable_result_is_error(self):
        d = decide(results(infracost=ValueError("result file unreadable")))
        self.assertEqual(d["verdict"], "ERROR")

    def test_hcl_requires_deny_rules(self):
        empty = {"result": [{"expressions": [{"value": {}}]}]}
        d = decide(results(finops__guardrails__v2027=empty))
        self.assertEqual(d["policy_results"]["finops.guardrails.v2027"], "ERROR")

    def test_hcl_deny_and_warn(self):
        d = decide(results(finops__guardrails__v2027=hcl(deny=["[FINOPS-HCL-01] 'aws_ebs_volume.a' uses gp2"])))
        self.assertEqual(d["verdict"], "DENY")
        self.assertEqual(d["violations"][0]["rule_id"], "FINOPS-HCL-01")
        self.assertEqual(decide(results(finops__guardrails__v2027=hcl(warn=["w"])))["verdict"], "WARN")

    def test_evidence_schema_fields(self):
        d = decide(results(), commit_sha="abc", base_sha="def", workflow_run_id="42")
        for key in ("schema", "commit_sha", "base_sha", "workflow_run_id", "evaluation_complete", "policies_expected",
                    "policies_evaluated", "policies_skipped", "policy_results", "verdict", "violations"):
            self.assertIn(key, d)
        self.assertEqual(d["schema"], "PolicyDecision/v1")
        self.assertEqual((d["commit_sha"], d["base_sha"], d["workflow_run_id"]), ("abc", "def", "42"))


class RedactionTests(unittest.TestCase):
    def test_secrets_are_redacted_in_violations(self):
        secret = "hunter2-AKIAIOSFODNN7EXAMPLEwJalrXUtnFEMIbPxRfiCYEXAMPLEKEY"
        msg = f"[FINOPS-X-1] 'aws_db_instance.a' password = {secret} token: abc123"
        d = decide(results(infracost=ok(deny=[msg])))
        text = json.dumps(d)
        self.assertNotIn("hunter2", text)
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", text)
        self.assertNotIn("abc123", text)

    def test_reason_is_bounded_single_line(self):
        d = decide(results(infracost=ok(deny=["a\n" * 500])))
        reason = d["violations"][0]["reason"]
        self.assertLessEqual(len(reason), v.MAX_REASON)
        self.assertNotIn("\n", reason)

    def test_raw_plan_never_copied_into_evidence(self):
        plan = {"resource_changes": [{"address": "a", "change": {"after": {"master_password": "s3cr3t-value"}}}]}
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            plan_path = d / "plan.json"
            plan_path.write_text(json.dumps(plan))
            res = {k: d / f"{k}.json" for k in ("infracost", "infracost.ai_k8s", "infracost.pr_diff")}
            for p in res.values():
                p.write_text(json.dumps(ok()))
            hcl_path = d / "hcl.json"
            hcl_path.write_text(json.dumps(hcl()))
            out, md = d / "ev.json", d / "ev.md"
            argv = [a for k, p in res.items() for a in ("--result", f"{k}={p}")]
            argv += ["--result", f"finops.guardrails.v2027={hcl_path}",
                     "--input", f"finops.guardrails.v2027={plan_path}",
                     "--output-json", str(out), "--output-md", str(md)]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(v.main(argv), 0)
            evidence = out.read_text()
            self.assertNotIn("s3cr3t-value", evidence + md.read_text())
            data = json.loads(evidence)
            self.assertEqual(len(data["input_sha256"]["finops.guardrails.v2027"]), 64)


VM_MESSAGE = ("FINOPS GUARDRAIL (CI): Resource 'azurerm_linux_virtual_machine.vm' in project 'app' "
              "costs $90/mo, exceeding the $80/mo limit.")  # real text from finops_guardrails.rego Rule 1B


class ProvenanceTests(unittest.TestCase):
    PROV = {"repository": "owner/repo", "pr_number": "7", "head_sha": "a" * 40,
            "run_attempt": "2", "evaluated_at_utc": "2026-12-18T10:00:00Z"}

    def test_provenance_fields_recorded(self):
        d = decide(results(), commit_sha="abc", base_sha="def", workflow_run_id="42",
                   provenance=dict(self.PROV, evaluated_sha="b" * 40))
        self.assertEqual(d["repository"], "owner/repo")
        self.assertEqual(d["pr_number"], "7")
        self.assertEqual(d["head_sha"], "a" * 40)
        self.assertEqual(d["evaluated_sha"], "b" * 40)
        self.assertEqual(d["run_attempt"], "2")
        self.assertEqual(d["evaluated_at_utc"], "2026-12-18T10:00:00Z")
        self.assertEqual((d["base_sha"], d["workflow_run_id"], d["commit_sha"]), ("def", "42", "abc"))

    def test_missing_provenance_is_empty_not_invented(self):
        d = decide(results())
        for key in ("repository", "pr_number", "head_sha", "evaluated_sha", "run_attempt", "evaluated_at_utc"):
            self.assertIn(key, d)
        self.assertEqual(d["evaluated_sha"], "unavailable")
        self.assertEqual(d["repository"], "")

    def test_git_head_sha_is_unavailable_outside_a_repository(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(v.git_head_sha(Path(d)), "unavailable")

    def test_git_head_sha_matches_rev_parse_in_this_checkout(self):
        import re
        import subprocess
        expected = subprocess.run(["git", "rev-parse", "HEAD"], cwd=v.ROOT, capture_output=True, text=True).stdout.strip()
        if not re.fullmatch(r"[0-9a-f]{40}", expected):
            self.skipTest("not a git checkout")
        self.assertEqual(v.git_head_sha(v.ROOT), expected)

    def test_cli_writes_provenance_to_evidence(self):
        import re
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            files = {k: d / f"{k}.json" for k in ("infracost", "infracost.ai_k8s", "infracost.pr_diff")}
            for p in files.values():
                p.write_text(json.dumps(ok()))
            out = d / "ev.json"
            argv = [a for k, p in files.items() for a in ("--result", f"{k}={p}")]
            argv += ["--repository", "owner/repo", "--pr-number", "7", "--head-sha", "c" * 40,
                     "--run-attempt", "3", "--output-json", str(out)]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(v.main(argv), 0)
            data = json.loads(out.read_text())
        self.assertEqual((data["repository"], data["pr_number"], data["head_sha"], data["run_attempt"]),
                         ("owner/repo", "7", "c" * 40, "3"))
        self.assertTrue(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", data["evaluated_at_utc"]))
        self.assertEqual(data["evaluated_sha"], v.git_head_sha())


class VmAbsoluteLimitTests(unittest.TestCase):
    """VM 85 -> 90 USD/mo: PR delta is +5 (allowed by pr_diff), but the $80/mo absolute limit denies it."""

    def test_vm_85_to_90_is_deny_in_unified_validator(self):
        d = decide(results(infracost=ok(deny=[VM_MESSAGE])))
        self.assertEqual(d["verdict"], "DENY")
        self.assertEqual(d["policy_results"], {"finops.guardrails.v2027": "TEST_ONLY", "infracost": "DENY",
                                               "infracost.ai_k8s": "ALLOW", "infracost.pr_diff": "ALLOW"})
        self.assertEqual(d["violations"][0]["resource"], "azurerm_linux_virtual_machine.vm")
        self.assertIn("$80/mo limit", d["violations"][0]["reason"])

    def test_vm_85_to_90_exit_code_1_through_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            files = {"infracost": ok(deny=[VM_MESSAGE]), "infracost.ai_k8s": ok(), "infracost.pr_diff": ok()}
            argv = []
            for k, val in files.items():
                p = tmp / f"{k}.json"
                p.write_text(json.dumps(val))
                argv += ["--result", f"{k}={p}"]
            out = tmp / "ev.json"
            with redirect_stdout(io.StringIO()):
                code = v.main([*argv, "--output-json", str(out)])
            self.assertEqual(code, 1)
            self.assertEqual(json.loads(out.read_text())["verdict"], "DENY")

    def test_vm_at_80_is_not_deny(self):
        d = decide(results(infracost=ok(warn=["FINOPS WARNING (CI): approaching the $80/mo limit."])))
        self.assertEqual(d["verdict"], "WARN")


class CliTests(unittest.TestCase):
    def run_cli(self, files, *extra):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            argv = []
            for k, val in files.items():
                p = d / (k + ".json")
                if val is not None:
                    p.write_text(json.dumps(val))
                argv += ["--result", f"{k}={p}"]
            out = d / "evidence.json"
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = v.main([*argv, *extra, "--output-json", str(out)])
            return code, json.loads(out.read_text()) if out.exists() else None

    def test_evidence_written_and_exit_1_on_deny(self):
        code, ev = self.run_cli({"infracost": ok(deny=["d"]), "infracost.ai_k8s": ok(), "infracost.pr_diff": ok()})
        self.assertEqual((code, ev["verdict"]), (1, "DENY"))

    def test_missing_file_is_error_but_evidence_still_written(self):
        code, ev = self.run_cli({"infracost": None, "infracost.ai_k8s": ok(), "infracost.pr_diff": ok()})
        self.assertEqual((code, ev["verdict"]), (1, "ERROR"))

    def test_allow_exit_0(self):
        code, ev = self.run_cli({"infracost": ok(), "infracost.ai_k8s": ok(), "infracost.pr_diff": ok()})
        self.assertEqual((code, ev["verdict"]), (0, "ALLOW"))

    def test_no_results_at_all_is_error(self):
        code, ev = self.run_cli({})
        self.assertEqual((code, ev["verdict"]), (1, "ERROR"))

    def test_bad_arguments_exit_2(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(v.main(["--result", "nopath", "--output-json", "/tmp/x.json"]), 2)
            self.assertEqual(v.main(["--manifest", "/nonexistent.json", "--output-json", "/tmp/x.json"]), 2)


if __name__ == "__main__":
    unittest.main()
