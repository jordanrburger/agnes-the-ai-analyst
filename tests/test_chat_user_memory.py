from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.chat.user_memory as um
from app.api.agent_memory import ORGANIZATION_CORRECTION_HINT


def test_a_switch_that_cannot_be_read_means_unavailable(monkeypatch):
    from app import switches

    def boom(name):
        raise RuntimeError("overlay unreadable")

    monkeypatch.setattr(switches, "switch_value", boom)
    assert um.chat_user_memory_available() is False


@pytest.fixture
def chat(monkeypatch):
    state = SimpleNamespace(
        available=True,
        claims={"sub": "u1", "chat_session_id": "s1", "scope": "mcp-oauth", "typ": "session"},
        session=SimpleNamespace(id="s1", agent_id="a1", memory_off=False, profile=None),
        agent={
            "id": "a1",
            "owner_user_id": "u1",
            "is_default": True,
            "deleted_at": None,
            "memory_write_mode": "propose",
        },
        written=[],
        audited=[],
        may_chat=True,
    )

    def write(**kw):
        state.written.append(kw)
        return {"id": "m-new", "status": "pending", "replaces": kw.get("replaces")}

    monkeypatch.setattr(um, "chat_user_memory_available", lambda: state.available)
    monkeypatch.setattr(um, "_token_claims", lambda authorization: state.claims)
    monkeypatch.setattr(um, "_session", lambda session_id: state.session if session_id == "s1" else None)
    monkeypatch.setattr(um, "_agent", lambda agent_id: state.agent if agent_id == "a1" else None)
    monkeypatch.setattr(um, "_may_chat", lambda user_id: state.may_chat)
    monkeypatch.setattr(um, "_write", write)
    monkeypatch.setattr(um, "organization_capture_available", lambda: False)
    monkeypatch.setattr(um, "_audit_refusal", lambda code, claims: state.audited.append((code, claims)))
    monkeypatch.setattr(um, "personal_mode", lambda user_id: state.agent["memory_write_mode"])
    return state


def test_remember_writes_into_the_calling_sessions_notebook(chat):
    out = um.remember_from_chat("Bearer t", content="Report volumes in hectolitres.")
    assert out == {
        "ok": True,
        "id": "m-new",
        "status": "pending",
        "replaces": None,
        "scope": "personal",
        "can_suggest": False,
        "agent_id": "a1",
        "message": um._OUTCOME_MESSAGES["pending"],
    }
    written = chat.written[0]
    assert (written["user_id"], written["session_id"], written["agent"]["id"]) == ("u1", "s1", "a1")
    assert (written["origin"], written["reason"], written["replaces"]) == ("stated", None, None)
    assert chat.audited == []


def test_a_pending_note_is_reported_as_a_proposal_the_user_decides(chat):
    message = um.remember_from_chat("Bearer t", content="Report volumes in hectolitres.")["message"]
    assert message.startswith("Proposed.")
    assert "nothing is saved until they approve" in message


def test_an_active_note_is_reported_as_saved_without_approval(chat, monkeypatch):
    monkeypatch.setattr(um, "_write", lambda **kw: {"id": "m-new", "status": "active", "replaces": None, "flags": []})
    out = um.remember_from_chat("Bearer t", content="Report volumes in hectolitres.")
    assert out["status"] == "active"
    assert out["message"].startswith("Saved.")
    assert "propos" not in out["message"].lower()
    assert "no approval is needed" in out["message"]


def test_remember_returns_the_flags_the_write_reports(chat, monkeypatch):
    flags = [{"kind": "slash_command"}]
    monkeypatch.setattr(
        um, "_write", lambda **kw: {"id": "m-new", "status": "pending", "replaces": None, "flags": flags}
    )
    out = um.remember_from_chat("Bearer t", content="Next step is to type /exit and rerun in /config")
    assert out["ok"] is True and out["flags"] == flags


def _real_write(monkeypatch, *, capture_on=True, stored=None, audited=None):
    import app.api.agent_memory as am

    stored = stored if stored is not None else []
    audited = audited if audited is not None else []

    class Notes:
        def get(self, _id, *, reader):
            return None

        def count_recent(self, *, reader, since):
            return 0

        def count_pending(self, *, reader):
            return 0

        def create(self, **kw):
            stored.append(("note", kw))

    monkeypatch.setattr(um, "_write", lambda **kw: am.write_memory(cfg=am.ChatConfig(), **kw))
    monkeypatch.setattr(am, "_audit", lambda **kw: audited.append(kw))
    monkeypatch.setattr(am, "memory_notes_repo", lambda: Notes())
    monkeypatch.setattr(am, "use_pg", lambda: True)
    monkeypatch.setattr(am, "read_turn", lambda session_id: None)
    monkeypatch.setattr(am, "organization_capture_available", lambda: capture_on)
    monkeypatch.setattr(am, "memory_signals_repo", lambda: stored.append(("signals", None)))
    monkeypatch.setattr(um, "organization_capture_available", lambda: capture_on)
    return stored, audited


