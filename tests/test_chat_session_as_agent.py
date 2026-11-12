"""Running a named agent from web chat (AGT-6).

The headline complaint was "agents can't be used — their tab only configures
them". The runtime was never missing: ``ChatManager.create_session(agent_id=)``
and ``build_profile`` are surface-agnostic and are exactly what
``POST /api/v1/agents/{slug}/sessions`` already used. Web chat was simply never
wired to them, so every browser session ran as the caller's default agent
whatever they had built.

Three things worth pinning beyond "it works":

* **Ownership.** Naming another user's slug must not hand the caller a persona
  assembled from grants that are not theirs. 404, not 403 — a distinct status
  would confirm that someone else's agent exists.
* **The default path is untouched.** No ``agent_slug`` still resolves to the
  caller's default, because every existing session and its attribution depend
  on that.
* **Sharing (C2.3).** An agent shared to a group the caller belongs to
  (``ResourceType.AGENT``) now DOES resolve for web chat — addressed by the
  agent's id, since a slug is only meaningful in its owner's own namespace.
  See ``docs/superpowers/plans/2026-08-26-one-agent-model.md`` §C2.3.
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _chat_granted(seeded_app):
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    group = UserGroupsRepository(conn).create(name="chat-users", description="chat", created_by="test")
    UserGroupMembersRepository(conn).add_member("analyst1", group["id"], source="admin", added_by="test")
    ResourceGrantsRepository(conn).create(
        group_id=group["id"], resource_type="chat", resource_id="chat", assigned_by="test", requirement="required"
    )
    conn.close()

    from app.chat.persistence import ChatRepository
    from tests.test_chat_api import _make_mock_manager

    app = seeded_app["client"].app
    app.state.chat_repo = ChatRepository(get_system_db())
    app.state.chat_manager = _make_mock_manager(app.state.chat_repo)


def _make_agent(seeded_app, token: str, name: str) -> dict:
    resp = seeded_app["client"].post("/api/v1/agents", json={"name": name}, headers=_auth(token))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _open_chat(seeded_app, **body):
    return seeded_app["client"].post("/api/chat/sessions", json=body, headers=_auth(seeded_app["analyst_token"]))


class TestResolverOwnership:
    """``_resolve_agent_id`` direct — the security-relevant half.

    Tested at the function rather than only through the endpoint because chat
    is RBAC-gated and not enabled for every environment, and a skipped test
    proves nothing about who may run whose agent.

    C2.3 (shared-agent runtime) widened this from "owned only" to "owned or
    shared via a ResourceType.AGENT grant" — see
    ``test_a_shared_agents_id_resolves_for_a_grantee`` below for the new
    half; the un-shared cases below are unchanged.
    """

    def test_my_own_slug_resolves_to_my_agent(self, seeded_app):
        from app.api.chat import _resolve_agent_id

        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Mine To Run")
        got = _resolve_agent_id(agent["slug"], {"id": "analyst1", "email": "analyst@example.com"})
        assert got == agent["id"]

    def test_another_users_slug_does_not_resolve(self, seeded_app):
        from fastapi import HTTPException

        from app.api.chat import _resolve_agent_id

        theirs = _make_agent(seeded_app, seeded_app["admin_token"], "Not Yours")
        with pytest.raises(HTTPException) as exc:
            _resolve_agent_id(theirs["slug"], {"id": "analyst1", "email": "a@example.com"})
        assert exc.value.status_code == 404, "a foreign slug resolved, or leaked its existence with a 403"

    def test_a_shared_agents_id_resolves_for_a_grantee(self, seeded_app):
        """A grantee cannot borrow the owner's SLUG (that namespace is the
        owner's alone — see ``test_another_users_slug_does_not_resolve``
        above), but resolves fine by the agent's id once shared to a group
        they belong to."""
        from app.api.chat import _resolve_agent_id
        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.repositories.user_groups import UserGroupsRepository

        theirs = _make_agent(seeded_app, seeded_app["admin_token"], "Shared To Me")

        conn = get_system_db()
        grp = UserGroupsRepository(conn).create(name="chat-shared-agent-grp", created_by="admin1")
        UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="admin", added_by="admin1")
        ResourceGrantsRepository(conn).create(grp["id"], "agent", theirs["id"], assigned_by="admin1")
        conn.close()

        got = _resolve_agent_id(theirs["id"], {"id": "analyst1", "email": "analyst@test.com"})
        assert got == theirs["id"]

    def test_an_unknown_slug_does_not_resolve(self):
        from fastapi import HTTPException

        from app.api.chat import _resolve_agent_id

        with pytest.raises(HTTPException) as exc:
            _resolve_agent_id("no-such-agent", {"id": "analyst1", "email": "a@example.com"})
        assert exc.value.status_code == 404

    def test_no_slug_falls_back_to_the_default_agent(self):
        from app.api.chat import _resolve_agent_id
        from src.repositories import agents_repo

        got = _resolve_agent_id(None, {"id": "analyst1", "email": "a@example.com"})
        assert got == agents_repo().get_or_create_default("analyst1")["id"]


class TestSpawnAsNamedAgent:
    def test_a_session_can_run_as_one_of_my_agents(self, seeded_app):
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Release Writer")
        resp = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
        assert resp.status_code == 201, resp.text

        from src.repositories import chat_session_repo

        row = chat_session_repo().get_session(resp.json()["id"])
        assert row is not None
        assert row.agent_id == agent["id"], (
            "the session was attributed to the default agent, so the persona the caller built is not the one running"
        )

    def test_no_slug_still_uses_the_default_agent(self, seeded_app):
        """The pre-existing path, unchanged — every old session depends on it."""
        resp = _open_chat(seeded_app, surface="web")
        assert resp.status_code == 201, resp.text

        from src.repositories import agents_repo, chat_session_repo

        row = chat_session_repo().get_session(resp.json()["id"])
        default_id = agents_repo().get_or_create_default("analyst1")["id"]
        assert row.agent_id == default_id


class TestOwnership:
    def test_an_unknown_slug_is_refused(self, seeded_app):
        resp = _open_chat(seeded_app, surface="web", agent_slug="no-such-agent")
        assert resp.status_code == 404

    def test_another_users_agent_is_refused(self, seeded_app):
        """Owner-scoped lookup: the admin's agent must not resolve for the
        analyst by SLUG — a slug is only meaningful in its owner's own
        namespace (see ``test_a_shared_agent_is_accepted_by_id`` below for
        the id-shaped, actually-shared case)."""
        theirs = _make_agent(seeded_app, seeded_app["admin_token"], "Admins Agent")
        resp = _open_chat(seeded_app, surface="web", agent_slug=theirs["slug"])
        assert resp.status_code == 404, (
            "a foreign slug resolved — the caller would get a persona built on grants that are not theirs"
        )

    def test_a_shared_agent_is_accepted_by_id(self, seeded_app):
        """C2.3: once shared (a ``ResourceType.AGENT`` grant via a group the
        caller belongs to), a non-owner CAN open a web-chat session against
        the agent — addressed by its id, since its slug lives in the
        owner's namespace."""
        from src.db import get_system_db
        from src.repositories.resource_grants import ResourceGrantsRepository
        from src.repositories.user_group_members import UserGroupMembersRepository
        from src.repositories.user_groups import UserGroupsRepository

        theirs = _make_agent(seeded_app, seeded_app["admin_token"], "Shared Via Chat")

        conn = get_system_db()
        grp = UserGroupsRepository(conn).create(name="chat-shared-agent-e2e-grp", created_by="admin1")
        UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="admin", added_by="admin1")
        ResourceGrantsRepository(conn).create(grp["id"], "agent", theirs["id"], assigned_by="admin1")
        conn.close()

        resp = _open_chat(seeded_app, surface="web", agent_slug=theirs["id"])
        assert resp.status_code == 201, resp.text

        from src.repositories import chat_session_repo

        row = chat_session_repo().get_session(resp.json()["id"])
        assert row.agent_id == theirs["id"]

    def test_a_restricted_principal_is_refused_not_crashed(self):
        """An agent session may not open a chat session — 403, not 500.

        `require_resource_access` hands back a frozen dataclass for a restricted
        principal, so the handler's `user["id"]` raises TypeError and the caller
        used to get a 500. The hazard predates `agent_slug`; that field is what
        gives it teeth, since naming a slug is how one agent would pick up
        another agent's persona. Asserted at the guard rather than end-to-end:
        the route is what has to refuse, whichever principal type arrives.
        """
        from fastapi import HTTPException

        from app.api.chat import _reject_restricted_principal
        from app.auth.session_principal import PRINCIPAL_TYPES

        assert PRINCIPAL_TYPES, "no restricted principal types to guard against"
        for cls in PRINCIPAL_TYPES:
            probe = object.__new__(cls)  # no ctor args — only isinstance matters
            with pytest.raises(HTTPException) as exc:
                _reject_restricted_principal(probe, "start a conversation")
            assert exc.value.status_code == 403

        # And a normal dict caller passes straight through.
        _reject_restricted_principal({"id": "u1", "email": "a@b.c"}, "start a conversation")


