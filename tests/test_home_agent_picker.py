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

import dataclasses

import pytest

from tests._template_assertions import ElementNotFound, assert_element

# ── Registry ──────────────────────────────────────────────────────────────

_EXPECTED_IDS = {
    "claude-code",
    "codex",
    "cursor",
    "gemini-cli",
    "opencode",
    "vscode-copilot",
    "claude-desktop",
    "claude-ai",
    "chatgpt",
    "other",
}

_COMMANDS_IDS = {"claude-code", "codex", "cursor", "gemini-cli", "opencode", "vscode-copilot", "other"}
_CONNECTOR_IDS = {"claude-desktop", "claude-ai", "chatgpt"}


def test_registry_has_required_agent_ids():
    from app.web.agent_registry import AGENTS_BY_ID

    assert set(AGENTS_BY_ID) == _EXPECTED_IDS


def test_registry_order_matches_the_spec():
    from app.web.agent_registry import AGENTS

    assert [a.id for a in AGENTS] == [
        "claude-code",
        "codex",
        "cursor",
        "gemini-cli",
        "opencode",
        "vscode-copilot",
        "claude-desktop",
        "claude-ai",
        "chatgpt",
        "other",
    ]


def test_registry_capabilities_split_commands_vs_connector():
    from app.web.agent_registry import get_agent

    for agent_id in _COMMANDS_IDS:
        agent = get_agent(agent_id)
        assert agent is not None, agent_id
        assert agent.capability == "commands", agent_id
    for agent_id in _CONNECTOR_IDS:
        agent = get_agent(agent_id)
        assert agent is not None, agent_id
        assert agent.capability == "connector", agent_id
    assert _COMMANDS_IDS | _CONNECTOR_IDS == _EXPECTED_IDS


def test_get_agent_returns_none_for_unknown_id():
    from app.web.agent_registry import get_agent

    assert get_agent("does-not-exist") is None


