from __future__ import annotations

import importlib.metadata
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"


def _declared(name: str) -> Requirement:
    project = tomllib.loads(PYPROJECT.read_text())["project"]
    groups = [project.get("dependencies", []), *project.get("optional-dependencies", {}).values()]
    for entry in (entry for group in groups for entry in group):
        requirement = Requirement(entry)
        if requirement.name == name:
            return requirement
    raise AssertionError(f"{name} is not a dependency in pyproject.toml")


def test_the_installed_sqlglot_satisfies_the_declared_range():
    requirement = _declared("sqlglot")
    installed = Version(importlib.metadata.version("sqlglot"))
    assert requirement.specifier.contains(installed, prereleases=True), (
        f"sqlglot {installed} is installed but pyproject.toml requires {requirement.specifier}; the BigQuery "
        "statement classifier relies on that range. Reinstall: uv pip install 'sqlglot"
        f"{requirement.specifier}'"
    )
