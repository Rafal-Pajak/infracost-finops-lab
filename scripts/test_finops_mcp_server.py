"""Tests for the read-only FinOps MCP helpers (stdlib only; the ``mcp`` package is not needed)."""

import ast
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS = REPO_ROOT / "tools"
sys.path.insert(0, str(TOOLS))

import finops_readonly as ro  # noqa: E402


class _Repo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()
        self.outside = Path(self._tmp.name) / "outside"
        self.outside.mkdir()
        (self.outside / "secret.txt").write_text("TOP-SECRET")

    def write(self, rel, text="x"):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p


class TestSafeResolve(_Repo):
    def test_traversal_is_denied(self):
        for bad in ("..", "../outside", "a/../../outside"):
            with self.assertRaises(ValueError, msg=bad):
                ro.safe_resolve(self.root, bad)

    def test_absolute_path_is_denied(self):
        with self.assertRaises(ValueError):
            ro.safe_resolve(self.root, str(self.outside))

    def test_symlink_escape_is_denied(self):
        (self.root / "link").symlink_to(self.outside)
        with self.assertRaises(ValueError):
            ro.safe_resolve(self.root, "link/secret.txt")
        with self.assertRaises(ValueError):
            ro.list_files(self.root, "link")

    def test_excluded_and_sensitive_paths_are_denied(self):
        self.write(".git/config")
        self.write("terraform.tfstate")
        for bad in (".git", ".git/config", "terraform.tfstate"):
            with self.assertRaises(ValueError, msg=bad):
                ro.safe_resolve(self.root, bad)

    def test_inside_path_is_allowed(self):
        self.write("docs/a.md")
        self.assertEqual(ro.safe_resolve(self.root, "docs/a.md"), (self.root / "docs/a.md").resolve())


class TestListFiles(_Repo):
    def test_omits_secrets_state_vcs_and_venv(self):
        for rel in ("main.tf", "docs/a.md", ".env", ".env.prod", "x.tfstate", "x.tfstate.backup",
                    "prod.tfvars", "k.pem", ".git/HEAD", ".venv/lib/x.py", ".terraform/p.tf",
                    ".claude/settings.local.json"):
            self.write(rel)
        self.write(".env.example")
        self.write("prod.tfvars.example")
        self.assertEqual(ro.list_files(self.root),
                         [".env.example", "docs/a.md", "main.tf", "prod.tfvars.example"])

    def test_symlinks_are_not_listed_or_followed(self):
        self.write("a.txt")
        (self.root / "dirlink").symlink_to(self.outside)
        (self.root / "filelink").symlink_to(self.outside / "secret.txt")
        self.assertEqual(ro.list_files(self.root), ["a.txt"])

    def test_subdir_and_missing_subdir(self):
        self.write("docs/a.md")
        self.write("aws/main.tf")
        self.assertEqual(ro.list_files(self.root, "docs"), ["docs/a.md"])
        with self.assertRaises(FileNotFoundError):
            ro.list_files(self.root, "nope")

    def test_truncation_is_explicit(self):
        for i in range(5):
            self.write(f"f{i}.txt")
        out = ro.list_files(self.root, limit=3)
        self.assertEqual(out[:3], ["f0.txt", "f1.txt", "f2.txt"])
        self.assertIn("truncated: 2 more", out[3])

    def test_is_deterministic(self):
        for rel in ("b/z.txt", "a/y.txt", "c.txt"):
            self.write(rel)
        self.assertEqual(ro.list_files(self.root), ro.list_files(self.root))


class TestReaders(_Repo):
    def test_read_is_capped_and_marked(self):
        self.write("big.txt", "a" * 100)
        out = ro.read_text_capped(self.root, "big.txt", max_bytes=10)
        self.assertTrue(out.startswith("a" * 10))
        self.assertIn("truncated at 10 bytes", out)

    def test_read_denies_outside_and_missing(self):
        with self.assertRaises(ValueError):
            ro.read_text_capped(self.root, "../outside/secret.txt")
        with self.assertRaises(FileNotFoundError):
            ro.read_text_capped(self.root, "missing.txt")

    def test_tagging_policy_collects_checkov_and_yaml_only(self):
        self.write(".checkov.yaml", "framework: [terraform]")
        self.write("custom_checks/finops_tags.yaml", "metadata: tags")
        self.write("custom_checks/dora.py", "SECRET_PY = 1")
        out = ro.tagging_policy(self.root)
        self.assertIn("=== .checkov.yaml ===", out)
        self.assertIn("=== custom_checks/finops_tags.yaml ===", out)
        self.assertNotIn("SECRET_PY", out)

    def test_tagging_policy_empty(self):
        self.assertEqual(ro.tagging_policy(self.root), "No tagging policy files found.")

    def test_ledger_roundtrip_and_missing(self):
        self.assertIn("not found", ro.cost_avoidance_ledger(self.root))
        self.write("docs/cost-avoidance-ledger.json", '{"entries": []}')
        self.write("docs/cost-avoidance-summary.md", "# Summary")
        out = ro.cost_avoidance_ledger(self.root)
        self.assertIn('"entries": []', out)
        self.assertIn("# Summary", out)

    def test_ledger_invalid_json_fails_loudly(self):
        self.write("docs/cost-avoidance-ledger.json", "{not json")
        with self.assertRaises(ValueError):
            ro.cost_avoidance_ledger(self.root)


