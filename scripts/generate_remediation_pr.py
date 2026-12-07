#!/usr/bin/env python3
"""Generate a deterministic Terraform remediation for an Opportunity Register entry.

Pull Request-as-a-Service: reads `docs/opportunity-register.md`, finds an automatable
opportunity and produces the minimal `.tf` change. A human still reviews and merges the PR.
Standard library only; no LLM and no network access.

Supported remediation: VM rightsizing. An opportunity description containing
"from `<old_size>` to `<new_size>`" and the word "Rightsize" rewrites the `size` attribute of
matching `azurerm_linux_virtual_machine` / `azurerm_windows_virtual_machine` resources.
Other opportunities (commitments, lifecycle policies, ...) are reported as not automatable.

Safety guarantees:
  * Only `size = "<old_size>"` lines inside VM resource blocks are rewritten.
  * Tags (`tags`, `local.common_tags` with Environment / Owner / CostCenter) and every other
    attribute, including DORA/NIS2 controls such as `purge_protection_enabled` and
    `allow_extension_operations`, are verified byte-identical outside the `size` lines. The
    script refuses to write if that check fails.
  * Idempotent: once applied, re-running finds nothing to change and exits 0.

Usage:
    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --dry-run
    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --apply
    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --output-patch fix.patch

Exit codes: 0 success (including "nothing to change"), 1 not automatable or unsafe, 2 bad input.
"""
import argparse
import difflib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTER = ROOT / "docs" / "opportunity-register.md"
DEFAULT_TF_DIR = ROOT / "azure"

VM_RESOURCE_TYPES = ("azurerm_linux_virtual_machine", "azurerm_windows_virtual_machine")
MANDATORY_TAG_KEYS = ("Environment", "Owner", "CostCenter")

_ROW_ID = re.compile(r"^\*{0,2}(OPT-\d+)\*{0,2}$")
_RESIZE = re.compile(r"from\s+`([^`]+)`\s+to\s+`([^`]+)`", re.IGNORECASE)
_SIZE_LINE = re.compile(r'^(\s*size\s*=\s*)"([^"]*)"(\s*(?:#.*)?)$')
_RESOURCE_START = re.compile(r'^\s*resource\s+"([^"]+)"\s+"([^"]+)"\s*\{')


class RemediationError(Exception):
    """Raised when a remediation cannot be generated safely."""


@dataclass(frozen=True)
class Opportunity:
    id: str
    scope: str
    description: str
    monthly_savings: str
    status: str


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def parse_register(text):
    """Return a list of Opportunity from the register's markdown table rows."""
    found = []
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = _cells(line)
        if len(cells) < 8 or not _ROW_ID.match(cells[0]):
            continue
        found.append(
            Opportunity(
                id=_ROW_ID.match(cells[0]).group(1),
                scope=cells[1].replace("`", ""),
                description=cells[2],
                monthly_savings=cells[3].replace("`", ""),
                status=cells[7].replace("*", ""),
            )
        )
    return found


def find_opportunity(opportunities, opportunity_id):
    for opp in opportunities:
        if opp.id.upper() == opportunity_id.upper():
            return opp
    known = ", ".join(o.id for o in opportunities) or "none"
    raise RemediationError(f"Opportunity {opportunity_id} not found in register (known: {known})")


def extract_resize(opp):
    """Return (old_size, new_size) for an automatable rightsizing opportunity."""
    if "rightsize" not in opp.description.lower():
        raise RemediationError(f"{opp.id} is not automatable: no deterministic rightsizing rule")
    match = _RESIZE.search(opp.description)
    if not match:
        raise RemediationError(f"{opp.id} is not automatable: no 'from `X` to `Y`' sizes found")
    old, new = match.group(1), match.group(2)
    if old == new:
        raise RemediationError(f"{opp.id}: old and new size are identical ({old})")
    return old, new


