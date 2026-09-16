#!/usr/bin/env python3
"""Is this diff actually a release cut? Content, not just file names.

Why this exists
---------------
`release-cut-approve.yml` approves the daily cut automatically. The first
version of that gate checked only which PATHS the diff touched — and a path
allowlist is not a content check. `pyproject.toml` and `uv.lock` are both on
that list because a cut legitimately bumps the version in them, so a writer
who force-pushed the open `release-cut/vX.Y.Z` branch could keep the PR
bot-authored, keep every path inside the allowlist, and still add a dependency
or repoint a locked package. Auto-merge would then land it. (Devin finding,
CWE-863: "Branch replacement bypasses release approval".)

So this module asserts what a cut may actually DO to each file:

    pyproject.toml   only `[project] version` moves, and strictly upward.
                     `[tool.agnes] released_changelog_sha256` may move too —
                     the cut re-stamps it. Nothing else may differ, so a new
                     dependency is caught.
    server.json      only `version`, and it must equal pyproject's new one.
    uv.lock          only the project's OWN version entry. Any other line —
                     a package, a hash, a URL — is a refusal.
    changelog.d/     deletions only. A cut removes the fragments it folded in;
                     it never adds or edits one.
    CHANGELOG.md     content is not asserted here: every released block is
                     already pinned by `released_changelog_sha256` and guarded
                     by `tests/test_changelog_integrity.py`, which the merge
                     queue runs on the cut itself.

Anything outside those five paths is refused outright.

Unlike the path check, this cannot be satisfied by a diff that merely looks
tidy: an attacker would have to produce a `pyproject.toml` that differs from
the base in nothing but the version line, which is the same thing as not
attacking.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable

ALLOWED_PATHS = ("CHANGELOG.md", "pyproject.toml", "server.json", "uv.lock")
FRAGMENT_DIR = "changelog.d/"

_VERSION_LINE = re.compile(r'^version\s*=\s*"(?P<v>[^"]+)"', re.MULTILINE)
_CHECKSUM_LINE = re.compile(r'^released_changelog_sha256\s*=\s*"[0-9a-fA-F]*"', re.MULTILINE)
_LOCK_PROJECT_VERSION = re.compile(
    r'(?P<head>\[\[package\]\]\nname = "agnes-the-ai-analyst"\nversion = ")[^"]+(?P<tail>")'
)

# A reader maps (ref, path) -> file contents, or None when the file is absent.
Reader = Callable[[str, str], "str | None"]


def _semver(value: str) -> tuple[int, ...] | None:
    parts = value.split("+")[0].split(".")
    if len(parts) != 3:
        return None
    try:
        return tuple(int(p) for p in parts)
    except ValueError:
        return None


def _normalize(text: str, pattern: re.Pattern[str], placeholder: str) -> str:
    """Blank out every match so the rest can be compared byte-for-byte."""
    return pattern.sub(placeholder, text)


def verify(
    base: str,
    head: str,
    changed: list[str],
    read: Reader,
) -> list[str]:
    """Return the reasons this diff is not a release cut. Empty list = it is."""
    problems: list[str] = []

    outside = [p for p in changed if p not in ALLOWED_PATHS and not p.startswith(FRAGMENT_DIR)]
    if outside:
        problems.append(f"changes files a cut never touches: {', '.join(sorted(outside))}")

    # A cut is not merely "nothing forbidden" — it must BE a version bump.
    # Without this, an empty diff, or one touching only CHANGELOG.md, passes
    # every check below by vacuity (the per-file rules only run when that file
    # changed) and gets approved as a release cut.
    if not changed:
        problems.append("empty diff: a cut always bumps the version")
    elif "pyproject.toml" not in changed:
        problems.append(
            "does not change pyproject.toml: a cut is a version bump, "
            f"and this only touches {', '.join(sorted(changed))}"
        )
    elif "CHANGELOG.md" not in changed:
        # A cut renames `## [Unreleased]` to the new version, so CHANGELOG.md
        # always moves. Without this, a metadata-only diff — the three version
        # fields and nothing else — is approved as a release, which is broader
        # than what this gate claims to allow. Fragment deletions are NOT
        # required: a cut whose content came from inline `[Unreleased]`
        # bullets legitimately deletes none.
        problems.append(
            "does not change CHANGELOG.md: a cut always renames [Unreleased] "
            "to the new version, so a version-only diff is not one"
        )

    # --- changelog.d/: deletions only -------------------------------------
    for path in changed:
        if not path.startswith(FRAGMENT_DIR):
            continue
        if read(head, path) is not None:
            problems.append(f"{path}: a cut only deletes fragments, it never adds or edits one")

    # --- pyproject.toml: the version line, and nothing else ---------------
    new_version: str | None = None
    if "pyproject.toml" in changed:
        before, after = read(base, "pyproject.toml"), read(head, "pyproject.toml")
        if before is None or after is None:
            problems.append("pyproject.toml: missing on one side of the diff")
        else:
            m_before, m_after = _VERSION_LINE.search(before), _VERSION_LINE.search(after)
            if not m_before or not m_after:
                problems.append("pyproject.toml: no [project] version line to compare")
            else:
                old_v, new_version = m_before.group("v"), m_after.group("v")
                ov, nv = _semver(old_v), _semver(new_version)
                if ov is None or nv is None:
                    problems.append(f"pyproject.toml: version {old_v!r} -> {new_version!r} is not X.Y.Z")
                elif nv <= ov:
                    problems.append(f"pyproject.toml: version must move up, got {old_v} -> {new_version}")

            # Everything but the version line and the re-stamped checksum
            # must be identical. This is the check that stops a dependency
            # being smuggled in through an allowed path.
            def _strip(t: str) -> str:
                t = _normalize(t, _VERSION_LINE, 'version = "<v>"')
                return _normalize(t, _CHECKSUM_LINE, 'released_changelog_sha256 = "<s>"')

            if _strip(before) != _strip(after):
                problems.append(
                    "pyproject.toml: differs beyond the version line "
                    "(a cut changes nothing else — dependencies included)"
                )

    # --- server.json: the version field, and nothing else -----------------
    if "server.json" in changed:
        before, after = read(base, "server.json"), read(head, "server.json")
        if before is None or after is None:
            problems.append("server.json: missing on one side of the diff")
        else:
            try:
                b, a = json.loads(before), json.loads(after)
            except json.JSONDecodeError as exc:
                problems.append(f"server.json: not valid JSON ({exc.msg})")
            else:
                if new_version is not None and a.get("version") != new_version:
                    problems.append(
                        f"server.json: version {a.get('version')!r} does not match pyproject's {new_version!r}"
                    )
                b.pop("version", None)
                a.pop("version", None)
                if b != a:
                    problems.append("server.json: differs beyond the version field")

    # --- uv.lock: the project's own version entry, and nothing else -------
    if "uv.lock" in changed:
        before, after = read(base, "uv.lock"), read(head, "uv.lock")
        if before is None or after is None:
            problems.append("uv.lock: missing on one side of the diff")
        elif _LOCK_PROJECT_VERSION.sub(r"\g<head><v>\g<tail>", before) != (
            _LOCK_PROJECT_VERSION.sub(r"\g<head><v>\g<tail>", after)
        ):
            problems.append(
                "uv.lock: differs beyond this project's own version entry "
                "(a cut re-locks nothing else — no package, hash or URL moves)"
            )

    return problems


def _git_reader(repo: str | None = None) -> Reader:
    def read(ref: str, path: str) -> str | None:
        cmd = ["git"]
        if repo:
            cmd += ["-C", repo]
        cmd += ["show", f"{ref}:{path}"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return proc.stdout if proc.returncode == 0 else None

    return read


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="base commit-ish")
    parser.add_argument("--head", required=True, help="head commit-ish")
    parser.add_argument("--repo", default=None, help="run git in this directory")
    args = parser.parse_args(argv)

    cmd = ["git"]
    if args.repo:
        cmd += ["-C", args.repo]
    cmd += ["diff", "--name-only", f"{args.base}..{args.head}"]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        print(f"error: git diff failed: {proc.stderr.strip()}", file=sys.stderr)
        return 2
    changed = [line for line in proc.stdout.splitlines() if line.strip()]

    problems = verify(args.base, args.head, changed, _git_reader(args.repo))
    if problems:
        print("this diff is NOT a release cut:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print(f"verified: {len(changed)} file(s), all consistent with a release cut")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