class TestTheWiringIsPresent:
    """The page half — a card that cannot be clicked is still unusable."""

    @pytest.fixture(autouse=True)
    def _rail(self, monkeypatch):
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")






class TestEveryChatRouteRefusesARestrictedPrincipal:
    """`require_resource_access` hands back a FROZEN DATACLASS for a restricted
    principal, so any handler that subscripts `user` returns 500 where 403 is
    the answer. Seven routes on this router carry `_reject_restricted_principal`
    for that reason; `GET /sessions` did not, which surfaced while adding the
    `agent_id` projection to it.

    Asserted structurally over the whole router rather than one route at a time:
    the failure mode is a route that FORGETS the guard, and a per-route test can
    only ever pin the routes someone remembered to write one for.
    """

    #: Routes that subscript `user` and do NOT yet carry the guard. These are
    #: NOT blessed — each needs a co-presence decision that this change is the
    #: wrong place to make, because for these three a restricted principal may
    #: have a legitimate meaning and adding the guard blind would break
    #: co-drive rather than harden it:
    #:
    #:   reissue_ticket  — a co-session participant plausibly needs a WS ticket
    #:                     to attach to the conversation it is party to.
    #:   list_messages   — likewise for reading the transcript it is party to.
    #:   archive_session — a mutation, so probably SHOULD be guarded, but it is
    #:                     the owner's shelf and the answer depends on the same
    #:                     co-presence model as the two above.
    #:
    #: The set is a RATCHET BASELINE, not an allow-list to grow: it exists so a
    #: NEW route cannot quietly join them. Shrink it, never extend it.
    UNRESOLVED = frozenset({"reissue_ticket", "list_messages", "archive_session"})

    def test_no_new_handler_subscripts_user_without_the_guard(self):
        import inspect

        from app.api import chat as chat_api

        src = inspect.getsource(chat_api)
        # Split on handler definitions so each body can be inspected alone.
        bodies = src.split("\n@router.")[1:]
        missing = set()
        for body in bodies:
            if "def " not in body:
                continue
            name = body.split("def ", 1)[-1].split("(", 1)[0]
            guarded = "_reject_restricted_principal(user" in body or "_hide_restricted_principal(user" in body
            if 'user["' in body and not guarded:
                missing.add(name)
        new_gaps = missing - self.UNRESOLVED
        assert not new_gaps, (
            "these chat handlers subscript `user` without refusing a restricted "
            f"principal first, so they 500 instead of 403: {sorted(new_gaps)}"
        )
        # And the baseline must shrink, not rot: a name that no longer has the
        # gap has to leave the set, or the set stops describing anything.
        assert self.UNRESOLVED <= missing, (
            f"UNRESOLVED names a handler that now carries the guard — remove it: {sorted(self.UNRESOLVED - missing)}"
        )


