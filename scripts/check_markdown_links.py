#!/usr/bin/env python3
"""Check relative links and heading anchors in repository Markdown files (stdlib only).

External URLs are not fetched: the check is offline and deterministic so it can run in
pre-commit and in CI without network access or rate limits.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__"}
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
HEADING_RE = re.compile(r"^#{1,6}\s+(.*)$", re.MULTILINE)


def slugify(heading):
    """Approximate GitHub's heading anchor: lowercase, drop punctuation, spaces to hyphens."""
    slug = heading.strip().lower()
    slug = re.sub(r"[^\w\s-]", "", slug)
    return slug.replace(" ", "-")


def iter_markdown_files(root=ROOT):
    """Yield every tracked Markdown file, skipping virtualenvs and VCS metadata."""
    for path in sorted(Path(root).rglob("*.md")):
        if SKIP_DIRS & set(path.parts):
            continue
        yield path


def heading_slugs(path):
    """Return the set of anchor slugs a Markdown file defines."""
    return {slugify(h) for h in HEADING_RE.findall(Path(path).read_text(encoding="utf-8"))}


def check_file(path, root=ROOT):
    """Return a list of ``(source, target, reason)`` problems found in one Markdown file."""
    path = Path(path)
    problems = []
    for match in LINK_RE.finditer(path.read_text(encoding="utf-8")):
        target = match.group(1).strip()
        if target.startswith(("http://", "https://", "mailto:", "#!")):
            continue
        location, _, anchor = target.partition("#")
        destination = path if not location else (path.parent / location).resolve()
        if not destination.exists():
            problems.append((path, target, "missing file"))
            continue
        if anchor and destination.suffix == ".md" and anchor.lower() not in heading_slugs(destination):
            problems.append((path, target, "missing anchor"))
    return problems


def check_repository(root=ROOT):
    """Return every problem across the repository, sorted for stable output."""
    problems = []
    for path in iter_markdown_files(root):
        problems.extend(check_file(path, root))
    return problems


def main(argv=None):
    root = Path(argv[0]).resolve() if argv else ROOT
    problems = check_repository(root)
    for path, target, reason in problems:
        try:
            shown = path.relative_to(root)
        except ValueError:
            shown = path
        print(f"{shown}: {target} ({reason})", file=sys.stderr)
    checked = len(list(iter_markdown_files(root)))
    if problems:
        print(f"error: {len(problems)} broken link(s) across {checked} Markdown file(s)", file=sys.stderr)
        return 1
    print(f"Markdown links OK ({checked} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
