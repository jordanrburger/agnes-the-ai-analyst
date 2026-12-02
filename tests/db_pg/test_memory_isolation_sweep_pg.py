from __future__ import annotations

import inspect
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from fastapi.routing import APIRoute

from src.corporate_memory.scope import MemoryReader
from src.repositories.memory_items_pg import ItemFilter
from tests.helpers.auth import mint_mcp_oauth_token
from tests.test_memory_reader_guard import ERASURE, REPOSITORIES, WRITES, _public_methods

pytestmark = [pytest.mark.pg, pytest.mark.usefixtures("corporate_memory_on")]

SECRET = "zz-private-marker-7f3a"

PREFIXES = (
    "/api/memory",
    "/api/knowledge/search",
    "/api/knowledge/memory-items",
    "/api/knowledge/reports",
    "/api/sync",
    "/api/v1/agents/{agent_id}/memories",
    "/api/me/memory",
    "/api/me/conversations",
    "/api/admin/users/{user_id}/memory",
)

OWNER_READS = {
    ("GET", "/api/v1/agents/{agent_id}/memories"),
    ("GET", "/api/me/memory/notes"),
    ("GET", "/api/knowledge/search"),
    ("GET", "/api/memory/bundle"),
    ("GET", "/api/me/conversations/search"),
}

SHARED = "Every caller of the helper gets this."

NAMED_AGENT = "named-agent"

SINCE = datetime(2000, 1, 1, tzinfo=UTC)

EXEMPT_READS: dict[str, str] = {}


