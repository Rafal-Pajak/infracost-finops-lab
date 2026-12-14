"""Unit tests for the unified test runner's checkov PATH fallback (stdlib only)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import run_tests


class EnsureCheckovOnPathTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def make_checkov(self, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        executable = directory / "checkov"
        executable.write_text("#!/bin/sh\n", encoding="utf-8")
        executable.chmod(0o755)
        return executable

    def test_noop_when_checkov_already_on_path(self):
        bin_dir = self.root / "bin"
        self.make_checkov(bin_dir)
        env = {"PATH": str(bin_dir)}
        self.assertIsNone(run_tests.ensure_checkov_on_path(env, executable=self.root / "python"))
        self.assertEqual(env["PATH"], str(bin_dir))

    def test_prepends_interpreter_bin_directory(self):
        bin_dir = self.root / "venv" / "bin"
        self.make_checkov(bin_dir)
        env = {"PATH": "/usr/bin"}
        added = run_tests.ensure_checkov_on_path(env, executable=bin_dir / "python")
        self.assertEqual(added, bin_dir)
        self.assertEqual(env["PATH"], os.pathsep.join([str(bin_dir), "/usr/bin"]))

    def test_noop_when_interpreter_has_no_checkov(self):
        bin_dir = self.root / "venv" / "bin"
        bin_dir.mkdir(parents=True)
        env = {"PATH": "/usr/bin"}
        self.assertIsNone(run_tests.ensure_checkov_on_path(env, executable=bin_dir / "python"))
        self.assertEqual(env["PATH"], "/usr/bin")

    def test_handles_empty_path(self):
        bin_dir = self.root / "venv" / "bin"
        self.make_checkov(bin_dir)
        env = {"PATH": ""}
        self.assertEqual(run_tests.ensure_checkov_on_path(env, executable=bin_dir / "python"), bin_dir)
        self.assertEqual(env["PATH"], str(bin_dir))

    def test_uses_process_environment_by_default(self):
        bin_dir = self.root / "venv" / "bin"
        self.make_checkov(bin_dir)
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin"}, clear=True):
            added = run_tests.ensure_checkov_on_path(executable=bin_dir / "python")
            self.assertEqual(added, bin_dir)
            self.assertTrue(os.environ["PATH"].startswith(str(bin_dir)))

    def test_symlinked_interpreter_keeps_its_own_bin_directory(self):
        bin_dir = self.root / "venv" / "bin"
        self.make_checkov(bin_dir)
        real_python = self.root / "usr" / "bin" / "python3"
        real_python.parent.mkdir(parents=True)
        real_python.write_text("", encoding="utf-8")
        link = bin_dir / "python"
        link.symlink_to(real_python)
        env = {"PATH": "/usr/bin"}
        self.assertEqual(run_tests.ensure_checkov_on_path(env, executable=link), bin_dir)


class DuplicateDetectionTests(unittest.TestCase):
    def test_flags_same_basename_in_two_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a", "b"):
                (root / name).mkdir()
                (root / name / "test_dup.py").write_text("", encoding="utf-8")
            duplicates = run_tests.find_duplicate_test_modules([root / "a", root / "b"])
            self.assertEqual(list(duplicates), ["test_dup"])

    def test_accepts_unique_basenames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a", "b"):
                (root / name).mkdir()
                (root / name / f"test_{name}.py").write_text("", encoding="utf-8")
            self.assertEqual(run_tests.find_duplicate_test_modules([root / "a", root / "b"]), {})


if __name__ == "__main__":
    unittest.main()