def test_an_organization_call_with_a_line_writes_a_pending_note_and_no_signal(chat, monkeypatch):
    stored, _ = _real_write(monkeypatch)
    chat.agent["memory_write_mode"] = "auto"
    out = um.remember_from_chat("Bearer t", content="Our fiscal year starts in July.", scope="organization")
    assert out["ok"] is True and out["status"] == "pending" and out["scope"] == "organization"
    assert out["can_suggest"] is True
    assert "queued for review" in out["message"]
    assert [kind for kind, _ in stored] == ["note"]
    assert stored[0][1]["status"] == "pending"


def test_under_brain_autopilot_a_fact_for_everyone_goes_to_the_brain_with_no_choice(chat, monkeypatch):
    import app.api.agent_memory as am
    import src.corporate_memory.explicit_capture as ec
    import src.repositories as repos

    erased: list[str] = []
    handed: list[tuple] = []

    class Notes:
        def get(self, _id, *, reader):
            return {"id": _id, "status": "pending"}

        def erase(self, _id, *, reader):
            erased.append(_id)

    def suggest(**kw):
        handed.append((kw["note"]["id"], kw["user_id"], kw["content"]))
        if kw["note"]["id"] == "m-refused":
            raise ec.SuggestRefused(429, "memory_rate_limited")
        return {"id": "sig-1"}

    written = {"id": "m-new", "status": "pending", "replaces": None, "scope": "organization"}
    monkeypatch.setattr(um, "brain_decides_alone", lambda: True)
    monkeypatch.setattr(um, "_write", lambda **kw: dict(written))
    monkeypatch.setattr(um, "log_safe", lambda **kw: None)
    monkeypatch.setattr(repos, "memory_notes_repo", lambda: Notes())
    monkeypatch.setattr(ec, "suggest_memory_note", suggest)
    monkeypatch.setattr(am, "current_memory_config", lambda: None)

    out = um.remember_from_chat("Bearer t", content="Our fiscal year starts in July.", scope="organization")
    assert (out["status"], out["signal_id"]) == ("suggested", "sig-1")
    assert handed == [("m-new", "u1", None)]
    assert out["message"] == um.AUTOPILOT_ORGANIZATION_MESSAGE

    written["id"] = "m-refused"
    refused = um.remember_from_chat("Bearer t", content="Our fiscal year starts in July.", scope="organization")
    assert refused == {"ok": False, "code": "memory_rate_limited"} and erased == ["m-refused"]


def test_a_personal_call_reports_whether_the_line_may_offer_suggest(chat, monkeypatch):
    _real_write(monkeypatch, capture_on=False)
    out = um.remember_from_chat("Bearer t", content="Report volumes in hectolitres.")
    assert out["scope"] == "personal" and out["can_suggest"] is False


def test_remember_for_the_organization_is_refused_while_corporate_memory_is_off(chat, monkeypatch):
    stored, audited = _real_write(monkeypatch, capture_on=False)
    out = um.remember_from_chat("Bearer t", content="Litres.", scope="organization")
    assert (out["ok"], out["code"]) == (False, "organization_scope_unavailable")
    assert stored == []
    assert [row["result"] for row in audited] == ["denied:organization_scope_unavailable"]


def test_an_organization_note_must_be_stated(chat, monkeypatch):
    stored, _ = _real_write(monkeypatch)
    out = um.remember_from_chat(
        "Bearer t", content="Our fiscal year starts in July.", scope="organization", origin="observed", reason="asked"
    )
    assert out == {"ok": False, "code": "invalid_organization_note"}
    assert stored == []


def test_correcting_an_organization_item_is_told_to_suggest_the_fact_without_replaces(chat, monkeypatch):
    stored, _ = _real_write(monkeypatch)
    out = um.remember_from_chat(
        "Bearer t", content="Our fiscal year starts in July.", scope="organization", replaces="mem_1"
    )
    assert out == {"ok": False, "code": "invalid_organization_note", "hint": ORGANIZATION_CORRECTION_HINT}
    assert stored == []


