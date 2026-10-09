from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.chat.user_memory as um


@pytest.mark.parametrize(
    ("switch", "postgres", "profiles", "expected"),
    [
        (True, True, True, True),
        (False, True, True, False),
        (True, False, True, False),
        (True, True, False, False),
    ],
)
def test_available_needs_the_switch_postgres_and_agent_profiles(monkeypatch, switch, postgres, profiles, expected):
    from app import instance_config, switches
    from src import repositories

    def switch_value(name):
        if name != "chat_user_memory":
            raise KeyError(name)
        return switch

    monkeypatch.setattr(switches, "switch_value", switch_value)
    monkeypatch.setattr(repositories, "use_pg", lambda: postgres)
    monkeypatch.setattr(instance_config, "get_agent_profiles_enabled", lambda: profiles)

    assert um.chat_user_memory_available() is expected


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
        session=SimpleNamespace(id="s1", agent_id="a1", is_co_session=False, memory_off=False, profile=None),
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


def test_remember_passes_an_observed_note_and_its_replacement_through(chat):
    um.remember_from_chat("Bearer t", content="Litres.", origin="observed", reason="asked three times", replaces="m1")
    written = chat.written[0]
    assert (written["origin"], written["reason"], written["replaces"]) == ("observed", "asked three times", "m1")


def test_remember_returns_the_flags_the_write_reports(chat, monkeypatch):
    flags = [{"kind": "slash_command"}]
    monkeypatch.setattr(um, "_write", lambda **kw: {"id": "m-new", "status": "pending", "replaces": None, "flags": flags})
    out = um.remember_from_chat("Bearer t", content="Next step is to type /exit and rerun in /config")
    assert out["ok"] is True and out["flags"] == flags


def test_remember_passes_the_scope_through(chat):
    um.remember_from_chat("Bearer t", content="Litres.", scope="personal")
    assert chat.written[0]["scope"] == "personal"


def _real_write(monkeypatch, *, capture_on=True, stored=None, audited=None):
    import app.api.agent_memory as am

    stored = stored if stored is not None else []
    audited = audited if audited is not None else []

    class Notes:
        def get(self, _id):
            return None

        def count_recent(self, *_a):
            return 0

        def count_pending(self, *_a):
            return 0

        def create(self, **kw):
            stored.append(("note", kw))

    monkeypatch.setattr(um, "_write", lambda **kw: am.write_memory(cfg=am.ChatConfig(), **kw))
    monkeypatch.setattr(am, "_audit", lambda **kw: audited.append(kw))
    monkeypatch.setattr(am, "agent_memories_repo", lambda: Notes())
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


def test_a_personal_call_reports_whether_the_line_may_offer_suggest(chat, monkeypatch):
    _real_write(monkeypatch, capture_on=False)
    out = um.remember_from_chat("Bearer t", content="Report volumes in hectolitres.")
    assert out["scope"] == "personal" and out["can_suggest"] is False


def test_remember_for_the_organization_is_refused_while_corporate_memory_is_off(chat, monkeypatch):
    stored, audited = _real_write(monkeypatch, capture_on=False)
    out = um.remember_from_chat("Bearer t", content="Litres.", scope="organization")
    assert out == {"ok": False, "code": "organization_scope_unavailable"}
    assert stored == []
    assert [row["result"] for row in audited] == ["denied:organization_scope_unavailable"]


@pytest.mark.parametrize("extra", [{"origin": "observed", "reason": "asked twice"}, {"replaces": "m1"}])
def test_an_organization_note_must_be_stated_and_new(chat, monkeypatch, extra):
    stored, _ = _real_write(monkeypatch)
    out = um.remember_from_chat("Bearer t", content="Our fiscal year starts in July.", scope="organization", **extra)
    assert out == {"ok": False, "code": "invalid_organization_note"}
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
        (lambda s: setattr(s.session, "is_co_session", True), "not_a_chat_session"),
        (lambda s: setattr(s.session, "agent_id", None), "not_your_notebook"),
        (lambda s: s.agent.update(owner_user_id="someone-else"), "not_your_notebook"),
        (lambda s: s.agent.update(is_default=False), "not_your_notebook"),
        (lambda s: s.agent.update(deleted_at="2026-01-01"), "not_your_notebook"),
        (lambda s: s.claims.update(typ="co_session"), "not_a_chat_session"),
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


