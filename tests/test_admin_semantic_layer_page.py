"""Tests for the /admin/semantic-layer page.

REBUILT in F4.1. The page used to be a Keboola sync-ops view: one row per
master-token Keboola connection, plus hand-computed "connections without a
master token", "orphaned rows" and "legacy / unattributed" sections. All of
that is gone — not moved, gone — and its assertions with it:

* ``connections_without_master`` is now a ROW in the cross-domain report (the
  wrapper in ``src/semantic/coverage.py`` fills the hole K0.5 leaves), not a
  separate list beneath the table;
* the connection-scoped ``orphaned`` count measured stale flat
  ``metric_definitions`` / ``glossary_terms`` rows, which are projections of
  the canonical document rather than the truth; its successor is F4.2's
  source-agnostic "disconnected models" check;
* ``null_absorbed`` / "legacy / unattributed" is the report's synthetic
  ``__local__`` bucket.

What stays identical: the URL and the ``require_admin`` gate.
"""

from __future__ import annotations


import pytest

from tests import _ds_page_source


@pytest.fixture(autouse=True)
def _reset_refresh_state():
    """Both refresh modules keep a module-level `_refresh_state` dict shared
    with their own endpoint tests — reset them around every test in this file
    too. The page's strip reads the sweep's; the Keboola one still backs the
    login-triggered sync."""
    from app.api import keboola_semantic_layer_refresh as keboola_module
    from app.api import semantic_sources_refresh as sweep_module

    reset = {
        "run_id": None,
        "started_at": None,
        "last_completed_at": None,
        "last_status": None,
        "last_result": None,
    }
    for module in (keboola_module, sweep_module):
        module._refresh_state.update(reset)
    yield
    for module in (keboola_module, sweep_module):
        module._refresh_state.update(reset)


class TestTheRetiredKeboolaSpecificSections:
    """These are deletions, so they are asserted as absences. Each has a
    named successor (see the module docstring) — none is a capability lost."""

    def test_the_three_way_missing_token_reason_survived_the_move(self, seeded_app):
        from src.repositories import source_connections_repo
        from src.semantic.coverage import _keboola_missing_master_reason

        source_connections_repo().create(
            id="conn-nourl",
            name="No URL",
            source_type="keboola",
            config={},
            is_default=False,
            created_by="test",
        )
        conn = source_connections_repo().get("conn-nourl")
        assert _keboola_missing_master_reason(conn) == "no owner (master) token — the semantic-layer sync cannot run"


def test_the_data_sources_page_shows_both_mismatch_codes():
    """Devin Review on #1248: the more serious warning was filtered out.

    A master token contradicting the project the connection is locked to
    stops the sync outright — and the message tells the admin to go to this
    page, which then did not show it.
    """

    src = _ds_page_source.page_source()
    assert 'w.code === "master_token_project_mismatch"' in src
    assert 'w.code === "token_project_mismatch"' in src
