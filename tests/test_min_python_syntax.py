"""Every Python file must parse on the OLDEST interpreter `requires-python` allows.

CI and the Docker image run the newest supported Python, so syntax that only a
newer interpreter accepts (e.g. PEP 701 f-strings that reuse the outer quote,
3.12+) passes every CI job and then breaks the import of the whole app in a
venv on the minimum version. `ast.parse(feature_version=...)` does not catch
that class — the 3.12+ tokenizer accepts it regardless — so this asks ruff,
which checks version-gated syntax against an explicit target, instead.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _min_python_target() -> str:
    """`requires-python = ">=3.11,..."` -> ruff target `py311`."""
    spec = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())["project"]["requires-python"]
    match = re.search(r">=\s*3\.(\d+)", spec)
    assert match, f"requires-python has no '>=3.N' lower bound: {spec!r}"
    return f"py3{match.group(1)}"


def test_tree_parses_on_minimum_supported_python() -> None:
    target = _min_python_target()
    # E9 only: the question is "does it parse on that version", not a lint.
    # Config-driven excludes still apply (no --isolated).
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--target-version",
            target,
            "--select",
            "E9",
            "--output-format",
            "concise",
            str(REPO_ROOT),
        ],
        capture_output=True,
        check=False,
        text=True,
        cwd=REPO_ROOT,
    )
    assert "No module named ruff" not in result.stderr, (
        "ruff is missing from this environment; install the `dev` extra (it pins ruff)"
    )
    assert result.returncode == 0, (
        f"Syntax not valid on the minimum supported Python ({target}, from requires-python). "
        "Rewrite it in the older form (e.g. hoist an f-string's inner quoted expression "
        f"into a variable):\n{result.stdout}{result.stderr}"
    )