def test_the_organization_tool_call_never_takes_provenance_from_arguments():
    import inspect

    params = set(inspect.signature(um.remember_from_chat).parameters)
    assert not params & {"session_id", "user_id", "thread_id", "turn_id", "capture_id"}


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda s: setattr(s, "available", False), "memory_unavailable"),
        (lambda s: s.claims.pop("chat_session_id"), "not_a_chat_session"),
        (lambda s: s.claims.pop("sub"), "not_a_chat_session"),
        (lambda s: s.claims.update(typ="agent_session"), "not_a_chat_session"),
        (lambda s: s.claims.update(chat_session_id="unknown"), "not_a_chat_session"),
        (lambda s: setattr(s.session, "agent_id", None), "not_your_notebook"),
        (lambda s: s.agent.update(owner_user_id="someone-else"), "not_your_notebook"),
        (lambda s: s.agent.update(is_default=False), "not_your_notebook"),
        (lambda s: s.agent.update(deleted_at="2026-01-01"), "not_your_notebook"),
        (lambda s: setattr(s.session, "profile", "agent-builder"), "not_your_notebook"),
        (lambda s: setattr(s, "may_chat", False), "chat_not_granted"),
        (lambda s: setattr(s.session, "memory_off", True), "memory_off_for_session"),
    ],
)
def test_remember_refuses_and_writes_nothing(chat, mutate, code):
    mutate(chat)
    assert um.remember_from_chat("Bearer t", content="x") == {"ok": False, "code": code}
    assert chat.written == []
    assert [audited_code for audited_code, _claims in chat.audited] == [code]
    assert um.caller_may_remember("Bearer t") is False
    assert len(chat.audited) == 1


def test_a_tool_refusal_audits_the_user_and_session_of_the_token(monkeypatch):
    seen = []
    monkeypatch.setattr(um, "log_safe", lambda **kw: seen.append(kw))
    um._audit_refusal("not_your_notebook", {"sub": "u1", "chat_session_id": "s1"})
    um._audit_refusal("not_a_chat_session", {})

    assert seen[0]["user_id"] == "u1" and seen[0]["action"] == "agent.memory.write"
    assert seen[0]["result"] == "denied:not_your_notebook"
    assert seen[0]["params"] == {"agent_id": None, "session_id": "s1", "surface": "mcp"}
    assert seen[1]["user_id"] == "" and seen[1]["params"]["session_id"] == ""


def test_caller_may_remember_in_the_default_state(chat):
    assert um.caller_may_remember("Bearer t") is True


def test_caller_may_remember_is_false_when_the_agent_notebook_is_off(chat):
    chat.agent["memory_write_mode"] = "off"
    assert um.caller_may_remember("Bearer t") is False


def test_caller_may_remember_is_false_when_the_claims_cannot_be_read(chat, monkeypatch):
    def boom(authorization):
        raise RuntimeError("down")

    monkeypatch.setattr(um, "_token_claims", boom)
    assert um.caller_may_remember("Bearer t") is False


def test_a_refusal_from_the_write_function_passes_its_code_through(chat, monkeypatch):
    from app.api.agent_memory import MemoryWriteRefused

    def refuse(**kw):
        raise MemoryWriteRefused(429, "memory_rate_limited")

    monkeypatch.setattr(um, "_write", refuse)
    assert um.remember_from_chat("Bearer t", content="x") == {"ok": False, "code": "memory_rate_limited"}


def test_an_unverifiable_token_is_not_a_chat_session(chat, monkeypatch):
    monkeypatch.setattr(um, "_token_claims", lambda authorization: {})
    assert um.remember_from_chat("Bearer forged", content="x") == {"ok": False, "code": "not_a_chat_session"}


@pytest.fixture
def real_claims(monkeypatch):
    import app.auth.jwt as jwt_mod
    import app.auth.pat_resolver as resolver_mod

    state = SimpleNamespace(
        claims={"sub": "u1", "chat_session_id": "s1"},
        resolved=({"id": "u1", "email": "a@example.com"}, None),
        verified=[],
        resolve_calls=[],
        verify_error=None,
    )

    def verify(token):
        state.verified.append(token)
        if state.verify_error:
            raise state.verify_error
        return state.claims

    def resolve(conn, token, *args, **kwargs):
        state.resolve_calls.append((conn, token))
        return state.resolved

    monkeypatch.setattr(jwt_mod, "verify_token", verify)
    monkeypatch.setattr(resolver_mod, "resolve_token_to_user", resolve)
    return state


