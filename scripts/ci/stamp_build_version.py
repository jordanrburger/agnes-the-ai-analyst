#!/usr/bin/env python3
"""Stamp the image's build number onto the package version, at build time.

Why this exists
---------------
`agnes self-upgrade` (and the SessionStart `agnes update` hook) only installs
when the server's wheel is strictly newer than the installed one — it compares
the PEP 440 version and is a no-op otherwise (`cli/commands/self_upgrade.py`,
`cli/update_check.py`). That version used to come from `pyproject.toml` alone,
which moves only when a human approves the daily release-cut PR. When one cut
sat unapproved for nine days (#2330), the server kept serving a newer wheel
under the SAME version, so every analyst's `agnes update` silently did nothing
and nobody's CLI moved for nine days.

The fix is to make the version that the CLI compares move on its own, on every
push to `main`, without a PR in the path. `release.yml` already claims a unique,
monotonic CalVer build id (`YYYY.MM.N`) before it builds; this script appends
that id to the package version as a PEP 440 **local version segment**:

    0.101.0  +  2026.09.124   ->   0.101.0+2026.9.124

Local segments are exactly the right tool: they order the way we need without
touching the public version's meaning.

    0.101.0+2026.9.123 < 0.101.0+2026.9.124   every push is newer
    0.101.0+2026.9.500 < 0.101.0+2026.10.1    N resets monthly; the month wins
    0.101.0+2026.9.999 < 0.102.0              a real cut still outranks builds
    0.101.0+2026.9.124 < 0.101.0+2026.9.123   FALSE — a rollback never prompts

So `pyproject.toml` keeps owning the product version a human chooses, and the
build owns the "is there something newer to install" question that has to be
automatic. The package is not published to any index, so a local segment costs
nothing (PyPI would reject one).
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

# YYYY.MM.N. Every publishing workflow (release, image-rich)
# passes the Actions RUN ID as N, from `date -u +%Y.%m`'s month. One source for
# all of them, because the comparison is not confined to a channel: an analyst
# has one CLI install and points it at whichever instance they are using, so a
# channel-dependent magnitude would let one channel's build outrank every later
# build of another and freeze the upgrade.
#
# Not the commit timestamp, which an earlier version of this used: commit time
# is author-controlled, second-resolution, and neither unique nor monotonic.
# This repository's own history proves both failure modes — two first-parent
# commits share 1788873905, and ebfb8d690 is 237 seconds EARLIER than its
# parent 19fcbabb6. Run ids are assigned by GitHub, increase repository-wide,
# and are never reused.
#
# Anything else is refused rather than stamped: a malformed id would still
# *build*, but could order wrongly against the next one, and a CLI that
# silently stops upgrading is the failure this script exists to prevent.
_BUILD_ID_RE = re.compile(r"^[0-9]{4}\.[0-9]{2}\.[0-9]+$")

_VERSION_LINE_RE = re.compile(r'^version\s*=\s*"(?P<version>[^"]+)"', re.MULTILINE)


class StampError(ValueError):
    """The inputs cannot produce a correctly-ordered version."""


def stamped_version(base: str, build_id: str) -> str:
    """Return `base` with `build_id` appended as a PEP 440 local segment.

    Refuses a base that already carries one: stamping twice would produce
    `0.101.0+a+b`, which is not a valid version at all.
    """
    if not _BUILD_ID_RE.match(build_id):
        raise StampError(f"build id must look like YYYY.MM.N (as release.yml claims it), got {build_id!r}")
    if "+" in base:
        raise StampError(f"base version {base!r} already carries a local segment — refusing to stamp twice")
    return f"{base}+{_canonical_local(build_id)}"


def _canonical_local(build_id: str) -> str:
    return ".".join(str(int(part)) for part in build_id.split("."))


def stamp_pyproject(path: Path, build_id: str) -> str:
    """Rewrite `path`'s `[project] version` in place. Returns the new version.

    The rewrite is textual — a TOML round-trip would reformat the whole file —
    so it edits the FIRST `version = "..."` line. That is true today because
    `[project]` is the first table, but it is an assumption about file order,
    not a fact about TOML: move another table above `[project]` and this would
    silently stamp the wrong key, detaching the advertised version from the
    wheel. So the line is checked against what a real parser reads at
    `[project].version`, and a disagreement refuses the build rather than
    shipping a version that means nothing. Later `version =` keys (a
    dependency pin, a tool table) keep their values either way.
    """
    text = path.read_text(encoding="utf-8")
    match = _VERSION_LINE_RE.search(text)
    if match is None:
        raise StampError(f'no `version = "..."` line found in {path}')

    declared = tomllib.loads(text).get("project", {}).get("version")
    if declared is None:
        raise StampError(f"{path} has no [project].version")
    if declared != match.group("version"):
        raise StampError(
            f"the first `version =` line in {path} is {match.group('version')!r} but "
            f"[project].version is {declared!r} — refusing to stamp the wrong key "
            "(has a table been moved above [project]?)"
        )

    new_version = stamped_version(declared, build_id)
    start, end = match.span("version")
    path.write_text(text[:start] + new_version + text[end:], encoding="utf-8")
    return new_version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-id", required=True, help="CalVer build id, YYYY.MM.N")
    parser.add_argument("--pyproject", default="pyproject.toml", type=Path, help="file to rewrite in place")
    parser.add_argument(
        "--base",
        default=None,
        help=(
            "Print the stamped form of this version and write nothing. Lets CI "
            "label the image with the same version the wheel will carry, "
            "without two places defining the format."
        ),
    )
    args = parser.parse_args(argv)
    try:
        if args.base is not None:
            print(stamped_version(args.base, args.build_id))
        else:
            print(stamp_pyproject(args.pyproject, args.build_id))
    except StampError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