@pytest.fixture
def isolation_world(tmp_path, monkeypatch, pg_engine):
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        improvement_proposals_repo,
        memory_checks_repo,
        memory_item_usage_repo,
        memory_items_repo,
        memory_signals_repo,
        user_groups_repo,
    )
    from tests.db_pg._parity_sweep_util import build_seeded_client

    import app.chat.user_memory as user_memory
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import (
        memory_notes_repo,
        resource_grants_repo,
        user_group_members_repo,
        users_repo,
    )

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)
    monkeypatch.setattr(user_memory, "chat_user_memory_available", lambda: True)
    users_repo().create(id="outsider1", email="outsider@test.com", name="Outsider")
    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP) or user_groups_repo().create(
        SYSTEM_EVERYONE_GROUP, is_system=True
    )
    for user_id in ("analyst1", "outsider1"):
        user_group_members_repo().add_member(user_id, everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent = agents_repo().get_or_create_default("analyst1")
    agents_repo().create(id=NAMED_AGENT, owner_user_id="analyst1", name="Helper", slug="helper")
    notes = memory_notes_repo()
    for note_id, scope, content in (
        ("n_personal", "user:analyst1", f"Personal: {SECRET}."),
        ("n_caller", f"agent:{NAMED_AGENT}/user:analyst1", f"Caller: {SECRET}."),
        ("n_shared", f"agent:{NAMED_AGENT}", SHARED),
    ):
        owner_reader = (
            MemoryReader.notebook_of_user("analyst1")
            if scope.startswith("user:")
            else MemoryReader.notebook_of_agent(NAMED_AGENT)
        )
        notes.create(
            id=note_id,
            scope=scope,
            content=content,
            status="active",
            created_by="analyst1",
            reader=owner_reader,
            source_session_id="t-secret",
        )
    notes.create(
        id="n_repository_secret",
        scope="user:analyst1",
        content=f"Repository: {SECRET}.",
        status="active",
        created_by="analyst1",
        reader=MemoryReader.notebook_of_user("analyst1"),
        source_kind="personal_repo",
        source_ref={
            "path": "knowledge-base/topics/secret.md",
            "commit_sha": "c0ffee",
            "visibility_at_capture": "private",
        },
        private_source=True,
    )
    closed = user_groups_repo().create("Closed group", created_by="admin1")
    statement = f"The analyst keeps {SECRET} private."
    items = memory_items_repo()
    for item_id, scope in (
        ("mi_personal", "user:analyst1"),
        ("mi_agent", f"agent:{agent['id']}/user:analyst1"),
    ):
        items.create_item(
            item_id=item_id,
            title=SECRET,
            statement=statement,
            entities=[],
            scope=scope,
            domain_ids=[],
            provenance="proposal",
            proposal_id=None,
            created_by="admin1",
        )
    items.create_item(
        item_id="mi_closed",
        title="closed",
        statement="A closed group keeps this.",
        entities=[],
        scope=f"group:{closed['id']}",
        domain_ids=[],
        provenance="proposal",
        proposal_id=None,
        created_by="admin1",
    )
    proposal = improvement_proposals_repo().create(
        action="create",
        subject=SECRET,
        payload={"statement": statement, "scope": "user:analyst1", "domain_ids": []},
        created_by="admin1",
    )
    refused = improvement_proposals_repo().create(
        action="create",
        subject=SECRET,
        payload={"statement": statement, "scope": "user:analyst1", "domain_ids": []},
        created_by="admin1",
    )
    with pg_engine.begin() as conn:
        improvement_proposals_repo().mark_decided(
            refused["id"],
            status="rejected",
            decided_by="admin1",
            note=SECRET,
            policy_decision="review",
            payload=refused["payload"],
            directive_findings=[],
            conn=conn,
        )
    signal = {
        "signal_ordinal": 0,
        "user_id": "analyst1",
        "signal_kind": "user_stated_self",
        "subject": SECRET,
        "statement": statement,
        "evidence_quote": "kept private",
        "evidence_turn_ids": [0],
        "audience_hint": "personal",
        "entities": [],
        "pii_findings": [],
        "model": "m",
        "content_hash": "h-secret",
    }
    signals = memory_signals_repo()
    signals.record_personal_signals(
        source="chat",
        thread_id="t-secret",
        conversation_end=datetime.now(UTC),
        prompt_version=5,
        rows=[{**signal, "owner_user_id": "analyst1"}],
    )
    signals.record_agent_signals(
        source="chat",
        thread_id="t-secret",
        conversation_end=datetime.now(UTC),
        prompt_version=5,
        rows=[{**signal, "signal_kind": "user_taught", "audience_hint": "org-wide", "agent_id": agent["id"]}],
    )
    checks = memory_checks_repo()
    check = checks.create_check(
        question=statement, expectations={}, runs_per_check=1, created_by="admin1", item_id="mi_personal"
    )
    evaluation = checks.open_evaluation(
        proposal_id=proposal["id"],
        trigger="proposal",
        runs_per_arm=1,
        margin=0.0,
        leased_by=SECRET,
        lease_seconds=0,
    )
    checks.open_recheck(
        item_id="mi_personal", item_revision=1, runs_per_arm=1, margin=0.0, leased_by=SECRET, lease_seconds=0
    )
    run = checks.ensure_run(
        evaluation_id=evaluation["id"], check_id=check["id"], arm="candidate", role="proposal", overlay=[SECRET]
    )
    checks.add_attempt(
        session_id=f"s-{SECRET}",
        run_id=run["id"],
        evaluation_id=evaluation["id"],
        check_id=check["id"],
        arm="candidate",
        ordinal=0,
        proposal_ids=[proposal["id"]],
    )
    memory_item_usage_repo().record(
        source="chat", thread_id="t-secret", kind="retrieved", refs=[("mi_personal", 1)], user_id=SECRET
    )
    from app.chat.types import Surface
    from src.repositories import chat_message_repo, chat_session_repo

    chat = chat_session_repo().create_session(user_email="analyst@test.com", surface=Surface.WEB, title="Q3 plan")
    chat_message_repo().append_message(
        session_id=chat.id,
        role="user",
        content=f"Note that the analyst keeps {SECRET} private.",
        sender_email="analyst@test.com",
    )
    chat_message_repo().append_message(session_id=chat.id, role="assistant", content="Understood, it stays private.")
    return SimpleNamespace(
        client=client,
        admin={"Authorization": f"Bearer {admin_token}"},
        analyst={"Authorization": f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"},
        outsider={"Authorization": f"Bearer {create_access_token('outsider1', 'outsider@test.com')}"},
        agent_ids=(agent["id"], NAMED_AGENT),
        ids={
            "item_id": "mi_personal",
            "proposal_id": proposal["id"],
            "agent_id": agent["id"],
            "user_id": "analyst1",
            "memory_id": "mi_personal",
            "check_id": check["id"],
            "evaluation_id": evaluation["id"],
        },
        agent=agent,
        proposal=proposal,
        check=check,
        evaluation=evaluation,
        run=run,
    )


def _routes(app):
    return sorted(
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith(PREFIXES)
        for method in route.methods & {"GET"}
    )


def _urls(path, world):
    agent_ids = world.agent_ids if "{agent_id}" in path else (world.ids["agent_id"],)
    for agent_id in agent_ids:
        values = {**world.ids, "agent_id": agent_id}
        yield re.sub(r"\{(\w+)\}", lambda m, values=values: values.get(m.group(1), "missing"), path)


def test_no_memory_route_returns_a_personal_or_agent_scoped_row_to_anyone_but_its_owner(isolation_world, monkeypatch):
    from app.auth import view_as

    world = isolation_world
    client = world.client
    ticket = view_as.ViewAsTicket(
        viewer_user_id="admin1",
        viewer_email="admin@test.com",
        target_user_id="analyst1",
        target_email="analyst@test.com",
    )
    viewers = (
        ("admin", world.admin),
        ("analyst", world.analyst),
        ("outsider", world.outsider),
        ("admin viewing as the analyst", {}),
    )
    admin_cookie = {"access_token": world.admin["Authorization"].removeprefix("Bearer ")}
    reached, owner_saw, governance_saw = set(), set(), False
    knowledge_statuses = []
    for method, path in _routes(client.app):
        for url in _urls(path, world):
            params = (
                {"q": "analyst keeps private"}
                if "search" in path
                else {"include": "personal"}
                if path == "/api/memory/bundle"
                else {}
            )
            for viewer, headers in viewers:
                with monkeypatch.context() as patch:
                    viewing_as = viewer.startswith("admin viewing as")
                    if viewing_as:
                        patch.setattr(view_as, "active_ticket", lambda: ticket)
                    client.cookies.clear()
                    response = client.request(
                        method, url, headers=headers, params=params, cookies=admin_cookie if viewing_as else None
                    )
                    client.cookies.clear()
                reached.add((method, path))
                if path == "/api/knowledge/memory-items" and not viewing_as:
                    knowledge_statuses.append(response.status_code)
                if viewer == "analyst" and (method, path) in OWNER_READS:
                    if SECRET in response.text:
                        owner_saw.add((method, path))
                    continue
                assert SECRET not in response.text, f"{method} {url} returned a personal or agent row to {viewer}"
                if viewer == "admin" and url.endswith(f"/agents/{NAMED_AGENT}/memories"):
                    governance_saw = SHARED in response.text
    assert OWNER_READS <= reached, f"the sweep no longer reaches {sorted(OWNER_READS - reached)}"
    assert owner_saw == OWNER_READS, (
        f"an owner read stopped returning the owner's notes: {sorted(OWNER_READS - owner_saw)}"
    )
    assert governance_saw, "an admin no longer sees an agent's shared notes"
    assert knowledge_statuses == [200, 200, 200], knowledge_statuses


def test_the_owner_finds_their_own_note_labelled_and_a_session_token_gets_no_laptop_copy(isolation_world):
    import sqlalchemy as sa

    from src.corporate_memory.usage import ANALYST_SOURCE
    from src.db_pg import get_engine

    world = isolation_world
    response = world.client.get(
        "/api/knowledge/search",
        headers=world.analyst,
        params={"q": "personal private marker", "client_session_id": "laptop-1"},
    )
    assert response.status_code == 200, response.text
    notes = [hit for hit in response.json()["results"] if hit.get("origin") in ("personal", "agent")]
    assert "n_personal" in {hit["id"] for hit in notes}
    assert {(hit["origin"], hit["origin_label"]) for hit in notes} == {("personal", "your note")}
    assert {hit["id"] for hit in notes} <= {"n_personal", "mi_personal", "n_repository_secret"}
    with get_engine().connect() as conn:
        recorded = conn.execute(
            sa.text("SELECT count(*) FROM memory_item_usage WHERE source = :source AND thread_id = 'laptop-1'"),
            {"source": ANALYST_SOURCE},
        ).scalar()
    assert recorded == 0

    bundle = world.client.get("/api/memory/bundle", headers=world.analyst, params={"include": "personal"}).json()
    assert SECRET in bundle["personal"]["text"] and "n_caller" not in bundle["personal"]["text"]
    assert "Repository:" not in bundle["personal"]["text"]
    assert "personal" not in world.client.get("/api/memory/bundle", headers=world.analyst).json()
    sandbox = mint_mcp_oauth_token("analyst1", "analyst@test.com", chat_session_id="t-secret")
    in_session = world.client.get(
        "/api/memory/bundle", headers={"Authorization": f"Bearer {sandbox}"}, params={"include": "personal"}
    )
    assert in_session.status_code == 200, in_session.text
    assert in_session.json()["personal"] is None

    connector = {"Authorization": f"Bearer {mint_mcp_oauth_token('analyst1', 'analyst@test.com')}"}
    searched = world.client.get("/api/knowledge/search", headers=connector, params={"q": "personal private marker"})
    assert searched.status_code == 200, searched.text
    assert SECRET not in searched.text
    pulled = world.client.get("/api/memory/bundle", headers=connector, params={"include": "personal"})
    assert pulled.status_code == 200, pulled.text
    assert pulled.json()["personal"] is None


def test_an_admin_viewing_as_the_owner_is_refused_their_notes_and_sees_none_in_chat(isolation_world, monkeypatch):
    from app.auth import view_as
    from src.repositories import memory_notes_repo

    world = isolation_world
    memory_notes_repo().create(
        id="n_auto",
        scope="user:analyst1",
        content=f"Auto: {SECRET}.",
        status="active",
        created_by="analyst1",
        reader=MemoryReader.notebook_of_user("analyst1"),
        auto_applied_at=datetime.now(UTC),
    )

    from app.chat.config import ChatConfig

    monkeypatch.setattr(
        world.client.app.state, "chat_config", ChatConfig(enabled=True, provider="kai-agent"), raising=False
    )

    def as_cookie(headers):
        return {"access_token": headers["Authorization"].removeprefix("Bearer ")}

    world.client.cookies.clear()
    own_chat = world.client.get("/api/page-data/chat", cookies=as_cookie(world.analyst))
    assert own_chat.status_code == 200 and SECRET in own_chat.text

    ticket = view_as.ViewAsTicket(
        viewer_user_id="admin1",
        viewer_email="admin@test.com",
        target_user_id="analyst1",
        target_email="analyst@test.com",
    )
    monkeypatch.setattr(view_as, "active_ticket", lambda: ticket)
    admin = as_cookie(world.admin)
    world.client.cookies.clear()
    viewed_chat = world.client.get("/api/page-data/chat", cookies=admin)
    assert viewed_chat.status_code == 200 and SECRET not in viewed_chat.text
    notes = world.client.get("/api/me/memory/notes", cookies=admin)
    assert notes.status_code == 403 and notes.json()["detail"]["code"] == "view_as_not_allowed"
    shared = world.client.get(f"/api/v1/agents/{NAMED_AGENT}/memories", cookies=admin)
    assert shared.status_code == 200 and SHARED in shared.text and SECRET not in shared.text
    world.client.cookies.clear()


def _argument(name, world, conn):
    values = {
        "item_id": "mi_personal",
        "item_ids": ["mi_personal", "mi_agent"],
        "item_moments": [
            ("k1", "mi_personal", datetime.now(UTC) + timedelta(days=1)),
            ("k2", "mi_agent", datetime.now(UTC) + timedelta(days=1)),
        ],
        "proposal_id": world.proposal["id"],
        "proposal_ids": [world.proposal["id"]],
        "decision_ids": ["dec-secret"],
        "source": "chat",
        "thread_id": "t-secret",
        "thread_ids": ["t-secret"],
        "keys": [("chat", "t-secret")],
        "owner_user_id": "analyst1",
        "decided_by": "agnes-autopilot",
        "not_decided_by": "agnes-autopilot",
        "agent_id": world.agent["id"],
        "content_hash": "h-secret",
        "since": SINCE,
        "until": datetime.now(UTC) + timedelta(days=1),
        "now": datetime.now(UTC),
        "conversation_end": datetime.now(UTC),
        "idle_before": datetime.now(UTC) + timedelta(days=1),
        "updated_before": datetime.now(UTC) + timedelta(days=1),
        "before": datetime.now(UTC) + timedelta(days=1),
        "limit": 100,
        "waiting_reason": "budget_exhausted",
        "exclude_reason": "budget_exhausted",
        "no_checks_reason": "no_checks",
        "max_evaluations": 3,
        "prompt_version": 5,
        "kinds": ["user_corrected", "user_taught", "source_gap", "knowledge_missing", "user_stated_self"],
        "people": ["analyst1"],
        "user_ids": ["analyst1", "admin1"],
        "stale_after_days": 0,
        "not_drafted_reason": "checks_not_drafted",
        "origin": "explicit",
        "source_ref": "missing",
        "user_id": "analyst1",
        "external_id": "missing",
        "include_decided": True,
        "question_key": "missing",
        "question_keys": [SECRET],
        "topic_ids": ["missing"],
        "statement_norm": f"the analyst keeps {SECRET} private.",
        "target_id": "mi_personal",
        "action": "create",
        "target_kind": "memory",
        "target_kinds": ["memory", "semantic_model", "skill"],
        "key": "scope",
        "value": "user:analyst1",
        "interval_days": 0,
        "cutoff": datetime.now(UTC) + timedelta(days=1),
        "conn": conn,
        "created_by": "admin1",
        "evaluation_id": world.evaluation["id"],
        "check_id": world.check["id"],
        "run_id": world.run["id"],
        "session_id": f"s-{SECRET}",
        "question_id": None,
        "k": "missing",
        "domain_id": None,
        "id": "n_personal",
        "signal_id": conn.execute(
            sa.text("SELECT id FROM memory_signals WHERE owner_user_id IS NOT NULL OR agent_id IS NOT NULL LIMIT 1")
        ).scalar(),
        "session_ids": ["t-secret"],
        "target_ids": ["mi_personal", "mi_agent"],
        "capture_id": f"artcomment:{SECRET}",
        "capture_ids": [f"artcomment:{SECRET}"],
        "filters": ItemFilter(),
        "status": "rejected",
    }
    return values[name]


def test_no_memory_repository_read_returns_a_personal_or_agent_row_to_the_organisation(isolation_world):
    from src import db_pg
    from src.repositories import (
        improvement_proposals_repo,
        memory_checks_repo,
        memory_item_links_repo,
        memory_item_usage_repo,
        memory_items_repo,
        memory_notes_repo,
        memory_open_questions_repo,
        memory_signals_repo,
        user_groups_repo,
    )

    instances = {
        "MemoryNotesPgRepository": memory_notes_repo(),
        "MemoryItemsPgRepository": memory_items_repo(),
        "ImprovementProposalsPgRepository": improvement_proposals_repo(),
        "MemorySignalsPgRepository": memory_signals_repo(),
        "MemoryChecksPgRepository": memory_checks_repo(),
        "MemoryItemUsagePgRepository": memory_item_usage_repo(),
        "MemoryOpenQuestionsPgRepository": memory_open_questions_repo(),
        "MemoryItemLinksPgRepository": memory_item_links_repo(),
    }
    closed = next(g for g in user_groups_repo().list_all() if g["name"] == "Closed group")
    outsiders = (
        MemoryReader.organisation(),
        MemoryReader.member({closed["id"]}),
        MemoryReader.notebook_of_user("outsider1"),
        MemoryReader.notebook_of_user("admin1"),
        MemoryReader.agent_shared(NAMED_AGENT),
        MemoryReader.agent_run(NAMED_AGENT, ["outsider1"]),
        MemoryReader.agent_run(NAMED_AGENT, ["analyst1", "outsider1"]),
        MemoryReader.notebook_of_agent("another-agent"),
        MemoryReader.export_metadata(["t-secret"]),
    )
    swept, unbuildable = [], []
    with db_pg.get_engine().connect() as conn:
        for cls in REPOSITORIES:
            for name, method in _public_methods(cls).items():
                key = f"{cls.__name__}.{name}"
                if name in WRITES or name in ERASURE or key in EXEMPT_READS:
                    continue
                kwargs, args = {}, []
                try:
                    for param in list(inspect.signature(method).parameters.values())[1:]:
                        if param.name == "reader" or param.default is not inspect.Parameter.empty:
                            continue
                        value = _argument(param.name, isolation_world, conn)
                        if param.kind is inspect.Parameter.KEYWORD_ONLY:
                            kwargs[param.name] = value
                        else:
                            args.append(value)
                except KeyError as missing:
                    unbuildable.append(f"{key} needs {missing}")
                    continue
                for reader in outsiders:
                    try:
                        result = getattr(instances[cls.__name__], name)(*args, reader=reader, **kwargs)
                    except ValueError:
                        result = None
                    assert SECRET not in repr(result), f"{key} returned a personal or agent row to {reader}"
                swept.append(key)
    assert not unbuildable, f"reads the sweep cannot call; add an argument or an EXEMPT_READS reason: {unbuildable}"
    assert not set(EXEMPT_READS) - {f"{c.__name__}.{n}" for c in REPOSITORIES for n in _public_methods(c)}
    reads = {
        f"{cls.__name__}.{name}"
        for cls in REPOSITORIES
        for name in _public_methods(cls)
        if name not in WRITES and name not in ERASURE and f"{cls.__name__}.{name}" not in EXEMPT_READS
    }
    assert set(swept) == reads
    assert {key.split(".")[0] for key in swept} == {cls.__name__ for cls in REPOSITORIES}
    notes = instances["MemoryNotesPgRepository"]
    for owner in (
        MemoryReader.notebook_of_user("analyst1"),
        MemoryReader.notebook_of_agent(NAMED_AGENT),
        MemoryReader.agent_run(NAMED_AGENT, ["analyst1"]),
    ):
        assert SECRET in repr(notes.list(reader=owner)), f"the owner reader {owner} no longer reads its own notes"


REPOSITORY_MARKER = "zz-repository-marker-5c1d"


def test_a_repository_derived_note_reaches_only_a_private_session_on_the_persons_own_agent(
    isolation_world, monkeypatch
):
    from app import switches
    from app.chat.session_memory import note_files, personal_notes_unbudgeted, searchable_notes, select_session_memory
    from app.chat.types import Surface
    from src.repositories import chat_session_repo, memory_notes_repo, users_repo

    world = isolation_world
    capture = {"on": True}
    real = switches.switch_value

    def switch_value(name, *args, **kwargs):
        if name in ("knowledge_repository", "knowledge_repository_capture"):
            return capture["on"]
        return real(name, *args, **kwargs)

    monkeypatch.setattr(switches, "switch_value", switch_value)
    memory_notes_repo().create(
        id="n_repository",
        scope="user:analyst1",
        content=f"Repository: {REPOSITORY_MARKER}.",
        status="active",
        created_by="analyst1",
        reader=MemoryReader.notebook_of_user("analyst1"),
        source_kind="personal_repo",
        source_ref={"path": "knowledge-base/topics/q3.md", "commit_sha": "c0ffee", "visibility_at_capture": "private"},
        private_source=True,
    )
    owner = dict(users_repo().get_by_id("analyst1"))
    outsider = dict(users_repo().get_by_id("outsider1"))
    sessions = chat_session_repo()

    def open_session(email, agent_id, *, origin="session", surface=Surface.WEB):
        return sessions.create_session(user_email=email, surface=surface, agent_id=agent_id, origin=origin)

    def received(session, person):
        selection = select_session_memory(session, person)
        rendered = repr([selection.personal, selection.agent, note_files(selection)])
        found = repr(searchable_notes(person, chat_session_id=session.id, own=False))
        return REPOSITORY_MARKER in rendered + found + repr(personal_notes_unbudgeted(session, person))

    for agent_id in (world.agent["id"], NAMED_AGENT):
        private = open_session("analyst@test.com", agent_id)
        assert received(private, owner)
        claimed = sessions.get_session(private.id)
        assert claimed.private_since is not None and claimed.knowledge_repository_touched_at is not None

    shared = open_session("analyst@test.com", world.agent["id"], origin="shared")
    refused = {
        "a shared conversation": (shared, owner),
        "a Slack direct message": (
            open_session("analyst@test.com", world.agent["id"], origin="slack_dm", surface=Surface.SLACK_DM),
            owner,
        ),
        "an agent-to-agent thread": (open_session("analyst@test.com", world.agent["id"], origin="cos_thread"), owner),
        "a scheduled run": (open_session("analyst@test.com", NAMED_AGENT, origin="schedule"), owner),
        "another person on the owner's agent": (open_session("outsider@test.com", NAMED_AGENT), outsider),
    }
    for case, (session, person) in refused.items():
        assert not received(session, person), case
        assert sessions.get_session(session.id).knowledge_repository_touched_at is None, case
    for reader in (
        MemoryReader.agent_shared(NAMED_AGENT),
        MemoryReader.agent_run(NAMED_AGENT, ["analyst1"]),
        MemoryReader.agent_run(NAMED_AGENT, ["outsider1"]),
        MemoryReader.notebook_of_agent(NAMED_AGENT),
    ):
        assert REPOSITORY_MARKER not in repr(memory_notes_repo().list(reader=reader)), reader

    capture["on"] = False
    unswitched = open_session("analyst@test.com", world.agent["id"])
    assert not received(unswitched, owner)
    assert sessions.get_session(unswitched.id).knowledge_repository_touched_at is None
