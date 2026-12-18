#!/usr/bin/env python3
"""Generate a deterministic Terraform remediation for an Opportunity Register entry.

Pull Request-as-a-Service: reads `docs/opportunity-register.md`, finds an automatable
opportunity and produces the minimal `.tf` change. A human still reviews and merges the PR.
Standard library only; no LLM and no network access.

Supported remediations:
  1. VM rightsizing: description containing "Rightsize" and "from `<old_size>` to `<new_size>`"
     rewrites top-level `size` inside `azurerm_linux_virtual_machine` / `azurerm_windows_virtual_machine`.
  2. Managed disk SKU rightsizing: description containing "Rightsize", "managed disk" (or "disk sku"),
     and "from `<old_sku>` to `<new_sku>`" rewrites top-level `storage_account_type` inside
     `azurerm_managed_disk` (validated against known Azure Managed Disk SKUs).

Other opportunities (commitments, lifecycle policies, ...) are reported as not automatable.

Safety guarantees:
  * Only the target top-level attribute (`size` or `storage_account_type`) inside matching
    resource blocks is rewritten.
  * Tags (`tags`, `local.common_tags` with Environment / Owner / CostCenter) and every other
    attribute, including DORA/NIS2 controls such as `purge_protection_enabled` and
    `allow_extension_operations`, are verified byte-identical outside the target attribute lines.
    The script refuses to write if that check fails.
  * Idempotent: once applied, re-running finds nothing to change and exits 0.

Usage:
    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --dry-run
    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-006 --apply
    python3 scripts/generate_remediation_pr.py --opportunity-id OPT-001 --output-patch fix.patch

Exit codes: 0 success (including "nothing to change"), 1 not automatable or unsafe, 2 bad input.
"""
import argparse
import dataclasses
import difflib
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTER = ROOT / "docs" / "opportunity-register.md"
DEFAULT_TF_DIR = ROOT / "azure"

VM_RESOURCE_TYPES = ("azurerm_linux_virtual_machine", "azurerm_windows_virtual_machine")
DISK_RESOURCE_TYPES = ("azurerm_managed_disk",)
ALLOWED_DISK_SKUS = frozenset({
    "Premium_LRS",
    "Premium_ZRS",
    "StandardSSD_LRS",
    "StandardSSD_ZRS",
    "Standard_LRS",
})
MANDATORY_TAG_KEYS = ("Environment", "Owner", "CostCenter")

_ROW_ID = re.compile(r"^\*{0,2}(OPT-\d+)\*{0,2}$")
_ENV_TAG = re.compile(r'\bEnvironment\s*=\s*"([^"]*)"')
PROD_ENVS = frozenset({"prod", "production", "prd"})
_RESIZE = re.compile(r"from\s+`([^`]+)`\s+to\s+`([^`]+)`", re.IGNORECASE)
_ATTR_PATTERNS = {
    "size": re.compile(r'^(\s*size\s*=\s*)"([^"]*)"(\s*(?:#.*)?)$'),
    "storage_account_type": re.compile(r'^(\s*storage_account_type\s*=\s*)"([^"]*)"(\s*(?:#.*)?)$'),
}
_SIZE_LINE = _ATTR_PATTERNS["size"]
_RESOURCE_START = re.compile(r'^\s*resource\s+"([^"]+)"\s+"([^"]+)"\s*\{')


class RemediationError(Exception):
    """Raised when a remediation cannot be generated safely."""


class AmbiguousTargetError(RemediationError):
    """Several resources match and no explicit Terraform address was given (AMBIGUOUS_TARGET)."""


_COMMON_TAGS = re.compile(r"\bcommon_tags\s*=\s*\{([^{}]*)\}")
_COMMON_TAGS_REF = re.compile(r"\btags\s*=\s*(?:merge\(\s*)?local\.common_tags\b")


def resolve_common_environment(tf_dir):
    """Return the single Environment literal in ``local.common_tags`` or None if unprovable."""
    found = set()
    for path in sorted(Path(tf_dir).glob("*.tf")):
        for body in _COMMON_TAGS.findall(path.read_text(encoding="utf-8")):
            m = _ENV_TAG.search(body)
            found.add(m.group(1).strip().lower() if m else None)
    return found.pop() if len(found) == 1 else None


def _block_environment(block_text, common_env):
    """Literal Environment tag, else local.common_tags' value, else None (cannot be proven)."""
    tag = _ENV_TAG.search(block_text)
    if tag:
        return tag.group(1).strip().lower()
    if _COMMON_TAGS_REF.search(block_text):
        return common_env
    return None


