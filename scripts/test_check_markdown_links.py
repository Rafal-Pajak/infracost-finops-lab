"""Unit tests for the offline Markdown link checker (stdlib only)."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

import check_markdown_links as links


class SlugifyTests(unittest.TestCase):
    def test_lowercases_and_hyphenates(self):
        self.assertEqual(links.slugify("Running Test Suites Locally"), "running-test-suites-locally")

    def test_drops_punctuation_but_keeps_hyphens(self):
        self.assertEqual(links.slugify("2. Local Environment Setup"), "2-local-environment-setup")
        self.assertEqual(links.slugify("How to Test / Trigger"), "how-to-test--trigger")

    def test_strips_backticks_and_parentheses(self):
        self.assertEqual(links.slugify("Read-Only MCP Server (VS Code, optional)"),
                         "read-only-mcp-server-vs-code-optional")


class CheckFileTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_valid_relative_file_and_anchor(self):
        self.write("target.md", "# Title\n\n## Section One\n")
        source = self.write("source.md", "[ok](target.md#section-one)\n")
        self.assertEqual(links.check_file(source, self.root), [])

    def test_missing_file_is_reported(self):
        source = self.write("source.md", "[gone](nope.md)\n")
        problems = links.check_file(source, self.root)
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0][2], "missing file")

    def test_missing_anchor_is_reported(self):
        self.write("target.md", "# Title\n")
        source = self.write("source.md", "[bad](target.md#absent)\n")
        problems = links.check_file(source, self.root)
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0][2], "missing anchor")

    def test_external_and_mailto_links_are_ignored(self):
        source = self.write(
            "source.md",
            "[a](https://example.com/x) [b](http://example.com) [c](mailto:x@example.com)\n",
        )
        self.assertEqual(links.check_file(source, self.root), [])

    def test_parent_directory_links_resolve(self):
        self.write("docs/target.md", "# Deep\n")
        source = self.write("docs/sub/source.md", "[up](../target.md#deep)\n")
        self.assertEqual(links.check_file(source, self.root), [])


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_iter_skips_virtualenvs(self):
        (self.root / "README.md").write_text("# A\n", encoding="utf-8")
        venv = self.root / ".venv" / "lib"
        venv.mkdir(parents=True)
        (venv / "ignored.md").write_text("# B\n", encoding="utf-8")
        found = [p.name for p in links.iter_markdown_files(self.root)]
        self.assertEqual(found, ["README.md"])

    def test_check_repository_aggregates_problems(self):
        (self.root / "a.md").write_text("[x](missing.md)\n", encoding="utf-8")
        (self.root / "b.md").write_text("[y](also-missing.md)\n", encoding="utf-8")
        self.assertEqual(len(links.check_repository(self.root)), 2)

    def test_main_returns_zero_for_clean_tree(self):
        (self.root / "a.md").write_text("# A\n\n[b](b.md)\n", encoding="utf-8")
        (self.root / "b.md").write_text("# B\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(links.main([str(self.root)]), 0)

    def test_main_returns_one_for_broken_tree(self):
        (self.root / "a.md").write_text("[b](b.md)\n", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(links.main([str(self.root)]), 1)


if __name__ == "__main__":
    unittest.main()