def test_agent_is_a_frozen_dataclass_with_required_fields():
    from app.web.agent_registry import Agent

    assert dataclasses.is_dataclass(Agent)
    agent = Agent(id="x", label="X", capability="commands", hint="hint text", icon=None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        agent.id = "y"  # type: ignore[misc]


def test_bundled_icons_resolve_to_real_static_files_others_are_none():
    """Icons are only wired for tools whose .ico actually ships under
    app/web/static/img/tools/ (checked at import time, not hardcoded)."""
    from app.web.agent_registry import get_agent

    assert get_agent("claude-code").icon == "img/tools/claude-code.ico"
    assert get_agent("cursor").icon == "img/tools/cursor.ico"
    assert get_agent("vscode-copilot").icon == "img/tools/vscode.ico"
    # These tools' .ico files don't ship in this repo — icon stays None
    # rather than link a 404.
    assert get_agent("claude-desktop").icon is None
    assert get_agent("chatgpt").icon is None
    assert get_agent("claude-ai").icon is None
    assert get_agent("codex").icon is None
    assert get_agent("gemini-cli").icon is None
    assert get_agent("opencode").icon is None
    assert get_agent("other").icon is None


def test_build_example_prompts_falls_back_when_catalog_is_empty():
    from app.web.agent_registry import build_example_prompts

    user = {"id": "u1", "email": "u@example.com", "is_admin": True, "groups": []}
    prompts = build_example_prompts(None, user, "Agnes")
    assert 3 <= len(prompts) <= 4
    assert prompts[0] == "Use Agnes to list which tables I have access to"
    # No accessible tables — no "first 5 rows of <table>" example.
    assert not any("first 5 rows" in p for p in prompts)


# ── Rendering ───────────────────────────────────────────────────────────


def _home(seeded_app, token):
    return seeded_app["client"].get("/home", cookies={"access_token": token})


def test_home_not_onboarded_renders_agent_grid_as_primary(seeded_app):
    """A not-onboarded user gets the agent picker directly (not inside a
    closed <details>) ABOVE the now-collapsed manual step-by-step guide."""
    resp = _home(seeded_app, seeded_app["analyst_token"])
    assert resp.status_code == 200
    body = resp.text

    # Primary: the card itself renders un-collapsed.
    assert_element(body, "div", attrs={"id": "agent-setup"})
    with pytest.raises(ElementNotFound):
        assert_element(body, "details", attrs={"id": "agent-setup-disclosure"})

    # Every registered agent gets a tile carrying its capability.
    for agent_id, capability in (
        ("claude-code", "commands"),
        ("codex", "commands"),
        ("cursor", "commands"),
        ("gemini-cli", "commands"),
        ("opencode", "commands"),
        ("vscode-copilot", "commands"),
        ("claude-desktop", "connector"),
        ("claude-ai", "connector"),
        ("chatgpt", "connector"),
        ("other", "commands"),
    ):
        attrs = assert_element(body, "button", attrs={"data-agent-id": agent_id})
        assert attrs.get("data-capability") == capability, agent_id

    # Default selection is claude-code.
    assert_element(
        body,
        "button",
        class_="agent-tile is-selected",
        attrs={"data-agent-id": "claude-code", "aria-pressed": "true"},
    )

    # The old 5-step guide is still there, now collapsed under a disclosure.
    assert_element(body, "details", class_="manual-setup-disclosure")
    assert_element(body, "div", class_="install-hero")


def test_home_not_onboarded_renders_the_llms_txt_prompt_line(seeded_app):
    resp = _home(seeded_app, seeded_app["analyst_token"])
    body = resp.text

    # Default AGNES_INSTANCE_BRAND is "Agnes" — see app.instance_config.get_instance_brand.
    assert "Set up Agnes from" in body
    assert "/llms.txt" in body
    assert "My single-use setup code is" in body
    assert 'id="agentFolder"' in body  # editable workspace folder feeds the prompt
    # The masked placeholder — the real code is fetched lazily, never
    # server-rendered.
    assert "•" * 12 in body


def test_home_not_onboarded_shows_waiting_state_not_examples(seeded_app):
    resp = _home(seeded_app, seeded_app["analyst_token"])
    body = resp.text
    assert "Waiting for your agent" in body
    assert 'id="agentTryItOutWaiting"' in body


def test_home_not_onboarded_shows_connector_url_and_link(seeded_app):
    resp = _home(seeded_app, seeded_app["analyst_token"])
    body = resp.text
    assert "/api/mcp/http" in body
    assert 'href="/how-it-works#connect"' in body


def test_home_onboarded_gets_agent_setup_collapsed_not_primary(seeded_app):
    """An onboarded user still gets the picker (useful for a second
    machine or a different agent), but collapsed — never primary."""
    from src.db import close_system_db, get_system_db

    conn = get_system_db()
    try:
        conn.execute("UPDATE users SET onboarded = TRUE WHERE id = ?", ["analyst1"])
    finally:
        conn.close()
        close_system_db()

    resp = _home(seeded_app, seeded_app["analyst_token"])
    assert resp.status_code == 200
    body = resp.text

    attrs = assert_element(body, "details", attrs={"id": "agent-setup-disclosure"})
    assert "open" not in attrs, "the collapsed picker must not default to open for onboarded users"

    # Still exactly one agent-setup card, nested inside that <details>.
    assert_element(body, "div", attrs={"id": "agent-setup"})

    # The onboarded page never gets the old install-hero / manual-setup
    # disclosure back — that stays not-onboarded-only.
    with pytest.raises(ElementNotFound):
        assert_element(body, "div", class_="install-hero")
    assert "Manual setup (step-by-step)" not in body


def test_home_onboarded_try_it_out_shows_example_prompts(seeded_app):
    """Context contains example prompts: with an empty catalog they fall
    back to the generic examples build_example_prompts always includes."""
    from src.db import close_system_db, get_system_db

    conn = get_system_db()
    try:
        conn.execute("UPDATE users SET onboarded = TRUE WHERE id = ?", ["analyst1"])
    finally:
        conn.close()
        close_system_db()

    resp = _home(seeded_app, seeded_app["analyst_token"])
    body = resp.text

    assert "Use Agnes to list which tables I have access to" in body
    assert 'id="agentTryItOutWaiting"' not in body


# ── Live completion, pre-step, one default folder ─────────────────────────


def _mark_analyst_onboarded():
    """Flip analyst1.onboarded the same way test_home_onboarded_gets_agent_setup_
    collapsed_not_primary does — seeded_app has no dedicated onboarded token."""
    from src.db import close_system_db, get_system_db

    conn = get_system_db()
    try:
        conn.execute("UPDATE users SET onboarded = TRUE WHERE id = ?", ["analyst1"])
    finally:
        conn.close()
        close_system_db()


def test_home_not_onboarded_polls_onboarding_status(seeded_app):
    """The not-onboarded page carries the poller that switches the view when
    `agnes onboard` flips the flag — no reload by the person."""
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert 'data-onboarded="false"' in body
    assert "/api/me/onboarding-status" in body
    assert "installed=1" in body
    assert "This page switches to the installed view on its own" in body


def test_home_onboarded_card_is_marked_onboarded(seeded_app):
    _mark_analyst_onboarded()
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert 'data-onboarded="true"' in body


def test_home_prestep_offers_install_and_connector_routes(seeded_app):
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert_element(body, "details", attrs={"id": "agentPrestep"})
    assert "Don't have an AI agent yet?" in body
    # the shared Claude Code installer partial, with the pre-step's id prefix
    assert 'id="prestep-cmd-claude-unix"' in body
    assert "curl -fsSL https://claude.ai/install.sh | bash" in body
    # the no-install route selects a connector tile
    for agent_id in ("claude-desktop", "claude-ai", "chatgpt"):
        assert f'data-select-agent="{agent_id}"' in body


def test_home_manual_guide_reuses_the_installer_partial(seeded_app):
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert 'id="install-cmd-claude-unix"' in body  # legacy step 1, same partial, default prefix
    assert body.count("https://claude.ai/install.sh | bash") == 2  # pre-step + step 1, nothing else


@pytest.mark.xfail(
    reason=(
        "Every ~/Desktop path this task (Task 3) owns is fixed. One survivor is "
        "the manual-guide preview's agnes-onboard prompt text, sourced from "
        "app/web/setup_instructions.py::_onboard_lines — that file belongs to the "
        "sibling plan task (Task 4: admin llms.txt preview), built in parallel in "
        "a different worktree. Remove this marker once that task lands the same "
        "~/Desktop -> ~/<workspace_dir> fix at line ~551."
    ),
    strict=False,
)
def test_home_has_one_default_folder(seeded_app):
    body = _home(seeded_app, seeded_app["analyst_token"]).text
    assert "~/Desktop/" not in body
    assert "\\Desktop\\" not in body
    assert "/Users/yourname/Desktop" not in body