@dataclass(frozen=True)
class Opportunity:
    id: str
    scope: str
    description: str
    monthly_savings: str
    status: str


@dataclass(frozen=True)
class RemediationAction:
    kind: str  # "vm_size" | "disk_sku"
    old_value: str
    new_value: str
    environment: str = field(default=None, compare=False)  # "prod" | "nonprod" | None (unknown => blocked)
    target_address: str = field(default=None, compare=False)  # explicit "<type>.<name>"; None = must be unique

    @property
    def resource_types(self):
        return VM_RESOURCE_TYPES if self.kind == "vm_size" else DISK_RESOURCE_TYPES

    @property
    def attribute_name(self):
        return "size" if self.kind == "vm_size" else "storage_account_type"

    @property
    def label(self):
        return "rightsize" if self.kind == "vm_size" else "rightsize disk SKU"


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
    matches = [o for o in opportunities if o.id.upper() == opportunity_id.upper()]
    if len(matches) > 1:
        raise RemediationError(f"Opportunity {opportunity_id} is defined {len(matches)} times in register")
    if matches:
        return matches[0]
    known = ", ".join(o.id for o in opportunities) or "none"
    raise RemediationError(f"Opportunity {opportunity_id} not found in register (known: {known})")


def infer_environment(opp):
    """Return "prod", "nonprod" or None from the register scope/description wording."""
    tokens = re.split(r"[^a-z0-9]+", f"{opp.scope} {opp.description}".lower())
    nonprod = any(t in ("dev", "test", "staging", "nonprod", "sandbox") for t in tokens) or any(
        a == "non" and b == "prod" for a, b in zip(tokens, tokens[1:])
    )
    prod = any(
        t in PROD_ENVS and not (i > 0 and tokens[i - 1] == "non") for i, t in enumerate(tokens)
    )
    if nonprod and prod:
        raise RemediationError(f"{opp.id} mentions both prod and non-prod: ambiguous target environment")
    return "nonprod" if nonprod else "prod" if prod else None


def extract_remediation(opp):
    """Return RemediationAction for an automatable rightsizing opportunity."""
    desc_lower = opp.description.lower()
    if "rightsize" not in desc_lower:
        raise RemediationError(f"{opp.id} is not automatable: no deterministic rightsizing rule")
    match = _RESIZE.search(opp.description)
    if not match:
        raise RemediationError(f"{opp.id} is not automatable: no 'from `X` to `Y`' values found")
    old, new = match.group(1), match.group(2)
    if old == new:
        raise RemediationError(f"{opp.id}: old and new value are identical ({old})")
    env = infer_environment(opp)
    if "managed disk" in desc_lower or "disk sku" in desc_lower:
        if old not in ALLOWED_DISK_SKUS or new not in ALLOWED_DISK_SKUS:
            raise RemediationError(
                f"{opp.id}: unsupported managed disk SKU transition (`{old}` -> `{new}`)"
            )
        return RemediationAction(kind="disk_sku", old_value=old, new_value=new, environment=env)
    return RemediationAction(kind="vm_size", old_value=old, new_value=new, environment=env)


def extract_resize(opp):
    """Return (old_size, new_size) for an automatable VM rightsizing opportunity."""
    action = extract_remediation(opp)
    if action.kind != "vm_size":
        raise RemediationError(f"{opp.id} is not a VM rightsizing opportunity")
    return action.old_value, action.new_value


def _env_allowed(block_env, environment):
    """True only when the block's resolved Environment proves it matches the opportunity's."""
    if environment is None or block_env is None:
        return False
    is_prod = block_env.lower() in PROD_ENVS
    return is_prod if environment == "prod" else not is_prod