class TestTheSessionSaysWhichAgentItRunsAs:
    """``agent_id`` on the wire.

    The column has existed since v101 and both backends already round-trip it
    into ``ChatSession``; it was simply never projected into a response. That
    omission is what made the composer's agent picker impossible: a client that
    reopens a conversation had no way to learn who it was with, so the control
    could neither label it nor disable itself honestly.
    """

    def test_creating_a_session_reports_its_agent(self, seeded_app):
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Named On The Wire")
        resp = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
        assert resp.status_code == 201, resp.text
        assert resp.json().get("agent_id") == agent["id"]

    def test_the_default_path_reports_the_default_agent(self, seeded_app):
        """Never null: an unnamed web session is attributed to the default
        agent, so a client tells "named" from "default" by comparing against the
        ``is_default`` row in ``GET /api/v1/agents`` — not by null-checking here."""
        resp = _open_chat(seeded_app, surface="web")
        assert resp.status_code == 201, resp.text

        from src.repositories import agents_repo

        assert resp.json().get("agent_id") == agents_repo().get_or_create_default("analyst1")["id"]

    def test_listing_sessions_reports_each_agent(self, seeded_app):
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Listed On The Wire")
        created = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
        assert created.status_code == 201, created.text

        listed = seeded_app["client"].get("/api/chat/sessions", headers=_auth(seeded_app["analyst_token"]))
        assert listed.status_code == 200, listed.text
        row = next((s for s in listed.json() if s["id"] == created.json()["id"]), None)
        assert row is not None, "the just-created session is missing from the list"
        assert row.get("agent_id") == agent["id"], (
            "the sidebar cannot tell which agent a conversation is with, so reopening it "
            "cannot restore the picker's label"
        )




