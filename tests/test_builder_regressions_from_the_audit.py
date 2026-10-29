"""Four regressions the UX audit caught, pinned so they cannot come back.

Each of these was working code that a later change broke — which is why they
are worth guards rather than comments. They are unrelated to each other except
in provenance: all four shipped in the same fortnight of builder work, and all
four were invisible to the existing tests because each test asserted the
mechanism rather than the outcome.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MCP_JS = ROOT / "app" / "web" / "static" / "js" / "components" / "mcp_builder.js"


def test_the_no_model_predicate_agrees_with_the_thing_it_predicts():
    """`llm_configured()` asks `create_extractor_from_env_or_config` rather
    than restating its resolution order — a first version restated it and was
    wrong in the ordinary case (a config naming a provider with no key present
    reads as configured, then raises when the turn builds the client). This
    pins the agreement across the cases that separate the two readings."""
    import os
    from unittest import mock

    from connectors.llm import create_extractor_from_env_or_config, llm_configured

    cases = [
        ({}, {}),  # nothing configured
        ({"ANTHROPIC_API_KEY": "sk-test"}, {}),
        ({"LLM_API_KEY": "sk-test"}, {}),
        ({"ANTHROPIC_VERTEX_PROJECT_ID": "p", "CLOUD_ML_REGION": "us-east5"}, {}),
        # The case that broke the first implementation: a block that NAMES a
        # provider while no credential is present anywhere.
        ({}, {"provider": "anthropic", "model": "claude-sonnet-5"}),
    ]
    for env, ai_config in cases:
        clean = {k: "" for k in ("ANTHROPIC_API_KEY", "LLM_API_KEY", "ANTHROPIC_VERTEX_PROJECT_ID")}
        with mock.patch.dict(os.environ, {**clean, **env}, clear=False):
            predicted = llm_configured(ai_config)
            try:
                create_extractor_from_env_or_config(ai_config)
                actual = True
            except ValueError:
                actual = False
            except Exception:  # noqa: BLE001 - a provider that builds but errors is still configured
                actual = True
            assert predicted is actual, f"predicate and factory disagree for env={env}"


def test_turning_a_tool_off_disables_it_and_the_panel_reads_the_stored_flag():
    """Two halves of one regression in the MCP edit builder: the loader marked
    every returned tool enabled, and the toggle deleted rather than disabled."""
    js = MCP_JS.read_text(encoding="utf-8")
    assert "draft.enabled[String(t.original_name || t.exposed_name || '')] = t.enabled !== false;" in js, (
        "the edit panel reports every tool as on again, whatever the admin set"
    )
    body = re.search(r"function saveEdit\(\) \{(.*?)\n  \}", js, re.DOTALL)
    assert body, "saveEdit moved — re-point this guard"
    assert "method: 'DELETE'" not in body.group(1).split("grants/")[0], (
        "turning a tool off destroys its registration again"
    )
    assert "{ enabled: false }" in body.group(1) and "{ enabled: true }" in body.group(1), (
        "the toggle no longer maps to enable/disable"
    )


def test_a_partial_grant_is_shown_rather_than_reported_as_nobody():
    """Groups holding SOME of a source's tools were excluded from the Access
    list, so the section printed "Nobody yet … registered and unreachable" over
    a source a group could already reach — directly under a progress line that
    said so."""
    js = MCP_JS.read_text(encoding="utf-8")
    assert "function partialRows()" in js, "partial grants are invisible again"
    body = re.search(r"function accessBody\(\) \{(.*?)\n  \}", js, re.DOTALL)
    assert body and "partialRows()" in body.group(1), "the Access section does not render them"
    assert "editing && editing.partialGroups.length" in body.group(1), (
        "the categorical 'Nobody yet' can print over a live partial grant again"
    )
