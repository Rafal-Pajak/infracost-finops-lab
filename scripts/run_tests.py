#!/usr/bin/env python3
"""Run all Python unit test suites across examples and scripts (stdlib only).

Each directory is discovered in isolation: it is its own ``top_level_dir``, ``sys.path`` is
restored afterwards, and top-level helper modules it imported are dropped from ``sys.modules`` so
same-named modules in different directories cannot shadow each other. Duplicate ``test_*.py``
basenames across directories are rejected up front.
"""
import os
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_DIRS = (
    ROOT / "finops_core",
    ROOT / "examples" / "azure-multisite-finops",
    ROOT / "examples" / "ai-k8s-unit-economics",
    ROOT / "examples" / "ai-budget-simulation",
    ROOT / "examples" / "estimated-vs-actual",
    ROOT / "scripts",
)
PATTERN = "test_*.py"


def find_duplicate_test_modules(test_dirs=TEST_DIRS, pattern=PATTERN):
    """Return {module_name: [paths]} for test module basenames that occur in more than one place."""
    seen = {}
    for test_dir in test_dirs:
        for path in sorted(Path(test_dir).glob(pattern)):
            seen.setdefault(path.stem, []).append(path)
    return {name: paths for name, paths in seen.items() if len(paths) > 1}


def _is_inside(path, directory):
    try:
        Path(path).resolve().relative_to(directory.resolve())
    except (ValueError, OSError):
        return False
    return True


def discover_isolated(test_dir, loader=None, pattern=PATTERN):
    """Discover tests in one directory without leaking sys.path / sys.modules state."""
    loader = loader or unittest.TestLoader()
    saved_path = list(sys.path)
    sys.path.insert(0, str(test_dir))
    try:
        return loader.discover(start_dir=str(test_dir), pattern=pattern, top_level_dir=str(test_dir))
    finally:
        sys.path[:] = saved_path
        for name, module in list(sys.modules.items()):
            origin = getattr(module, "__file__", None)
            if "." in name or hasattr(module, "__path__") or not origin:
                continue
            if _is_inside(origin, test_dir):
                del sys.modules[name]


def ensure_checkov_on_path(env=None, executable=None):
    """Expose the interpreter's own ``checkov`` when the venv bin directory is not on PATH.

    Returns the directory that was prepended, or ``None`` when nothing changed.
    """
    env = os.environ if env is None else env
    if shutil.which("checkov", path=env.get("PATH", "")):
        return None
    candidate = Path(sys.executable if executable is None else executable).parent
    if not (candidate / "checkov").exists():
        return None
    env["PATH"] = os.pathsep.join(p for p in (str(candidate), env.get("PATH", "")) if p)
    return candidate


def main(argv=None):
    verbosity = 2 if (argv and "-v" in argv) else 1

    added = ensure_checkov_on_path()
    if added is not None:
        print(f"note: checkov not on PATH; prepended {added}", file=sys.stderr)

    duplicates = find_duplicate_test_modules()
    if duplicates:
        for name, paths in sorted(duplicates.items()):
            print(f"error: duplicate test module '{name}': {', '.join(str(p) for p in paths)}", file=sys.stderr)
        return 1

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    per_dir = []
    for test_dir in TEST_DIRS:
        discovered = discover_isolated(test_dir, loader)
        per_dir.append((test_dir, discovered.countTestCases()))
        suite.addTests(discovered)

    empty = [d for d, n in per_dir if n == 0]
    for test_dir in empty:
        print(f"error: no tests discovered in {test_dir.relative_to(ROOT)}", file=sys.stderr)

    result = unittest.TextTestRunner(verbosity=verbosity).run(suite)

    print("\nTest discovery summary:")
    for test_dir, count in per_dir:
        print(f"  {str(test_dir.relative_to(ROOT)):<45} {count:>4} tests")
    print(
        f"  {'TOTAL discovered':<45} {sum(n for _, n in per_dir):>4}  |  run={result.testsRun} "
        f"failures={len(result.failures)} errors={len(result.errors)} skipped={len(result.skipped)}"
    )
    require_checkov = os.environ.get("REQUIRE_CHECKOV", "").strip().lower() in {"1", "true", "yes"}
    if require_checkov and result.skipped:
        print(
            f"error: REQUIRE_CHECKOV=1 set, but {len(result.skipped)} test(s) were skipped",
            file=sys.stderr,
        )
        return 1
    return 0 if result.wasSuccessful() and not empty else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
