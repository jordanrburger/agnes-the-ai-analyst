"""Files under ``docs/`` that runtime code reads must reach the image and the wheel.

``.dockerignore`` excludes ``docs/`` wholesale, so every doc a server surface
reads from disk needs an explicit ``!`` exception or it silently goes missing
on a deployed instance: ``/documentation/api`` and the MCP
``documentation_api`` tool rendered "API reference unavailable", and
``/marketplace/format-guide`` rendered "Format guide unavailable", for as long
as the exception was absent. No unit test noticed, because a source checkout
always has the file.

The CLI is a separate trap: it is installed from the wheel (on an analyst's
laptop, and non-editably inside the image too), where no ``docs/`` directory
exists, so ``agnes docs api`` needs the file force-included into the wheel.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# Both ignore lists the production-shaped images are built with. BuildKit uses
# `<Dockerfile>.dockerignore` INSTEAD of the root list when one exists, so the
# E2E copy has to carry the same exceptions (see the note at its top).
IGNORE_FILES = (".dockerignore", "tests/e2e/Dockerfile.e2e.dockerignore")

RUNTIME_CODE_DIRS = ("app", "src", "cli", "services", "connectors", "config")

# `... / "docs" / "a" / "b.md"` — how every runtime reader builds the path.
_DOCS_PATH_RE = re.compile(r'/\s*"docs"((?:\s*/\s*"[^"]+")+)')

# Readers the scan must find. A refactor that changes how the path is spelled
# would otherwise leave the scan silently empty and this guard vacuous.
KNOWN_RUNTIME_DOCS = {
    "docs/api-reference.md",
    "docs/curated-marketplace-format.md",
    "docs/examples/design-systems",
}


def _runtime_docs_paths() -> set[str]:
    found: set[str] = set()
    for top in RUNTIME_CODE_DIRS:
        for py in (REPO / top).rglob("*.py"):
            for m in _DOCS_PATH_RE.finditer(py.read_text(encoding="utf-8")):
                parts = re.findall(r'"([^"]+)"', m.group(1))
                found.add("/".join(["docs", *parts]))
    return found


def _pattern_regex(pattern: str) -> re.Pattern[str]:
    """Translate one .dockerignore pattern (Go filepath.Match + `**`)."""
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def _is_excluded(path: str, ignore_lines: list[str]) -> bool:
    """Docker's rule: the LAST pattern matching the path or any parent wins."""
    parents = [path]
    while "/" in parents[-1]:
        parents.append(parents[-1].rsplit("/", 1)[0])
    excluded = False
    for raw in ignore_lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        pattern = line[1:].strip() if negate else line
        rx = _pattern_regex(pattern.strip("/"))
        if any(rx.match(p) for p in parents):
            excluded = not negate
    return excluded


def test_matcher_follows_docker_semantics():
    lines = ["docs/", "!docs/keep.md", "!docs/examples/design-systems", "*.pyc"]
    assert _is_excluded("docs/other.md", lines)
    assert not _is_excluded("docs/keep.md", lines)
    assert not _is_excluded("docs/examples/design-systems/x/bundle.json", lines)
    assert _is_excluded("docs/examples/other.json", lines)
    assert _is_excluded("a.pyc", lines)
    assert not _is_excluded("app/main.py", lines)
    # a later rule re-excludes what an earlier exception let through
    assert _is_excluded("docs/keep.md", [*lines, "docs/"])


def test_scan_finds_the_known_runtime_docs_readers():
    missing = KNOWN_RUNTIME_DOCS - _runtime_docs_paths()
    assert not missing, (
        f"the runtime-docs scan no longer finds {sorted(missing)} — a reader changed how it "
        "builds its path; update _DOCS_PATH_RE so this guard keeps covering it"
    )


def test_every_docs_file_runtime_code_reads_ships_in_the_image():
    paths = _runtime_docs_paths()
    for rel in sorted(paths):
        assert (REPO / rel).exists(), f"runtime code reads {rel}, which does not exist in the repo"
    for ignore_file in IGNORE_FILES:
        lines = (REPO / ignore_file).read_text(encoding="utf-8").splitlines()
        leaked = sorted(p for p in paths if _is_excluded(p, lines))
        assert not leaked, (
            f"{ignore_file} keeps {leaked} out of the build context, but runtime code reads "
            "them from disk — add a `!<path>` exception AFTER the `docs/` line "
            "(and in every ignore list in IGNORE_FILES)"
        )


def test_cli_api_reference_is_force_included_in_the_wheel():
    """`agnes docs api` runs from the installed wheel, which has no `docs/`."""
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    force = pyproject["tool"]["hatch"]["build"]["targets"]["wheel"].get("force-include", {})
    assert force.get("docs/api-reference.md") == "cli/_docs/api-reference.md", (
        "force-include docs/api-reference.md as cli/_docs/api-reference.md, the wheel path "
        "cli/commands/docs.py reads first"
    )

    from cli.commands import docs as cli_docs

    packaged = Path(cli_docs.__file__).resolve().parent.parent / "_docs" / "api-reference.md"
    assert packaged in cli_docs._api_reference_candidates()
    # in a source checkout the fallback resolves to the real file
    assert cli_docs._api_reference_path().is_file()
