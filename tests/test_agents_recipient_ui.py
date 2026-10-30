"""Recipient side of agent sharing on /agents (TEAG-292 PR 2).

What a recipient is told about an agent's reach, assembled server-side by
`app.services.agent_recipient_reach`; the React head renders it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = (ROOT / "app" / "user_docs" / "agents.md").read_text(encoding="utf-8")


def test_user_docs_describe_what_recipients_see():
    assert "Shared with you" in DOCS and "About" in DOCS and "Draft · may still change" in DOCS


def test_reach_marks_a_failed_resolution_unavailable(monkeypatch):
    from app.services import agent_recipient_reach as reach

    def boom(*args, **kwargs):
        raise RuntimeError("preview down")

    monkeypatch.setattr(reach.preview_svc, "build_share_preview", boom)
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: type("U", (), {"get_info_by_ids": lambda self, ids: {}})()
    )
    out = reach.build_recipient_reach({"id": "a1", "owner_user_id": "u1"}, caller_id="u2", caller_is_admin=False)
    assert out["unavailable"] is True and out["areas"] == []


def test_reach_keeps_unresolved_marker_and_owned_collections_visible(monkeypatch):
    from app.services import agent_recipient_reach as reach

    items = [
        {"area": "data", "type": "collection", "id": "c-own", "name": "Mine"},
        {"area": "data", "type": "collection", "id": "c-other", "name": "Other"},
        {"area": "skills", "type": "skill", "id": "s1", "name": "S"},
    ]
    built = {"items": items, "everything_areas": [], "unresolved_areas": ["skills"]}
    monkeypatch.setattr(reach.preview_svc, "build_share_preview", lambda *a, **k: built)
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: type("U", (), {"get_info_by_ids": lambda self, ids: {}})()
    )
    monkeypatch.setattr("app.auth.access.accessible_collection_ids", lambda user, conn=None: frozenset({"c-own"}))
    out = reach.build_recipient_reach({"id": "a1", "owner_user_id": "u1"}, caller_id="u2", caller_is_admin=False)
    by_area = {a["area"]: a for a in out["areas"]}
    assert by_area["skills"]["unresolved"] is True
    assert [i["name"] for i in by_area["data"]["items"]] == ["Mine"]
    assert by_area["data"]["hidden_count"] == 1


def test_reach_counts_attached_data_that_no_longer_exists(monkeypatch):
    from app.services import agent_recipient_reach as reach

    built = {"items": [], "everything_areas": [], "unresolved_areas": []}
    monkeypatch.setattr(reach.preview_svc, "build_share_preview", lambda *a, **k: built)
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: type("U", (), {"get_info_by_ids": lambda self, ids: {}})()
    )
    monkeypatch.setattr(
        "src.repositories.agents_repo",
        lambda: type(
            "A", (), {"get_scope": lambda self, agent_id: [{"item_type": "data_package", "item_id": "p-live"}]}
        )(),
    )
    monkeypatch.setattr(
        "app.api.agents_builder_shared._classify_knowledge",
        lambda ids: [("data_package", i) for i in ids if i == "p-live"],
    )
    agent = {"id": "a1", "owner_user_id": "u1", "knowledge": json.dumps(["p-gone", "p-live"])}
    out = reach.build_recipient_reach(agent, caller_id="u2", caller_is_admin=False)
    assert out["missing"] == 1


def _worded_reach() -> dict:
    from app.services.agent_recipient_reach import acts_as_words, reach_words

    return {
        "areas": [
            {
                "area": "data",
                "open_ended": False,
                "access": "owner",
                "heading": reach_words("owner", "Dana", False),
                "items": [{"name": "Sales pipeline"}],
                "hidden_count": 0,
            },
            {
                "area": "skills",
                "open_ended": True,
                "access": "owner",
                "heading": reach_words("owner", "Dana", True),
                "items": [{"name": "Forecast"}],
                "hidden_count": 0,
            },
            {
                "area": "connections",
                "open_ended": False,
                "access": "owner",
                "heading": reach_words("owner", "Dana", False),
                "items": [
                    {
                        "name": "Keboola",
                        "acts_as_owner": True,
                        "owner_state": "ok",
                        "acts_as_sentence": acts_as_words("Keboola", "Dana"),
                    },
                    {"name": "Jira"},
                ],
                "hidden_count": 0,
            },
        ],
        "acts_as_owner": [{"name": "Keboola"}],
    }


def test_reach_words_are_the_shared_sentences():
    from app.services.agent_recipient_reach import acts_as_words, reach_words

    assert reach_words("owner", "Dana", False) == "your access, within what Dana attached"
    assert reach_words("owner", "Dana", True) == "anything you and Dana can both reach"
    assert reach_words("viewer", "Dana", False) == "sign in as you"
    assert reach_words("owner", "Thomas", True) == "anything you and Thomas can both reach"
    assert acts_as_words("Keboola", "Dana") == (
        "Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account."
    )


def test_reach_words_match_the_shared_fixture():
    from app.services.agent_recipient_reach import REACH_TEMPLATES

    shared = ROOT / "web/src/features/agents-list/reachWords.json"
    assert REACH_TEMPLATES == json.loads(shared.read_text(encoding="utf-8"))


def test_acts_as_words_say_when_the_owners_side_is_broken():
    from app.services.agent_recipient_reach import acts_as_words

    expected = "Keboola isn’t connected on Dana’s side, so runs that need it fail."
    assert acts_as_words("Keboola", "Dana", "expired") == expected
    assert acts_as_words("Keboola", "Dana", "not_connected") == expected


def test_acts_as_words_name_the_connection_the_way_its_chip_does():
    from app.services.agent_recipient_reach import acts_as_words

    assert acts_as_words("keboola-prod", "Dana").startswith("Keboola prod uses Dana’s account")
    assert acts_as_words("crm-api", "Dana", "expired").startswith("CRM API isn’t connected")
    assert acts_as_words("Keboola", "Dana").startswith("Keboola uses")


def _reach_with_owner_connection(monkeypatch, owner_states):
    from app.services import agent_recipient_reach as reach

    items = [
        {"area": "connections", "type": "connection", "id": "kbc", "name": "Keboola", "acts_as_owner": True},
        {"area": "connections", "type": "connection", "id": "jira", "name": "Jira"},
    ]
    built = {"items": items, "everything_areas": [], "unresolved_areas": []}
    monkeypatch.setattr(reach.preview_svc, "build_share_preview", lambda *a, **k: built)
    users = type(
        "U",
        (),
        {
            "get_info_by_ids": lambda self, ids: {"u1": {"name": "Dana Novak"}},
            "get_by_id": lambda self, uid: {"id": uid} if uid == "u1" else None,
        },
    )()
    monkeypatch.setattr("src.repositories.users_repo", lambda: users)
    monkeypatch.setattr("app.api.mcp_policy.visible_mcp_source_ids", lambda caller, ids: frozenset(ids))
    monkeypatch.setattr(reach, "_openable_sources", lambda viewer: frozenset())

    def states(user):
        if user.get("id") != "u1":
            return {"jira": "connected"}
        if isinstance(owner_states, Exception):
            raise owner_states
        return owner_states

    monkeypatch.setattr("app.services.per_user_connections.connection_state_by_source", states)
    out = reach.build_recipient_reach(
        {"id": "a1", "owner_user_id": "u1"}, caller_id="u2", caller_is_admin=False, viewer={"id": "u2"}
    )
    return {i["name"]: i for i in out["areas"][0]["items"]}


@pytest.mark.parametrize(
    ("owner_states", "state", "sentence"),
    [
        (
            {"kbc": "connected"},
            "ok",
            "Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account.",
        ),
        ({"kbc": "expired"}, "expired", "Keboola isn’t connected on Dana’s side, so runs that need it fail."),
        (
            {"kbc": "sign_in_needed"},
            "not_connected",
            "Keboola isn’t connected on Dana’s side, so runs that need it fail.",
        ),
        ({}, "not_connected", "Keboola isn’t connected on Dana’s side, so runs that need it fail."),
    ],
)
def test_acts_as_items_carry_the_owners_connection_state(monkeypatch, owner_states, state, sentence):
    items = _reach_with_owner_connection(monkeypatch, owner_states)
    assert items["Keboola"]["owner_state"] == state
    assert items["Keboola"]["acts_as_sentence"] == sentence
    assert "owner_state" not in items["Jira"] and "acts_as_sentence" not in items["Jira"]


def test_an_unreadable_owner_connection_reads_as_the_plain_acts_as_sentence(monkeypatch):
    items = _reach_with_owner_connection(monkeypatch, RuntimeError("connections store down"))
    assert "owner_state" not in items["Keboola"]
    assert items["Keboola"]["acts_as_sentence"] == (
        "Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account."
    )