def test_an_empty_origin_means_stated(chat):
    um.remember_from_chat("Bearer t", content="x", origin="  ")
    assert chat.written[0]["origin"] == "stated"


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
    from app.auth.session_principal import SessionPrincipal

    real_claims.resolved = (
        SessionPrincipal(session_id="s1", participant_user_ids=[], participant_emails=[], intersection={}),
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


def test_real_claims_are_empty_when_the_resolver_raises(real_claims, monkeypatch):
    import app.auth.pat_resolver as resolver_mod

    def explode(*args, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(resolver_mod, "resolve_token_to_user", explode)
    assert um._token_claims("Bearer t") == {}


def test_a_token_without_a_chat_session_claim_is_never_resolved(real_claims):
    real_claims.claims = {"sub": "u1"}
    assert um._token_claims("Bearer pat") == {}
    assert real_claims.resolve_calls == []


@pytest.fixture
def composer(monkeypatch):
    state = SimpleNamespace(available=True, agents=[], notes=2, raises=False, created=[])

    def default_agent(user_id):
        if state.raises:
            raise RuntimeError("repository down")
        return state.agents[0] if state.agents else None

    monkeypatch.setattr(um, "chat_user_memory_available", lambda: state.available)
    monkeypatch.setattr(um, "_default_agent_of", default_agent)
    monkeypatch.setattr(um, "_notes_a_new_conversation_would_load", lambda agent_id: state.notes)
    return state


def test_composer_is_off_when_the_feature_is_unavailable(composer):
    composer.available = False
    composer.agents = [{"id": "a1", "memory_write_mode": "propose"}]
    assert um.composer_state("u1") == {"on": False, "notes": 0}


def test_composer_counts_the_notes_a_new_conversation_would_load(composer):
    composer.agents = [{"id": "a1", "memory_write_mode": "propose"}]
    assert um.composer_state("u1") == {"on": True, "notes": 2}


def test_composer_is_off_when_the_users_notebook_is_off(composer):
    composer.agents = [{"id": "a1", "memory_write_mode": "off"}]
    assert um.composer_state("u1") == {"on": False, "notes": 0}


def test_composer_is_on_with_no_notes_for_a_user_without_a_default_agent(composer):
    assert um.composer_state("u1") == {"on": True, "notes": 0}


def test_composer_is_off_when_the_repository_raises(composer):
    composer.raises = True
    assert um.composer_state("u1") == {"on": False, "notes": 0}


def test_default_agent_lookup_reads_without_creating(monkeypatch):
    import src.repositories as repos

    class Repo:
        def list_for_user(self, owner):
            return [{"id": "x", "is_default": False}, {"id": "d", "is_default": True}]

        def get_or_create_default(self, owner):
            raise AssertionError("a page read must not create the default agent")

    monkeypatch.setattr(repos, "agents_repo", lambda: Repo())
    assert um._default_agent_of("u1")["id"] == "d"


@pytest.fixture
def active_notes(monkeypatch):
    import src.repositories as repos

    state = SimpleNamespace(rows=[], asked=[])

    class Repo:
        def list_active(self, agent_id):
            state.asked.append(agent_id)
            return state.rows

    monkeypatch.setattr(repos, "agent_memories_repo", lambda: Repo())
    return state


def test_the_note_count_is_what_fits_the_budget(active_notes):
    from app.chat.agent_profile import _MEMORY_BUDGET_CHARS

    size = _MEMORY_BUDGET_CHARS // 2 - 10
    active_notes.rows = [{"id": f"m{i}", "content": "x" * size} for i in range(3)]
    assert um._notes_a_new_conversation_would_load("a1") == 2


def test_every_note_counts_when_all_fit(active_notes):
    active_notes.rows = [{"id": f"m{i}", "content": "short"} for i in range(3)]
    assert um._notes_a_new_conversation_would_load("a1") == 3


def test_the_count_asks_for_the_right_agents_notes(active_notes):
    um._notes_a_new_conversation_would_load("agent-42")
    assert active_notes.asked == ["agent-42"]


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
