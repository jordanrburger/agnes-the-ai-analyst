from datetime import UTC, datetime

import pytest

from app.auth import session_sensitivity as visibility
from src.session_sensitivity.events import SessionEvent
from src.session_sensitivity.policy import SensitivityConfig

RATED = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def _events(*keys):
    return [SessionEvent(key, "user", key, None, f"sha-{key}") for key in keys]


def _row(decision="normal", checked=(), **extra):
    return {
        "source": "analyst",
        "thread_id": "s1",
        "user_id": "owner",
        "decision": decision,
        "status": "ok",
        "error_mark": False,
        "rated_at": RATED,
        "override_decision": None,
        "owner_restricted": False,
        "checked": [[key, f"sha-{key}"] for key in checked],
        **extra,
    }


@pytest.fixture
def world(monkeypatch):
    state = {
        "row": None,
        "events": [],
        "reaches": False,
        "config": SensitivityConfig(),
        "audit": [],
        "readers": {},
    }

    class Repo:
        def get(self, source, thread_id):
            return state["row"]

        def rows_for_threads(self, source, thread_ids):
            return {thread_id: state["row"] for thread_id in thread_ids if state["row"] is not None}

        def chat_readers(self, chat_ids, user_id, email):
            return {chat_id: "participant" for chat_id in chat_ids if state["readers"].get(chat_id) == user_id}

    monkeypatch.setattr(visibility, "session_classification_repo", lambda: Repo())
    monkeypatch.setattr(visibility, "session_events", lambda thread_id, owner: (state["events"], []))
    monkeypatch.setattr(visibility, "has_store_session", lambda thread_id, owner: False)
    monkeypatch.setattr(visibility, "actor_reaches_restricted", lambda actor, conn=None: state["reaches"])
    monkeypatch.setattr("app.instance_config.get_session_sensitivity_config", lambda: state["config"])
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kwargs: state["audit"].append(kwargs))
    return state


def _kind(actor_id, via=None):
    return visibility.visibility({"id": actor_id}, "analyst", "s1", via=via).kind


def test_restricted_session_owner_and_super_admin_only(world):
    world["events"] = _events("a")
    for decision in ("restrict", "erase"):
        world["row"] = _row(decision=decision, checked=("a",))
        world["reaches"] = False
        assert _kind("admin") == "none"
        assert _kind("owner") == "full"
        world["reaches"] = True
        assert _kind("admin", via="admin_sessions") == "full"
    assert [entry["action"] for entry in world["audit"]] == ["session_analysis.restricted_read"] * 2
    assert world["audit"][0]["resource"] == "analyst/s1"
    world["config"] = SensitivityConfig(owner_reads_restricted=False)
    world["reaches"] = False
    assert _kind("owner") == "none"
    world["row"] = _row(decision="normal", checked=("a",), owner_restricted=True)
    assert _kind("admin") == "none"


def test_mode_off_only_owner(world):
    world["events"] = _events("a")
    world["row"] = _row(decision="restrict", checked=("a",))
    world["reaches"] = False
    assert _kind("admin") == "none"
    assert _kind("owner") == "full"
    assert world["audit"] == []


def test_error_mark_super_admin_only(world):
    world["events"] = _events("a")
    world["row"] = _row(decision="normal", checked=("a",), status="error", error_mark=True)
    assert _kind("admin") == "none"
    world["reaches"] = True
    vis = visibility.visibility({"id": "admin"}, "analyst", "s1", via="admin_sessions")
    assert (vis.kind, vis.reason) == ("full", "error")
    assert world["audit"][0]["action"] == "session_analysis.restricted_read"


def test_a_rewritten_event_inside_the_checked_part_hides_it_and_everything_after(world):
    events = _events("a", "b", "c", "d", "e")
    world["row"] = _row(checked=("a", "b", "c", "d"))
    world["events"] = [events[0], SessionEvent("b", "user", "b2", None, "sha-changed"), *events[2:]]
    vis = visibility.visibility({"id": "admin"}, "analyst", "s1")
    assert (vis.kind, vis.through_key) == ("partial", "a")
    current = {event.key: event for event in world["events"]}
    turns = [{"k": key} for key in "abcde"]
    assert visibility.cut_turns(turns, vis, lambda turn: [(turn["k"], current[turn["k"]].sha256)]) == turns[:1]
    world["events"] = [SessionEvent("a", "user", "a2", None, "sha-changed"), *events[1:]]
    assert _kind("admin") == "none"


def test_a_session_without_an_id_is_shown_only_to_its_owner(world):
    world["reaches"] = True
    assert visibility.visibility({"id": "admin"}, "analyst", None, owner_id="owner").kind == "none"
    assert visibility.visibility({"id": "owner"}, "analyst", None, owner_id="owner").kind == "full"


def test_a_chat_participant_follows_owner_reads_restricted(world):
    world["row"] = _row(decision="restrict", checked=("a",), source="chat")
    world["readers"] = {"s1": "member"}
    member = {"id": "member", "email": "member@example.com"}
    assert visibility.visibility(member, "chat", "s1").kind == "full"
    assert visibility.chats_shown_in_full(member, ["s1"]) == {"s1"}
    world["config"] = SensitivityConfig(owner_reads_restricted=False)
    assert visibility.visibility(member, "chat", "s1").kind == "none"
    assert visibility.chats_shown_in_full(member, ["s1"]) == set()
    assert not visibility.reads_as_participant(member, "s1")


def test_a_super_admin_reading_run_text_of_a_held_chat_is_audited(world):
    world["row"] = _row(decision="erase", checked=("a",), source="chat")
    world["reaches"] = True
    assert visibility.chats_shown_in_full({"id": "admin"}, ["s1"], via="agent_runs") == {"s1"}
    assert [(entry["action"], entry["params"]) for entry in world["audit"]] == [
        ("session_analysis.restricted_read", {"via": "agent_runs"})
    ]


def test_view_as_decides_as_the_real_actor(world, monkeypatch):
    from types import SimpleNamespace

    from app.auth import view_as
    from src.source_access import session_audience

    world["events"] = _events("a")
    world["row"] = _row(decision="restrict", checked=("a",))
    ticket = view_as.ViewAsTicket(
        viewer_user_id="admin", viewer_email="admin@example.com", target_user_id="owner", target_email="o@example.com"
    )
    chat = SimpleNamespace(id="s1", private_since=None)
    world["readers"] = {"s1": "owner"}
    assert not session_audience.hidden_under_view_as(chat, {"id": "owner"})
    monkeypatch.setattr(view_as, "active_ticket", lambda: ticket)
    assert _kind("owner") == "none"
    assert visibility.visibility({"id": "owner"}, "analyst", None, owner_id="owner").kind == "none"
    assert session_audience.hidden_under_view_as(chat, {"id": "owner"})
    seen = SimpleNamespace(id="s1", private_since=None, last_message_at=RATED)
    world["row"] = _row(decision="normal", checked=("a",), content_seen_at=RATED)
    assert session_audience.hidden_ids_under_view_as([seen], {"id": "owner"}) == set()
    world["row"] = _row(decision="restrict", checked=("a",), content_seen_at=RATED)
    world["reaches"] = True
    assert session_audience.hidden_ids_under_view_as([seen], {"id": "owner"}) == set()
    assert world["audit"] == []
    assert not session_audience.hidden_under_view_as(seen, {"id": "owner"})
    assert [(entry["action"], entry["params"]) for entry in world["audit"]] == [
        ("session_analysis.restricted_read", {"via": "view_as"})
    ]
