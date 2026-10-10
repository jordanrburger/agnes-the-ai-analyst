"""Tests for `agnes tools` — the on-demand connector setup surface.

The install prompt references connectors by name (`agnes tools list`
/ `agnes tools show <slug>`) instead of inlining every SKILL.md body;
these tests pin the CLI half of that contract.
"""

from __future__ import annotations


def test_registered_in_main_app():
    from cli.main import app

    names = {
        getattr(g, "name", None) or (g.typer_instance.info.name if hasattr(g, "typer_instance") else None)
        for g in app.registered_groups
    }
    registered = {n for n in names if n}
    assert "tools" in registered
    assert not {"connector", "connectors"} & registered
