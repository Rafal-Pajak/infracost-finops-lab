#!/usr/bin/env python3
"""Run all Python unit test suites across examples and scripts (stdlib only)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DIRS = (
    ROOT / "finops_core",
    ROOT / "examples" / "azure-multisite-finops",
    ROOT / "examples" / "ai-k8s-unit-economics",
    ROOT / "scripts",
)


def main(argv=None):
    verbosity = 2 if (argv and "-v" in argv) else 1
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for test_dir in TEST_DIRS:
        discovered = loader.discover(start_dir=str(test_dir), pattern="test_*.py")
        suite.addTests(discovered)
    runner = unittest.TextTestRunner(verbosity=verbosity)
    result = runner.run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
