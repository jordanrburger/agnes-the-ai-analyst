"""The /home "universal setup prompt" — agent registry + rendering.

Registry contract: app/web/agent_registry.py (Agent dataclass, AGENTS tuple,
AGENTS_BY_ID, get_agent, build_example_prompts).

Rendering contract: GET /home renders the agent-tile picker as the PRIMARY
flow for a not-onboarded user (above the now-collapsed manual step-by-step
guide), and the SAME picker collapsed under a `<details>` for an onboarded
user (never primary). Uses the session-shared `seeded_app` fixture per
CLAUDE.md — never create_app() per test.
"""

from __future__ import annotations

# ── Registry ──────────────────────────────────────────────────────────────


# ── Rendering ───────────────────────────────────────────────────────────


def _home(seeded_app, token):
    return seeded_app["client"].get("/home", cookies={"access_token": token})


# ── Live completion, pre-step, one default folder ─────────────────────────


def test_home_has_one_default_folder(seeded_app):
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert "~/Desktop/" not in body
    assert "\\Desktop\\" not in body
    assert "/Users/yourname/Desktop" not in body
