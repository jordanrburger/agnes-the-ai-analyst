"""Four regressions the UX audit caught, pinned so they cannot come back.

Each of these was working code that a later change broke — which is why they
are worth guards rather than comments. They are unrelated to each other except
in provenance: all four shipped in the same fortnight of builder work, and all
four were invisible to the existing tests because each test asserted the
mechanism rather than the outcome.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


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