class TestIsSensitive(unittest.TestCase):
    def test_patterns(self):
        for n in (".env", ".ENV.local", "a.tfstate", "a.tfvars", "a.tfvars.json", "id_rsa", "x.PEM"):
            self.assertTrue(ro.is_sensitive(n), n)
        for n in (".env.example", "a.tfvars.example", "main.tf", "README.md"):
            self.assertFalse(ro.is_sensitive(n), n)


class TestReadOnlyAndIsolation(unittest.TestCase):
    FORBIDDEN_IMPORTS = {"subprocess", "socket", "requests", "urllib", "http", "shutil", "ctypes"}
    FORBIDDEN_ATTRS = {"write_text", "write_bytes", "unlink", "rmdir", "mkdir", "rename", "replace",
                       "touch", "chmod", "environ", "system", "popen", "remove", "removedirs"}

    def _trees(self):
        for name in ("finops_readonly.py", "finops_mcp_server.py"):
            src = (TOOLS / name).read_text(encoding="utf-8")
            yield name, ast.parse(src)

    def test_no_forbidden_imports_or_mutating_calls(self):
        for name, tree in self._trees():
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    mods = {a.name.split(".")[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom):
                    mods = {(node.module or "").split(".")[0]}
                else:
                    mods = set()
                self.assertFalse(mods & self.FORBIDDEN_IMPORTS, f"{name}: {mods}")
                if isinstance(node, ast.Attribute):
                    self.assertNotIn(node.attr, self.FORBIDDEN_ATTRS, f"{name}: .{node.attr}")

    def test_open_is_never_called_for_writing(self):
        for name, tree in self._trees():
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                        and node.func.attr == "open":
                    modes = [a.value for a in node.args if isinstance(a, ast.Constant)]
                    self.assertTrue(all(m == "rb" for m in modes) and modes, f"{name}: open modes {modes}")

    def test_mcp_server_exposes_only_expected_tools(self):
        tree = ast.parse((TOOLS / "finops_mcp_server.py").read_text(encoding="utf-8"))
        tools = sorted(n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                       and any("mcp.tool" in ast.unparse(d) for d in n.decorator_list))
        self.assertEqual(tools, ["get_remediation_plan", "list_repo_files", "read_cost_avoidance_ledger", "read_tagging_policy"])

    def test_ci_and_gates_do_not_reference_the_mcp_server(self):
        # Import/install needles, not the bare "tools/" directory: codeql.yml legitimately lists
        # tools/** as a scan path and dependabot.yml names /tools for pip updates, but neither
        # imports the server module nor installs tools/requirements-mcp.txt.
        needles = ("finops_mcp_server", "finops_readonly", "mcp.server", "requirements-mcp")
        targets = list((REPO_ROOT / ".github").rglob("*.y*ml")) + \
            list((REPO_ROOT / "policies").rglob("*")) + \
            [REPO_ROOT / "examples/azure-multisite-finops/showback_report.py"]
        for path in targets:
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                for n in needles:
                    self.assertNotIn(n, text, f"{path.relative_to(REPO_ROOT)} references {n}")



    def test_remediation_plan_contract_is_read_only_with_hitl_gates(self):
        import json
        import sys
        if str(TOOLS) not in sys.path:
            sys.path.insert(0, str(TOOLS))
        import finops_readonly as ro

        raw = ro.remediation_plan(REPO_ROOT, "OPT-001")
        intent = json.loads(raw)

        self.assertEqual(intent["schema"], "RemediationIntent/v1")
        self.assertIs(intent["read_only"], True)
        self.assertIs(intent["auto_merge"], False)
        self.assertTrue(intent["target_branch"].startswith("fix/finops-"))
        self.assertEqual(len(intent["hitl_gates"]), 2)
        self.assertEqual(
            [g["id"] for g in intent["hitl_gates"]],
            ["approve_plan_before_pr", "human_approve_merge"],
        )


if __name__ == "__main__":
    unittest.main()
