"""`agnes --help` groups ~50 flat top-level commands into named panels —
this pins the allowed panel set and guards against a future command
landing ungrouped.
"""

from __future__ import annotations

import typer

from cli.main import (
    _PANEL_ADMIN,
    _PANEL_AGENTS_TOOLS,
    _PANEL_DATA_QUERIES,
    _PANEL_GETTING_STARTED,
    _PANEL_LIBRARY_STACK,
    _PANEL_PUBLISHING_APPS,
    _PANEL_SEMANTICS_KNOWLEDGE,
    _PANEL_SUPPORT,
    _PANEL_WORKSPACE_INTERNALS,
    app,
)

_ALLOWED_PANELS = {
    _PANEL_GETTING_STARTED,
    _PANEL_DATA_QUERIES,
    _PANEL_SEMANTICS_KNOWLEDGE,
    _PANEL_AGENTS_TOOLS,
    _PANEL_LIBRARY_STACK,
    _PANEL_PUBLISHING_APPS,
    _PANEL_WORKSPACE_INTERNALS,
    _PANEL_SUPPORT,
    _PANEL_ADMIN,
}


def _is_hidden_group(group) -> bool:
    hidden = group.hidden
    if isinstance(hidden, typer.models.DefaultPlaceholder):
        hidden = getattr(group.typer_instance.info, "hidden", False)
        if isinstance(hidden, typer.models.DefaultPlaceholder):
            hidden = False
    return bool(hidden)


def test_every_visible_top_level_command_has_an_allowed_panel():
    missing = []
    for cmd in app.registered_commands:
        if cmd.hidden:
            continue
        if cmd.rich_help_panel not in _ALLOWED_PANELS:
            missing.append(("command", cmd.name, cmd.rich_help_panel))

    for group in app.registered_groups:
        if _is_hidden_group(group):
            continue
        if group.rich_help_panel not in _ALLOWED_PANELS:
            missing.append(("group", group.name, group.rich_help_panel))

    assert not missing, (
        "top-level commands must declare rich_help_panel from the allowed "
        f"set {sorted(_ALLOWED_PANELS)} in cli/main.py: {missing}"
    )


def test_hidden_self_update_alias_stays_hidden():
    aliases = [g for g in app.registered_groups if g.name == "self-update"]
    assert len(aliases) == 1
    assert _is_hidden_group(aliases[0])
