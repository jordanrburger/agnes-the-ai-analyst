"""The sanitizer for a model-proposed agent patch is the trust boundary."""

from __future__ import annotations

import pytest

from app.api.agent_patch import sanitize_agent_patch


class TestSanitizerIsTheTrustBoundary:
    def test_unknown_fields_are_dropped(self):
        patch = sanitize_agent_patch(
            {"name": "Fine", "status": "ready", "is_default": True, "tables_mode": "all"},
            knowledge_ids=set(),
            plugin_ids=set(),
        )
        assert patch == {"name": "Fine"}

    def test_knowledge_ids_outside_the_candidate_set_are_dropped(self):
        patch = sanitize_agent_patch(
            {"knowledge": ["pkg-real", "pkg-invented"]},
            knowledge_ids={"pkg-real"},
            plugin_ids=set(),
        )
        assert patch["knowledge"] == ["pkg-real"]

    def test_a_plugin_the_owner_was_not_offered_is_dropped(self):
        patch = sanitize_agent_patch(
            {"plugins": ["allowed", "sneaked"]},
            knowledge_ids=set(),
            plugin_ids={"allowed"},
        )
        assert patch["plugins"] == ["allowed"]

    def test_an_invented_tone_is_dropped_not_written(self):
        assert sanitize_agent_patch({"tone": "sarcastic"}, knowledge_ids=set(), plugin_ids=set()) == {}
        assert sanitize_agent_patch({"tone": "formal"}, knowledge_ids=set(), plugin_ids=set()) == {"tone": "formal"}

    def test_web_chat_cannot_be_switched_off(self):
        """Preview runs on web chat; an assistant turning it off would break
        the owner's only way to try the agent from this page."""
        patch = sanitize_agent_patch(
            {"surfaces": {"web": False, "slack": True}},
            knowledge_ids=set(),
            plugin_ids=set(),
        )
        assert patch["surfaces"]["web"] is True
        assert patch["surfaces"]["slack"] is True

    def test_a_non_dict_patch_is_survivable(self):
        assert sanitize_agent_patch("drop tables", knowledge_ids=set(), plugin_ids=set()) == {}
        assert sanitize_agent_patch(None, knowledge_ids=set(), plugin_ids=set()) == {}

    def test_an_overlong_name_is_refused_by_the_column_contract(self):
        """Refused, never truncated.

        These limits used to ride on the retired `AgentUpdate` request model as
        pydantic max_lengths. v1's `UpdateAgentRequest` leaves every string
        unbounded, so the sanitizer enforces them itself — which is the right
        home anyway, since this function is the trust boundary. Storing
        something other than what the conversation agreed would be worse than
        an error, so it raises rather than trimming.
        """
        from fastapi import HTTPException

        with pytest.raises(HTTPException) as exc:
            sanitize_agent_patch({"name": "x" * 500}, knowledge_ids=set(), plugin_ids=set())
        assert exc.value.status_code == 422
        assert exc.value.detail["field"] == "name"


class TestAPartialSurfacesPatchDoesNotSwitchTheOthersOff:
    """`surfaces` is one opaque JSON column and both writers replace it whole.

    `update_agent` `json.dumps`es whatever the patch holds, and the page does
    `a[k] = patch[k]` into its working copy before Save sends it. Meanwhile the
    prompt asks the model for "only the fields you are changing this turn", and
    the schema lets it answer `{"surfaces": {"mcp": true}}` — the honest answer
    for a turn about one surface. Read literally, that turns Slack and Telegram
    OFF as a side effect of turning MCP on, and the reply says only that MCP was
    enabled.

    Fixed at the sanitizer because it is the one place both writers pass
    through: the patch it returns always carries the complete map, so the
    server-applied path and the page's own merge are both correct.

    Found by a review bot on PR #1679.
    """

    def test_the_surfaces_the_patch_is_silent_about_survive(self):
        patch = sanitize_agent_patch(
            {"surfaces": {"mcp": True}},
            knowledge_ids=set(),
            plugin_ids=set(),
            current_surfaces={"web": True, "slack": True, "telegram": True, "cli": False, "mcp": False},
        )
        assert patch["surfaces"] == {
            "web": True,
            "slack": True,
            "telegram": True,
            "cli": False,
            "mcp": True,
        }

    def test_the_patch_still_wins_where_it_speaks(self):
        """Merging must not become "never turns anything off" — an owner who
        asks for Slack to be switched off has to get that."""
        patch = sanitize_agent_patch(
            {"surfaces": {"slack": False}},
            knowledge_ids=set(),
            plugin_ids=set(),
            current_surfaces={"web": True, "slack": True},
        )
        assert patch["surfaces"]["slack"] is False

    def test_web_stays_on_even_when_the_stored_row_had_it_off(self):
        patch = sanitize_agent_patch(
            {"surfaces": {"slack": True}},
            knowledge_ids=set(),
            plugin_ids=set(),
            current_surfaces={"web": False},
        )
        assert patch["surfaces"]["web"] is True

    def test_a_stored_surface_the_product_no_longer_has_is_not_carried_forward(self):
        """The merge base is stored JSON, so it is as untrusted as the model's
        half — an unknown key must not ride back in through it."""
        patch = sanitize_agent_patch(
            {"surfaces": {"mcp": True}},
            knowledge_ids=set(),
            plugin_ids=set(),
            current_surfaces={"web": True, "carrier_pigeon": True},
        )
        assert "carrier_pigeon" not in patch["surfaces"]
