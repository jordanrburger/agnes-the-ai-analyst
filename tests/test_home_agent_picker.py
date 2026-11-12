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


def test_grok_bot_tile_appears_only_when_its_switch_is_on(tmp_path, monkeypatch):
    import app.instance_config as ic
    from app.web.agent_registry import visible_agents

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "state").mkdir()
    ic.reset_cache()
    assert "grok-bot" not in [agent.id for agent in visible_agents()]

    (tmp_path / "state" / "instance.yaml").write_text("features:\n  grok_bot_skills: true\n")
    ic.reset_cache()
    assert "grok-bot" in [agent.id for agent in visible_agents()]
    ic.reset_cache()