@pytest.mark.parametrize("authorization", ["", "Bearer ", "Bearer    "])
def test_real_claims_are_empty_without_a_token(real_claims, authorization):
    assert um._token_claims(authorization) == {}
    assert real_claims.verified == []


def test_real_claims_are_empty_when_verification_raises(real_claims):
    real_claims.verify_error = RuntimeError("boom")
    assert um._token_claims("Bearer t") == {}


def test_real_claims_are_empty_when_the_user_is_not_resolved(real_claims):
    real_claims.resolved = (None, "user_inactive")
    assert um._token_claims("Bearer t") == {}


def test_real_claims_are_empty_for_a_restricted_principal(real_claims):
    from app.auth.session_principal import AgentPrincipal

    real_claims.resolved = (
        AgentPrincipal(
            session_id="s1",
            agent_id="agent-restricted",
            owner_user_id="u1",
            owner_email="u1@example.com",
            intersection={},
        ),
        None,
    )
    assert um._token_claims("Bearer t") == {}


def test_real_claims_are_empty_when_the_resolved_user_is_not_the_subject(real_claims):
    real_claims.resolved = ({"id": "u2", "email": "b@example.com"}, None)
    assert um._token_claims("Bearer t") == {}


def test_real_claims_are_returned_for_the_matching_user_and_the_prefix_is_stripped(real_claims):
    assert um._token_claims("Bearer tok") == {"sub": "u1", "chat_session_id": "s1"}
    assert real_claims.verified == ["tok"]
    assert real_claims.resolve_calls == [(None, "tok")]


def test_a_token_without_a_chat_session_claim_is_never_resolved(real_claims):
    real_claims.claims = {"sub": "u1"}
    assert um._token_claims("Bearer pat") == {}
    assert real_claims.resolve_calls == []


@pytest.fixture
def active_notes(monkeypatch):
    import src.repositories as repos

    state = SimpleNamespace(rows=[], asked=[])

    class Repo:
        def list_active(self, *, reader):
            state.asked.append(reader)
            return state.rows

    monkeypatch.setattr(repos, "memory_notes_repo", lambda: Repo())
    return state


def test_the_note_count_is_what_fits_the_budget(active_notes):
    from src.corporate_memory.allocation import PERSONAL, RulesBudget, quota

    size = quota(RulesBudget.default(), PERSONAL) * 4 // 2 - 50
    active_notes.rows = [{"id": f"m{i}", "content": "x" * size} for i in range(3)]
    assert len(um._notes_a_new_conversation_would_load("u1")) == 2


def test_every_note_counts_when_all_fit(active_notes):
    active_notes.rows = [{"id": f"m{i}", "content": "short"} for i in range(3)]
    assert len(um._notes_a_new_conversation_would_load("u1")) == 3


def test_the_memories_page_is_visible_only_with_memory_on_and_chat_access(monkeypatch):
    import app.auth.access as access
    import app.chat.user_memory as um_mod

    user = {"id": "u1", "email": "a@example.com"}
    monkeypatch.setattr(um_mod, "chat_user_memory_available", lambda: True)
    monkeypatch.setattr(access, "can_access", lambda user_id, rtype, rid, conn=None: rtype == "chat")
    assert um_mod.user_memory_page_visible(user) is True

    monkeypatch.setattr(access, "can_access", lambda user_id, rtype, rid, conn=None: False)
    assert um_mod.user_memory_page_visible(user) is False

    monkeypatch.setattr(access, "can_access", lambda user_id, rtype, rid, conn=None: True)
    monkeypatch.setattr(um_mod, "chat_user_memory_available", lambda: False)
    assert um_mod.user_memory_page_visible(user) is False
    assert um_mod.user_memory_page_visible(None) is False


def test_the_memories_page_resyncs_groups_like_the_chat_does_and_the_menu_does_not(monkeypatch):
    import app.auth.access as access
    import app.chat.user_memory as um_mod

    user = {"id": "u1", "email": "a@example.com"}
    monkeypatch.setattr(um_mod, "chat_user_memory_available", lambda: True)
    monkeypatch.setattr(access, "can_access", lambda user_id, rtype, rid, conn=None: False)
    monkeypatch.setattr(access, "has_resource_access", lambda u, rtype, rid: True)

    assert um_mod.user_memory_page_visible(user) is True
    assert um_mod.user_memory_page_visible(user, resync=False) is False