def rewrite_resource_attribute(text, resource_types, attribute_name, old_value, new_value,
                               environment=None, common_env=None, target_address=None, matched=None):
    """Return (new_text, changed_line_count). Only top-level target attribute lines are touched.

    Without ``environment`` no environment check is made (low-level use only; the planner
    always passes one). With ``environment`` ("prod"/"nonprod") a block is rewritten only when
    its Environment (literal tag or ``local.common_tags`` via ``common_env``) agrees. A block
    that would change but whose environment cannot be resolved raises RemediationError; one
    that resolves to the other environment is left untouched. ``target_address`` restricts the
    rewrite to that ``<type>.<name>``. Addresses of rewritten blocks are appended to ``matched``.
    """
    attr_pattern = _ATTR_PATTERNS[attribute_name]
    out = []
    changed = 0
    in_target = False
    depth = 0
    block = []  # (original_line, new_line) pairs for the current target block
    block_changed = 0
    address = None

    def flush():
        nonlocal changed
        block_text = "".join(orig for orig, _ in block)
        eligible = bool(block_changed) and (target_address is None or address == target_address)
        if eligible and environment is not None:
            block_env = _block_environment(block_text, common_env)
            if block_env is None:
                raise RemediationError(
                    f"BLOCKED: cannot prove the environment of {address}; refusing executable patch"
                )
            eligible = _env_allowed(block_env, environment)
        if eligible:
            if matched is not None:
                matched.append(address)
            out.extend(new for _, new in block)
            changed += block_changed
        else:
            out.extend(orig for orig, _ in block)

    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        eol = line[len(body):]
        if not in_target:
            start = _RESOURCE_START.match(body)
            if start and start.group(1) in resource_types:
                in_target = True
                address = f"{start.group(1)}.{start.group(2)}"
                depth = 0
                block = []
                block_changed = 0
        if in_target:
            orig = line
            # Only attributes at the resource's top level (depth 1), not nested blocks.
            if depth == 1:
                m = attr_pattern.match(body)
                if m and m.group(2) == old_value:
                    body = f'{m.group(1)}"{new_value}"{m.group(3)}'
                    block_changed += 1
            code = body.split("#", 1)[0]
            depth += code.count("{") - code.count("}")
            block.append((orig, body + eol))
            if depth <= 0:
                in_target = False
                flush()
        else:
            out.append(line)
    if in_target:  # unterminated block at EOF
        flush()
    return "".join(out), changed


def rewrite_vm_size(text, old_size, new_size):
    """Return (new_text, changed_line_count). Only VM resource `size` lines are touched."""
    return rewrite_resource_attribute(text, VM_RESOURCE_TYPES, "size", old_size, new_size)


def _strip_attr_lines(text, attribute_name="size"):
    pattern = _ATTR_PATTERNS[attribute_name]
    return [ln for ln in text.splitlines() if not pattern.match(ln)]


def _strip_size_lines(text):
    return _strip_attr_lines(text, "size")


def assert_governance_preserved(old_text, new_text, attribute_name="size"):
    """Fail unless only the target attribute changed and tags/compliance lines are intact."""
    if _strip_attr_lines(old_text, attribute_name) != _strip_attr_lines(new_text, attribute_name):
        raise RemediationError(f"Unsafe change: lines other than `{attribute_name}` would be modified")
    for key in MANDATORY_TAG_KEYS:
        pattern = re.compile(rf"^\s*{key}\s*=", re.MULTILINE)
        if len(pattern.findall(old_text)) != len(pattern.findall(new_text)):
            raise RemediationError(f"Unsafe change: mandatory tag {key} would be altered")
    if old_text.count("tags") != new_text.count("tags"):
        raise RemediationError("Unsafe change: tag references would be altered")


def plan_action_changes(tf_dir, action):
    """Return {path: (old_text, new_text)} for every .tf file matching the remediation action."""
    if action.environment is None:
        raise RemediationError(
            "BLOCKED: target environment is missing or unrecognized; refusing executable patch"
        )
    common_env = resolve_common_environment(tf_dir)
    changes = {}
    matched = []
    for path in sorted(Path(tf_dir).glob("*.tf")):
        old_text = path.read_text(encoding="utf-8")
        new_text, count = rewrite_resource_attribute(
            old_text,
            action.resource_types,
            action.attribute_name,
            action.old_value,
            action.new_value,
            action.environment,
            common_env,
            action.target_address,
            matched,
        )
        if count:
            assert_governance_preserved(old_text, new_text, action.attribute_name)
            changes[path] = (old_text, new_text)
    if len(matched) > 1:
        raise AmbiguousTargetError(
            f"AMBIGUOUS_TARGET: {len(matched)} {action.environment} resources use `{action.old_value}` "
            f"({', '.join(sorted(matched))}); pass an explicit --target-address"
        )
    return changes


def plan_changes(tf_dir, old_size, new_size, environment=None, target_address=None):
    """Return {path: (old_text, new_text)} for the VM size change (environment required)."""
    return plan_action_changes(
        tf_dir, RemediationAction("vm_size", old_size, new_size, environment, target_address)
    )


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
    p.add_argument("--target-address", help="Explicit Terraform address <type>.<name>; required if several resources match")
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
        action = extract_remediation(opp)
        if args.target_address:
            action = dataclasses.replace(action, target_address=args.target_address)
        changes = plan_action_changes(args.tf_dir, action)
    except RemediationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"{opp.id} ({opp.scope}): {action.label} {action.old_value} -> {action.new_value}, est. {opp.monthly_savings}/mo")
    if not changes:
        print("Nothing to change: no matching resource uses the old value (already remediated).")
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
