"""Guards the shared VS Code MCP config: local stdio, no secrets, only the read-only server."""

import json
import re
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG = REPO_ROOT / ".vscode" / "mcp.json"


class TestVscodeMcpConfig(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads(CONFIG.read_text(encoding="utf-8"))

    def test_only_the_readonly_server_is_declared(self):
        self.assertEqual(list(self.cfg), ["servers"])
        self.assertEqual(list(self.cfg["servers"]), ["infracost-finops-readonly"])

    def test_server_is_local_stdio_with_workspace_relative_paths(self):
        s = self.cfg["servers"]["infracost-finops-readonly"]
        self.assertEqual(s["type"], "stdio")
        self.assertTrue(s["command"].startswith("${workspaceFolder}/"))
        self.assertEqual(s["args"], ["${workspaceFolder}/tools/finops_mcp_server.py"])
        self.assertTrue((REPO_ROOT / "tools" / "finops_mcp_server.py").is_file())
        self.assertEqual(set(s), {"type", "command", "args"})  # no env, url, headers, inputs

    def test_no_secret_like_content(self):
        text = CONFIG.read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(?i)api[_-]?key|token|secret|password|https?://", text))

    def test_gitignore_tracks_only_mcp_json(self):
        gi = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".vscode/*", gi)
        self.assertIn("!.vscode/mcp.json", gi)
        self.assertNotIn(".vscode/", gi)

    def test_git_ignore_behaviour(self):
        def ignored(p):
            r = subprocess.run(["git", "check-ignore", "-q", p], cwd=REPO_ROOT)
            if r.returncode not in (0, 1):
                self.skipTest("not a git work tree")
            return r.returncode == 0
        self.assertFalse(ignored(".vscode/mcp.json"))
        self.assertTrue(ignored(".vscode/settings.json"))


if __name__ == "__main__":
    unittest.main()
