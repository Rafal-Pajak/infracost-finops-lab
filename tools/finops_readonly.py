"""Pure, stdlib-only read-only helpers for the local FinOps MCP server.

No network, no subprocess, no writes. Kept separate from the MCP transport so it can be
unit-tested in CI without the third-party ``mcp`` package.
"""

from __future__ import annotations

import fnmatch
import json
import os
from pathlib import Path

SKIP_DIRS = frozenset({
    ".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".terraform", "node_modules",
})
# Never listed, never read. Matched case-insensitively on the file name.
SENSITIVE_PATTERNS = (
    ".env", ".env.*", "*.tfstate", "*.tfstate.*", "*.tfvars", "*.tfvars.json",
    "*.tfplan", "*.tfplan.*", "tfplan", "tfplan.json", "*.pem", "*.key", "*.p12", "*.pfx",
    "id_rsa*", "id_ed25519*", ".terraformrc", "terraform.rc", "credentials*",
    "settings.local.json", "crash.log", "crash.*.log",
)
SENSITIVE_ALLOW = (".env.example", "*.tfvars.example")
MAX_LIST_FILES = 200
MAX_READ_BYTES = 256 * 1024


def is_sensitive(name: str) -> bool:
    low = name.lower()
    if any(fnmatch.fnmatch(low, p) for p in SENSITIVE_ALLOW):
        return False
    return any(fnmatch.fnmatch(low, p) for p in SENSITIVE_PATTERNS)


def safe_resolve(root: Path, relative_path: str) -> Path:
    """Resolve a path (symlinks followed) and require that it stays inside ``root``."""
    root = root.resolve()
    candidate = (root / relative_path).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError(f"Access denied outside repository root: {relative_path!r}")
    rel_parts = candidate.relative_to(root).parts
    if any(p in SKIP_DIRS for p in rel_parts):
        raise ValueError(f"Access denied to excluded directory: {relative_path!r}")
    if any(is_sensitive(p) for p in rel_parts):
        raise ValueError(f"Access denied to sensitive path: {relative_path!r}")
    return candidate


def list_files(root: Path, subdir: str = "", limit: int = MAX_LIST_FILES) -> list[str]:
    """Sorted repo-relative file names; symlinks, excluded dirs and sensitive files omitted."""
    root = root.resolve()
    base = safe_resolve(root, subdir) if subdir else root
    if not base.is_dir():
        raise FileNotFoundError(f"Directory not found: {subdir!r}")

    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in SKIP_DIRS and not (Path(dirpath) / d).is_symlink()
        )
        for fname in sorted(filenames):
            full = Path(dirpath) / fname
            if full.is_symlink() or is_sensitive(fname):
                continue
            found.append(full.relative_to(root).as_posix())
    found.sort()
    if len(found) > limit:
        omitted = len(found) - limit
        return found[:limit] + [f"... truncated: {omitted} more file(s) not shown (limit {limit})"]
    return found


def read_text_capped(root: Path, relative_path: str, max_bytes: int = MAX_READ_BYTES) -> str:
    path = safe_resolve(root, relative_path)
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {relative_path!r}")
    with path.open("rb") as fh:
        data = fh.read(max_bytes + 1)
    text = data[:max_bytes].decode("utf-8", errors="replace")
    if len(data) > max_bytes:
        text += f"\n... truncated at {max_bytes} bytes"
    return text


def tagging_policy(root: Path) -> str:
    """Checkov config plus YAML custom checks (the FinOps tag / label rules)."""
    root = root.resolve()
    sections: list[str] = []
    if (root / ".checkov.yaml").is_file():
        sections.append(f"=== .checkov.yaml ===\n{read_text_capped(root, '.checkov.yaml')}")
    custom = root / "custom_checks"
    if custom.is_dir():
        for rule in sorted(custom.glob("*.y*ml")):
            rel = rule.relative_to(root).as_posix()
            sections.append(f"=== {rel} ===\n{read_text_capped(root, rel)}")
    return "\n\n".join(sections) if sections else "No tagging policy files found."


def cost_avoidance_ledger(root: Path) -> str:
    """Ledger JSON (re-serialised, so invalid JSON fails loudly) plus the generated summary."""
    root = root.resolve()
    out: list[str] = []
    ledger = root / "docs" / "cost-avoidance-ledger.json"
    if ledger.is_file():
        parsed = json.loads(read_text_capped(root, "docs/cost-avoidance-ledger.json"))
        out.append("=== docs/cost-avoidance-ledger.json ===\n"
                   + json.dumps(parsed, indent=2, ensure_ascii=False))
    else:
        out.append("docs/cost-avoidance-ledger.json not found.")
    if (root / "docs" / "cost-avoidance-summary.md").is_file():
        out.append("=== docs/cost-avoidance-summary.md ===\n"
                   + read_text_capped(root, "docs/cost-avoidance-summary.md"))
    return "\n\n".join(out)