def rewrite_vm_size(text, old_size, new_size):
    """Return (new_text, changed_line_count). Only VM resource `size` lines are touched."""
    out = []
    changed = 0
    in_vm = False
    depth = 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        eol = line[len(body):]
        if not in_vm:
            start = _RESOURCE_START.match(body)
            if start and start.group(1) in VM_RESOURCE_TYPES:
                in_vm = True
                depth = 0
        if in_vm:
            # Only attributes at the resource's top level (depth 1), not nested blocks.
            if depth == 1:
                m = _SIZE_LINE.match(body)
                if m and m.group(2) == old_size:
                    body = f'{m.group(1)}"{new_size}"{m.group(3)}'
                    changed += 1
            code = body.split("#", 1)[0]
            depth += code.count("{") - code.count("}")
            if depth <= 0:
                in_vm = False
        out.append(body + eol)
    return "".join(out), changed


def _strip_size_lines(text):
    return [ln for ln in text.splitlines() if not _SIZE_LINE.match(ln)]


def assert_governance_preserved(old_text, new_text):
    """Fail unless the only differences are `size` lines and tags/compliance lines are intact."""
    if _strip_size_lines(old_text) != _strip_size_lines(new_text):
        raise RemediationError("Unsafe change: lines other than `size` would be modified")
    for key in MANDATORY_TAG_KEYS:
        pattern = re.compile(rf"^\s*{key}\s*=", re.MULTILINE)
        if len(pattern.findall(old_text)) != len(pattern.findall(new_text)):
            raise RemediationError(f"Unsafe change: mandatory tag {key} would be altered")
    if old_text.count("tags") != new_text.count("tags"):
        raise RemediationError("Unsafe change: tag references would be altered")


def plan_changes(tf_dir, old_size, new_size):
    """Return {path: (old_text, new_text)} for every .tf file that needs changing."""
    changes = {}
    for path in sorted(Path(tf_dir).glob("*.tf")):
        old_text = path.read_text(encoding="utf-8")
        new_text, count = rewrite_vm_size(old_text, old_size, new_size)
        if count:
            assert_governance_preserved(old_text, new_text)
            changes[path] = (old_text, new_text)
    return changes


def unified_diff(changes, base):
    chunks = []
    for path, (old, new) in changes.items():
        try:
            rel = path.relative_to(base).as_posix()
        except ValueError:
            rel = path.as_posix()
        chunks.extend(
            difflib.unified_diff(
                old.splitlines(keepends=True),
                new.splitlines(keepends=True),
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
            )
        )
    return "".join(chunks)


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--opportunity-id", required=True, help="Register ID, e.g. OPT-001")
    p.add_argument("--register", type=Path, default=DEFAULT_REGISTER)
    p.add_argument("--tf-dir", type=Path, default=DEFAULT_TF_DIR, help="Directory of .tf files to remediate")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Print the unified diff, write nothing (default)")
    mode.add_argument("--apply", action="store_true", help="Write the change to the .tf files")
    p.add_argument("--output-patch", type=Path, help="Also write the unified diff to this file")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if not args.register.is_file():
            raise FileNotFoundError(f"Register not found: {args.register}")
        if not args.tf_dir.is_dir():
            raise FileNotFoundError(f"Terraform directory not found: {args.tf_dir}")
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        opp = find_opportunity(parse_register(args.register.read_text(encoding="utf-8")), args.opportunity_id)
        old_size, new_size = extract_resize(opp)
        changes = plan_changes(args.tf_dir, old_size, new_size)
    except RemediationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"{opp.id} ({opp.scope}): rightsize {old_size} -> {new_size}, est. {opp.monthly_savings}/mo")
    if not changes:
        print("Nothing to change: no VM uses the old size (already remediated).")
        if args.output_patch:
            args.output_patch.write_text("", encoding="utf-8")
        return 0

    diff = unified_diff(changes, args.tf_dir)
    if args.output_patch:
        args.output_patch.write_text(diff, encoding="utf-8")
    if args.apply:
        for path, (_, new_text) in changes.items():
            path.write_text(new_text, encoding="utf-8")
        print(f"Applied to {len(changes)} file(s). Tags and compliance attributes unchanged.")
    else:
        print("Dry run (no files written). Proposed diff:\n")
        print(diff)
    return 0


if __name__ == "__main__":
    sys.exit(main())