class TestTheSessionListSaysWhoAnswered:
    """The agent's NAME on the wire, not just its id.

    `agent_id` alone forced every renderer to fetch `/api/v1/agents` and join
    it itself. `rail_history.js` — which draws this same list on every page
    except /chat — never did, so the rail could not name an agent at all; and
    the join is wrong even where it happens, because that endpoint filters
    soft-deleted agents out.

    See `app.chat.agent_display` for the resolution these three fields are a
    projection of.
    """

    def test_a_named_agent_is_named(self, seeded_app):
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Delivery Health")
        created = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
        assert created.status_code == 201, created.text

        row = _listed_row(seeded_app, created.json()["id"])
        assert row["agent_name"] == "Delivery Health"
        assert row["agent_is_default"] is False
        assert row["agent_deleted"] is False

    def test_the_default_agent_says_so(self, seeded_app):
        """The seeded default row is literally named "Default", so the flag —
        not the name — is what a client keys the instance's own brand on."""
        created = _open_chat(seeded_app, surface="web")
        assert created.status_code == 201, created.text

        row = _listed_row(seeded_app, created.json()["id"])
        assert row["agent_is_default"] is True

    def test_a_deleted_agent_keeps_its_name(self, seeded_app):
        """The bug this fixes: agents are SOFT-deleted, so the name survives —
        but resolving through the live-agents list dropped it, and `/chats`
        then relabelled the conversation as the DEFAULT agent's. That is a
        false claim about who answered, built out of information we still hold.
        """
        agent = _make_agent(seeded_app, seeded_app["analyst_token"], "Revenue QA")
        created = _open_chat(seeded_app, surface="web", agent_slug=agent["slug"])
        assert created.status_code == 201, created.text

        gone = seeded_app["client"].delete(f"/api/v1/agents/{agent['id']}", headers=_auth(seeded_app["analyst_token"]))
        assert gone.status_code == 204, gone.text

        row = _listed_row(seeded_app, created.json()["id"])
        assert row["agent_name"] == "Revenue QA", (
            "a deleted agent's conversations lost the name the database still holds"
        )
        assert row["agent_deleted"] is True
        assert row["agent_is_default"] is False, "a deleted agent must not fall back to reading as the default agent"
        # The desktop client's label on the SAME row must agree: two fields on
        # one row disagreeing about who answered is the bug in another coat.
        assert row["agent_label"] == "Revenue QA", "agent_label relabelled a deleted agent's conversation"

    def test_a_session_with_no_agent_claims_nothing(self, seeded_app):
        """Sessions predating the column, and a /skills Preview's scratch
        identity, both resolve to no name — the honest answer, and the one
        every renderer already has to handle."""
        from app.chat.agent_display import resolve_agent_display

        assert resolve_agent_display("analyst1", [None]) == {}
        assert resolve_agent_display("analyst1", ["no-such-agent"]) == {}


def _listed_row(seeded_app, session_id: str) -> dict:
    listed = seeded_app["client"].get("/api/chat/sessions", headers=_auth(seeded_app["analyst_token"]))
    assert listed.status_code == 200, listed.text
    row = next((s for s in listed.json() if s["id"] == session_id), None)
    assert row is not None, "the just-created session is missing from the list"
    return row




