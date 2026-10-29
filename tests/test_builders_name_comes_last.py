"""Every authoring surface opens on what the thing IS, not what it is called.

TCRD-205. The name is the least interesting decision on these forms and the
hardest to make first — you do not know what to call a thing you have not
described yet — and on the data package it was actively harmful, because the
slug derives from the name as you type, so a placeholder name immediately
became a placeholder identifier.

These assert ORDER IN THE EMITTED MARKUP, by offset, rather than checking a
comment: a reorder that puts the name back on top fails here even if every
comment still claims otherwise.
"""

from __future__ import annotations

from pathlib import Path

import pytest

AGENTS = Path("app/web/templates/agents.html")
DRAWER = Path("app/web/static/js/components/package_drawer.js")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _identity_body(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i : src.index(end, i)]


# ── agents ─────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def agent_identity() -> str:
    return _identity_body(_read(AGENTS), "function identityBody", "function toolbar")


def test_the_agent_form_opens_on_what_it_is_for(agent_identity):
    assert agent_identity.index("Role") < agent_identity.index('data-ag-field="name"')


def test_the_agent_name_is_the_last_field(agent_identity):
    name = agent_identity.index('data-ag-field="name"')
    for earlier in ('data-ag-field="role"', 'data-ag-field="instructions"', "data-ag-tone", 'data-ag-field="greeting"'):
        assert agent_identity.index(earlier) < name, f"{earlier} must come before the name"


# ── skills / plugins / agent templates ─────────────────────────────────────


# ── data package drawer ────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def drawer() -> str:
    return _read(DRAWER)
