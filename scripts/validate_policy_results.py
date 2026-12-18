#!/usr/bin/env python3
"""Validate OPA policy results against policies/manifest.json and emit PolicyDecision/v1 evidence.

Each policy set is supplied as ``--result <set-id>=<opa eval --format json output>``. The set IDs
that were evaluated are compared with the manifest by *identity*, not by count. Precedence is
strict: ERROR > DENY > WARN > ALLOW. A missing or malformed required set, an unknown set, an
incomplete OPA response (e.g. ``{"allow": false}`` or ``{"warn": []}``) or a contradictory one is
ERROR; ERROR never hides DENY violations, which stay listed in the evidence.

Sets that are not required and have no result are reported ``TEST_ONLY`` (they did not evaluate this
revision) and never count as a pass. Evidence holds IDs, hashes and sanitized violation text only;
raw inputs (e.g. Terraform plans) are hashed, never copied.

Exit codes: 0 ALLOW/WARN, 1 DENY/ERROR, 2 bad CLI usage.
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = ROOT / "policies" / "manifest.json"
SCHEMA = "PolicyDecision/v1"
PRECEDENCE = ("ALLOW", "WARN", "DENY", "ERROR")  # ascending severity
MAX_REASON = 300
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")

_RULE_ID = re.compile(r"\[([A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+)\]")
_RESOURCE = re.compile(r"'([A-Za-z0-9_]+(?:\.[A-Za-z0-9_\-\[\]\"]+)+)'")
_SECRET_KV = re.compile(r"(?i)\b([\w-]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)[\w-]*)\s*[=:]\s*\S+")
_LONG_BLOB = re.compile(r"[A-Za-z0-9+/=_\-]{32,}")


class PolicyValidationError(Exception):
    """Manifest or CLI input is unusable."""


def worst(*statuses):
    return max(statuses, key=PRECEDENCE.index, default="ALLOW")


def sanitize(text):
    """Single-line, length-bounded text with secret-looking values redacted."""
    text = " ".join(str(text).split())
    text = _SECRET_KV.sub(lambda m: f"{m.group(1)}=[REDACTED]", text)
    text = _LONG_BLOB.sub("[REDACTED]", text)
    return text if len(text) <= MAX_REASON else text[: MAX_REASON - 1] + "…"


def sha256_file(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def git_head_sha(root=ROOT):
    """Commit that was actually evaluated (``git rev-parse HEAD``); ``unavailable`` if unknown."""
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True,
                             timeout=30, check=True)
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    sha = out.stdout.strip()
    return sha if _SHA.fullmatch(sha) else "unavailable"


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_manifest(path):
    try:
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PolicyValidationError(f"cannot read manifest {path}: {exc}") from exc
    sets = manifest.get("policy_sets") if isinstance(manifest, dict) else None
    if manifest.get("schema") != "PolicyManifest/v1" or not isinstance(sets, list) or not sets:
        raise PolicyValidationError("manifest must be PolicyManifest/v1 with a non-empty policy_sets list")
    ids = [s.get("id") for s in sets]
    if not all(isinstance(i, str) and i for i in ids) or len(set(ids)) != len(ids):
        raise PolicyValidationError("manifest policy set ids must be unique non-empty strings")
    for s in sets:
        if s.get("contract") not in ("allow_deny_warn", "prefixed_deny_warn") or not isinstance(s.get("required"), bool):
            raise PolicyValidationError(f"manifest set {s['id']}: invalid 'contract' or 'required'")
    return manifest


def _expression_value(raw):
    """Return the evaluated object from ``opa eval --format json`` output (or an unwrapped object)."""
    if not isinstance(raw, dict):
        raise ValueError("OPA result must be a JSON object")
    if "result" in raw:
        try:
            raw = raw["result"][0]["expressions"][0]["value"]
        except (IndexError, KeyError, TypeError) as exc:
            raise ValueError("OPA result has no evaluated expression value (undefined query?)") from exc
    if not isinstance(raw, dict):
        raise ValueError("OPA expression value must be an object")
    return raw


def _string_list(value, key):
    items = value.get(key)
    if not isinstance(items, list) or not all(isinstance(m, str) for m in items):
        raise ValueError(f"required '{key}' is missing or not an array of strings")
    return items


def evaluate_set(spec, raw):
    """Return (status, deny_messages, warn_messages) or raise ValueError for a contract error."""
    value = _expression_value(raw)
    if spec["contract"] == "allow_deny_warn":
        deny, warn = _string_list(value, "deny"), _string_list(value, "warn")
        allow = value.get("allow")
        if "allow" in value and not isinstance(allow, bool):
            raise ValueError("'allow' must be a boolean")
        if deny and allow is True:
            raise ValueError("contradictory: allow=true with deny reasons")
        if not deny and allow is not True:
            raise ValueError("incomplete: no deny reason and allow is not true")
    else:  # prefixed_deny_warn: every deny_*/warn_* rule is its own array
        deny_keys = [k for k in value if k.startswith("deny_")]
        if not deny_keys:
            raise ValueError("incomplete: no deny_* rule results present")
        deny = [m for k in deny_keys for m in _string_list(value, k)]
        warn = [m for k in value if k.startswith("warn_") for m in _string_list(value, k)]
    status = "DENY" if deny else "WARN" if warn else "ALLOW"
    return status, sorted(deny), sorted(warn)


def _violation(set_id, message, status):
    rule = _RULE_ID.search(message)
    resource = _RESOURCE.search(message)
    return {
        "policy_set": set_id,
        "rule_id": rule.group(1) if rule else set_id,
        "severity": "HIGH" if status == "DENY" else "LOW",
        "resource": resource.group(1) if resource else None,
        "reason": sanitize(message),
    }


def build_decision(manifest, results, *, require=(), commit_sha="", base_sha="", workflow_run_id="",
                   opa_version="", input_hashes=None, rule_hashes=None, provenance=None):
    """``results`` maps set id -> parsed OPA JSON, or an ``Exception`` if it could not be loaded.

    ``provenance`` may hold any of PROVENANCE_FIELDS; missing keys are recorded as empty strings.
    """
    prov = provenance or {}
    specs = {s["id"]: s for s in manifest["policy_sets"]}
    required = {i for i, s in specs.items() if s["required"]} | set(require)
    unknown_required = set(require) - set(specs)
    policy_results, violations, errors = {}, [], []

    for set_id in sorted(set(results) - set(specs)):
        policy_results[set_id] = "ERROR"
        errors.append(f"{set_id}: evaluated set is not in the manifest")
    for set_id in specs:
        if set_id not in results:
            policy_results[set_id] = "ERROR" if set_id in required else "TEST_ONLY"
            if set_id in required:
                errors.append(f"{set_id}: required policy set was not evaluated")
            continue
        raw = results[set_id]
        if isinstance(raw, Exception):
            policy_results[set_id] = "ERROR"
            errors.append(f"{set_id}: {sanitize(raw)}")
            continue
        try:
            status, deny, warn = evaluate_set(specs[set_id], raw)
        except ValueError as exc:
            policy_results[set_id] = "ERROR"
            errors.append(f"{set_id}: {sanitize(exc)}")
            continue
        policy_results[set_id] = status
        violations += [_violation(set_id, m, "DENY") for m in deny]
        violations += [_violation(set_id, m, "WARN") for m in warn]
    for set_id in sorted(unknown_required):
        errors.append(f"{set_id}: --require names a set that is not in the manifest")

    expected_ids = sorted(required & set(specs))
    evaluated_ids = sorted(i for i in expected_ids if i in results and not isinstance(results[i], Exception))
    skipped_ids = sorted(i for i in specs if i not in results and i not in required)
    missing_ids = sorted(i for i in expected_ids if i not in results)
    verdict = worst(*(s for s in policy_results.values() if s in PRECEDENCE), "ERROR" if errors else "ALLOW")
    return {
        "schema": SCHEMA,
        "commit_sha": commit_sha,
        "head_sha": str(prov.get("head_sha") or commit_sha),
        "base_sha": base_sha,
        "evaluated_sha": str(prov.get("evaluated_sha") or "unavailable"),
        "repository": str(prov.get("repository") or ""),
        "pr_number": str(prov.get("pr_number") or ""),
        "workflow_run_id": workflow_run_id,
        "run_attempt": str(prov.get("run_attempt") or ""),
        "evaluated_at_utc": str(prov.get("evaluated_at_utc") or ""),
        "evaluation_complete": not errors and not missing_ids,
        "policies_expected": len(expected_ids),
        "policies_evaluated": len(evaluated_ids),
        "policies_skipped": len(skipped_ids) + len(missing_ids),
        "policy_ids_expected": expected_ids,
        "policy_ids_evaluated": evaluated_ids,
        "policy_ids_skipped": sorted(skipped_ids + missing_ids),
        "policy_results": dict(sorted(policy_results.items())),
        "verdict": verdict,
        "violations": violations,
        "errors": errors,
        "opa_version": opa_version,
        "input_sha256": dict(sorted((input_hashes or {}).items())),
        "rules_sha256": dict(sorted((rule_hashes or {}).items())),
    }


def render_markdown(decision):
    lines = [f"## FinOps Policy Decision: {decision['verdict']}", "",
             f"Policy sets evaluated: {decision['policies_evaluated']}/{decision['policies_expected']} required"
             f" ({'complete' if decision['evaluation_complete'] else 'INCOMPLETE'})", "",
             "| Policy set | Result |", "| :--- | :--- |"]
    lines += [f"| `{k}` | {v} |" for k, v in decision["policy_results"].items()]
    for title, items in (("Errors", [(None, e) for e in decision["errors"]]),
                         ("Violations", [(v, f"[{v['severity']}] `{v['rule_id']}` {v['reason']}")
                                         for v in decision["violations"]])):
        if items:
            lines += ["", f"### {title}", ""] + [f"- {text}" for _, text in items]
    if "TEST_ONLY" in decision["policy_results"].values():
        lines += ["", "_TEST_ONLY sets were not evaluated against this revision (no trusted input)._"]
    return "\n".join(lines) + "\n"


def _load_results(pairs):
    results = {}
    for pair in pairs:
        set_id, sep, path = pair.partition("=")
        if not sep or not set_id or not path:
            raise PolicyValidationError(f"--result must be <set-id>=<path>, got {pair!r}")
        if set_id in results:
            raise PolicyValidationError(f"duplicate --result for {set_id}")
        try:
            results[set_id] = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            results[set_id] = ValueError(f"result file unreadable or not JSON ({type(exc).__name__})")
    return results


def build_parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    p.add_argument("--result", action="append", default=[], metavar="ID=PATH", help="opa eval JSON for a policy set")
    p.add_argument("--input", action="append", default=[], metavar="ID=PATH", help="input file to hash (never copied)")
    p.add_argument("--require", action="append", default=[], metavar="ID", help="treat this set as required")
    p.add_argument("--commit-sha", default="")
    p.add_argument("--head-sha", default="", help="PR head commit (github.event.pull_request.head.sha)")
    p.add_argument("--base-sha", default="")
    p.add_argument("--repository", default="", help="owner/name of the repository under test")
    p.add_argument("--pr-number", default="")
    p.add_argument("--workflow-run-id", default="")
    p.add_argument("--run-attempt", default="")
    p.add_argument("--opa-version", default="")
    p.add_argument("--output-json", type=Path, required=True)
    p.add_argument("--output-md", type=Path)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        results = _load_results(args.result)
        inputs = {}
        for pair in args.input:
            set_id, _, path = pair.partition("=")
            inputs[set_id] = sha256_file(path) or "unavailable"
    except PolicyValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    base = args.manifest.resolve().parent.parent
    rule_hashes = {rel: sha256_file(base / rel) or "unavailable"
                   for s in manifest["policy_sets"] for rel in s.get("rego", [])}
    rule_hashes["policies/manifest.json"] = sha256_file(args.manifest) or "unavailable"
    provenance = {"repository": args.repository, "pr_number": args.pr_number, "head_sha": args.head_sha,
                  "evaluated_sha": git_head_sha(), "run_attempt": args.run_attempt,
                  "evaluated_at_utc": utc_now()}
    decision = build_decision(manifest, results, require=args.require, commit_sha=args.commit_sha,
                              base_sha=args.base_sha, workflow_run_id=args.workflow_run_id,
                              opa_version=args.opa_version, input_hashes=inputs, rule_hashes=rule_hashes,
                              provenance=provenance)
    args.output_json.write_text(json.dumps(decision, indent=2) + "\n", encoding="utf-8")
    markdown = render_markdown(decision)
    if args.output_md:
        args.output_md.write_text(markdown, encoding="utf-8")
    print(markdown)
    return 0 if decision["verdict"] in ("ALLOW", "WARN") else 1


if __name__ == "__main__":
    sys.exit(main())
