"""Sections whose scheduler rows are re-derived every minute report ``live`` (#2855).

The scheduler used to read these once at start, so ``/admin/server-config``
told the admin to restart it. Every reader of the keys below resolves them per
call (``get_session_analysis_config`` and friends are thin ``get_value``
wrappers), and the scheduler re-derives its rows each minute
(``services.scheduler.__main__.reconcile_tick``), so a save applies without one.
"""

from __future__ import annotations

import re

import pytest

from app.api import admin


@pytest.mark.parametrize(
    ("section", "patch"),
    [
        ("session_analysis", {"enabled": True}),
        ("session_analysis", {"clustering": {"enabled": True}}),
        ("session_analysis", {"interval_minutes": 30, "corpora": ["chat"]}),
        ("acl_sync", {"interval_hours": 2}),
        ("support", {"retry_interval": 600}),
        ("extraction", {"schedule": "every 1h"}),
    ],
)
def test_scheduler_row_sections_need_no_restart(section, patch):
    assert admin._effect_for_section(section, patch) == "live"


def test_no_scheduler_restart_is_offered_for_them():
    sections = {"session_analysis": "live", "acl_sync": "live", "support": "live", "extraction": "live"}
    assert admin._restart_targets(sections) == []


def _hints(node):
    if isinstance(node, dict):
        if isinstance(node.get("hint"), str):
            yield node["hint"]
        for value in node.values():
            yield from _hints(value)


def test_field_hints_do_not_promise_a_restart():
    for section in ("session_analysis", "acl_sync"):
        for hint in _hints(admin._KNOWN_FIELDS[section]):
            # "a restart-refire" (the sweep's self-guard) is a different thing;
            # only a promise that a restart is needed is wrong now.
            assert not re.search(r"(needs?|requires?|after|until|effective after)[^.]{0,40}restart", hint, re.I), (
                section,
                hint,
            )
