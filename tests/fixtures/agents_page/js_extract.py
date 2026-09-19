"""Shared regex extraction helpers for `tests/fixtures/agents_page/*`.

Kept separate from `render_fixture.py` (which stays standalone-runnable
from a historical worktree that predates this file) so the CURRENT-tree
parity test does not duplicate the extraction logic.
"""

from __future__ import annotations

import re


def extract_function(source: str, name: str) -> str:
    """The full text of `function <name>(...) { ... }` at 2-space top-level
    indent — the same convention `tests/test_agents_page_governance.py`
    relies on (`_fn`)."""
    m = re.search(r"( {2}function " + re.escape(name) + r"\(.*?\n {2}\}\n)", source, re.DOTALL)
    if not m:
        raise AssertionError(f"{name} not found in template source")
    return m.group(1)


def extract_var(source: str, name: str) -> str:
    m = re.search(r"( {2}var " + re.escape(name) + r" = .*?;\n)", source, re.DOTALL)
    if not m:
        raise AssertionError(f"{name} not found in template source")
    return m.group(1)
