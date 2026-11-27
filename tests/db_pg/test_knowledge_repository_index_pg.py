from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from app.chat.types import Surface
from src.ingest.embeddings import builtin_dimension, builtin_model_key
from src.knowledge_repository.reader import RepositoryReader
from src.repositories.knowledge_repository_index_pg import KnowledgeRepositoryIndexPgRepository
from tests.db_pg.test_knowledge_repository_isolation_pg import (
    ZERO,
    _bearer,
    _commit,
    _create,
    _git,
    _push,
    world,
)

pytestmark = pytest.mark.pg

__all__ = ["world"]

CANARY = "zebracorn7q2x"
NOT_EVEN_A_PERSON = {"channel principal"}
INDEX_WRITES = {
    "replace_file",
    "move_file",
    "delete_files",
    "clear",
    "relabel",
    "index_lock",
    "mark_captured",
    "sync_search_index",
}
VAULT = {
    "knowledge-base/people/sam.md": (
        f"---\nname: Sam\ntype: person\nvisibility: private\n---\n# Sam\n\n## Deals\n\nSam agreed the {CANARY} discount.\n\nPříloha ke smlouvě o nájmu čeká na podpis.\n"
    ),
    "knowledge-base/projects/widget/widget.md": "---\ntype: project\n---\n# Widget\n\nRollout run with [[sam]].\n",
    "knowledge-base/personal/vet.md": "# Vet\n\nThe cat sees the vet on Friday.\n",
    "knowledge-base/topics/broken.md": "---\nvisibility: [unclosed\n---\n# Broken\n",
    "knowledge-base/topics/standup.md": "---\ntype: topic\nfederation_scope: org\n---\n# Standup\n\nThe user hosts it.\n",
    ".scout-state/privacy-policy.json": json.dumps(
        {
            "policy": {
                **json.loads(
                    (Path(__file__).parents[2] / "src/knowledge_repository/privacy_snapshot.json").read_text()
                )["policy"],
                "federation": {"enabled": True},
            }
        }
    ),
}


def _index_now(user_id: str = "analyst1") -> dict:
    from src.knowledge_repository.indexer import run

    return run({"user_id": user_id})


@pytest.fixture
def vault(world):
    _create(world, world.tokens.owner)
    head = _commit(world.work, VAULT, "vault")
    pushed = _push(world, world.tokens.owner, ZERO, head)
    assert b"ok refs/heads/main" in pushed.content, pushed.content
    assert _index_now()["status"] == "indexed"
    world.head = head
    return world


def _session(user_email: str, *, origin: str = "session", agent_id: str | None = None, surface=Surface.WEB):
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email=user_email, surface=surface, origin=origin, agent_id=agent_id)


def _session_token(user_email: str, session_id: str) -> str:
    from app.auth.access import mint_session_jwt

    return mint_session_jwt(user_email, session_id)


def _search(world, headers: dict, q: str = CANARY):
    return world.client.get("/api/me/knowledge-repository/search", params={"q": q}, headers=headers)


def test_the_owner_finds_a_note_by_content_and_by_backlink(vault):
    found = _search(vault, _bearer(vault.tokens.owner))
    assert found.status_code == 200, found.text
    hits = found.json()["results"]
    assert hits and hits[0]["path"] == "knowledge-base/people/sam.md"
    assert hits[0]["visibility"] == "private" and hits[0]["origin_label"] == "your repository"
    assert hits[0]["section"] == "Sam > Deals" and hits[0]["commit"] == vault.head

    links = vault.client.get(
        "/api/me/knowledge-repository/links", params={"path": "sam"}, headers=_bearer(vault.tokens.owner)
    ).json()
    assert links["path"] == "knowledge-base/people/sam.md"
    assert [row["path"] for row in links["incoming"]] == ["knowledge-base/projects/widget/widget.md"]

    read = vault.client.get(
        "/api/me/knowledge-repository/files/knowledge-base/people/sam.md", headers=_bearer(vault.tokens.owner)
    ).json()
    assert CANARY in read["text"] and read["frontmatter"]["type"] == "person"
    assert read["label"]["visibility_source"] == "frontmatter"


def test_the_owner_finds_a_note_by_a_czech_word(vault):
    found = _search(vault, _bearer(vault.tokens.owner), "smlouvě nájmu")
    assert found.status_code == 200, found.text
    hits = found.json()["results"]
    assert [h["path"] for h in hits] == ["knowledge-base/people/sam.md"]
    assert "smlouvě" in hits[0]["snippet"]


def test_labels_follow_the_scout_privacy_rules(vault):
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    reader = RepositoryReader.owner("analyst1")
    vet = index.file(reader=reader, path="knowledge-base/personal/vet.md")
    broken = index.file(reader=reader, path="knowledge-base/topics/broken.md")
    widget = index.file(reader=reader, path="knowledge-base/projects/widget/widget.md")
    assert (vet["visibility"], vet["label"]["visibility_source"]) == ("private", "path_default")
    assert (broken["visibility"], broken["label"]["visibility_source"]) == ("private", "forced")
    assert widget["visibility"] == "normal"


def test_a_repository_note_counts_as_private_unless_its_page_is_normal_now(vault):
    from src.corporate_memory.scope_moves import live_private, live_shared
    from src.repositories import knowledge_repository_index_repo

    def note(path, **extra):
        return {"scope": "user:analyst1", "source_kind": "personal_repo", "source_ref": {"path": path}, **extra}

    assert live_private(note("knowledge-base/projects/widget/widget.md")) is False
    assert live_private(note("knowledge-base/people/sam.md")) is True
    assert live_private(note("knowledge-base/topics/broken.md")) is True
    assert live_private(note("knowledge-base/projects/gone.md")) is True
    assert live_private(note("knowledge-base/projects/widget/widget.md", scope="user:analyst2")) is True
    assert live_private({"scope": "user:analyst1", "source_kind": "personal_repo"}) is True
    assert live_private(note("knowledge-base/projects/widget/widget.md", scope=None, owner_user_id="analyst1")) is False
    assert live_private({"scope": "user:analyst1", "source_kind": None}) is False
    assert live_shared(note("knowledge-base/topics/standup.md")) is True
    assert live_shared(note("knowledge-base/projects/widget/widget.md")) is False
    assert live_shared(note("knowledge-base/topics/standup.md", scope="user:analyst2")) is False
    assert live_shared({"scope": "user:analyst1", "source_kind": "personal_repo"}) is False
    with pytest.raises(ValueError):
        knowledge_repository_index_repo().page_label(
            reader=RepositoryReader.owner("analyst1"), path="knowledge-base/projects/widget/widget.md"
        )


def test_the_index_follows_head_after_a_push_and_a_server_commit(vault):
    _git(vault.work, "mv", "knowledge-base/projects/widget/widget.md", "knowledge-base/projects/gadget.md")
    _git(vault.work, "rm", "-q", "knowledge-base/topics/broken.md")
    _git(vault.work, "commit", "-q", "-m", "move and delete")
    moved = _git(vault.work, "rev-parse", "HEAD").decode().strip()
    assert b"ok refs/heads/main" in _push(vault, vault.tokens.owner, vault.head, moved).content
    assert _index_now()["moved"] == 1

    links = vault.client.get(
        "/api/me/knowledge-repository/links", params={"path": "sam"}, headers=_bearer(vault.tokens.owner)
    ).json()
    assert [row["path"] for row in links["incoming"]] == ["knowledge-base/projects/gadget.md"]

    vault.client.put(
        "/api/me/knowledge-repository/local-only-paths",
        json={"paths": ["knowledge-base/people/"]},
        headers=_bearer(vault.tokens.owner),
    ).raise_for_status()
    _index_now()
    assert _search(vault, _bearer(vault.tokens.owner)).json()["results"] == []


def test_the_owners_conversation_with_their_own_agent_becomes_private_on_the_first_read(vault):
    from src.repositories import chat_session_repo

    session = _session("analyst@test.com", agent_id="helper")
    token = _session_token("analyst@test.com", session.id)

    found = _search(vault, _bearer(token))

    assert found.status_code == 200 and found.json()["results"][0]["path"] == "knowledge-base/people/sam.md"
    after = chat_session_repo().get_session(session.id)
    assert after.private_since is not None and after.knowledge_repository_touched_at is not None
    withheld = vault.client.get(
        f"/api/admin/sessions/analyst1/chat-{session.id}.jsonl/transcript",
        headers=_bearer(vault.tokens.admin_session),
    )
    assert withheld.status_code == 403 and withheld.json()["detail"]["code"] == "transcript_withheld"


def test_a_conversation_made_private_without_a_repository_read_is_withheld_from_admins(vault):
    from src.repositories import chat_session_repo

    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, origin="session", agent_id="helper", private=True
    )
    assert chat_session_repo().get_session(session.id).knowledge_repository_touched_at is None
    withheld = vault.client.get(
        f"/api/admin/sessions/analyst1/chat-{session.id}.jsonl/transcript",
        headers=_bearer(vault.tokens.admin_session),
    )
    assert withheld.status_code == 403 and withheld.json()["detail"]["code"] == "transcript_withheld"


def test_what_a_marked_conversation_hands_on_is_withheld_too(vault):
    from src.repositories import chat_message_repo, chat_session_repo, resource_grants_repo, user_groups_repo

    resource_grants_repo().create(user_groups_repo().get_by_name("Scouts")["id"], "chat", "chat", assigned_by="test")

    parent = _session("analyst@test.com", agent_id="helper")
    assert _search(vault, _bearer(_session_token("analyst@test.com", parent.id))).status_code == 200
    child = chat_session_repo().create_session(
        user_email="analyst@test.com",
        surface=Surface.WEB,
        origin="session",
        agent_id="helper",
        delegated_from=parent.id,
        delegation_depth=1,
        private=True,
    )
    chat_message_repo().append_message(
        session_id=parent.id, role="assistant", content=f"Sam agreed the {CANARY} discount", sender_email=None
    )
    assert chat_session_repo().get_session(child.id).knowledge_repository_touched_at is not None
    withheld = vault.client.get(
        f"/api/admin/sessions/analyst1/chat-{child.id}.jsonl/transcript", headers=_bearer(vault.tokens.admin_session)
    )
    assert withheld.status_code == 403
    by_agent_pat = vault.client.get(f"/api/v1/sessions/{parent.id}", headers=_bearer(vault.tokens.agent))
    assert by_agent_pat.status_code == 404 and CANARY not in by_agent_pat.text


@pytest.mark.parametrize("origin", ["slack_dm", "slack"])
def test_a_slack_direct_message_reads_normal_notes_only(vault, origin):
    from src.repositories import chat_session_repo

    dm = _session("analyst@test.com", origin=origin, agent_id="helper", surface=Surface.SLACK_DM)
    headers = _bearer(_session_token("analyst@test.com", dm.id))

    private_hit = _search(vault, headers, q="discount")
    normal_hit = _search(vault, headers, q="rollout")
    reads = [
        vault.client.get(f"/api/me/knowledge-repository/files/{path}", headers=headers)
        for path in ("knowledge-base/people/sam.md", "knowledge-base/personal/vet.md")
    ]
    links = vault.client.get("/api/me/knowledge-repository/links", params={"path": "widget"}, headers=headers)

    assert private_hit.status_code == 200 and private_hit.json()["results"] == []
    assert private_hit.json()["private_notes_excluded"] is True
    assert [hit["path"] for hit in normal_hit.json()["results"]] == ["knowledge-base/projects/widget/widget.md"]
    assert [r.status_code for r in reads] == [404, 404]
    assert links.status_code == 200 and links.json()["outgoing"] == []
    for response in (private_hit, normal_hit, *reads, links):
        assert CANARY not in response.text and "sam.md" not in response.text and "vet" not in response.text
    assert (
        vault.client.get("/api/me/knowledge-repository/links", params={"path": "sam"}, headers=headers).status_code
        == 404
    )
    assert chat_session_repo().get_session(dm.id).knowledge_repository_touched_at is not None


def test_a_slack_direct_message_follows_the_live_labels_before_the_index_does(vault):
    dm = _session("analyst@test.com", origin="slack_dm", agent_id="helper", surface=Surface.SLACK_DM)
    headers = _bearer(_session_token("analyst@test.com", dm.id))
    hidden = _commit(
        vault.work,
        {
            "knowledge-base/projects/widget/widget.md": "---\ntype: project\nvisibility: private\n---\n# Widget\n\n"
            "Rollout run with [[sam]].\n",
            "notes/summary.txt": "An ordinary plain text summary.\n",
        },
        "widget goes private",
    )
    assert b"ok refs/heads/main" in _push(vault, vault.tokens.owner, vault.head, hidden).content

    stale = _search(vault, headers, q="rollout")
    text = vault.client.get("/api/me/knowledge-repository/files/notes/summary.txt", headers=headers)
    links = vault.client.get("/api/me/knowledge-repository/links", params={"path": "widget"}, headers=headers)

    assert stale.json()["results"] == [] and stale.json()["index_pending"] is True
    assert text.status_code == 200 and "ordinary plain text" in text.json()["text"]
    assert links.status_code == 404


def test_knowledge_search_is_unchanged_and_never_claims_the_session(vault):
    from src.repositories import chat_session_repo

    session = _session("analyst@test.com")
    response = vault.client.get(
        "/api/knowledge/search",
        params={"q": "discount"},
        headers=_bearer(_session_token("analyst@test.com", session.id)),
    )

    assert response.status_code == 200 and CANARY not in response.text
    assert chat_session_repo().get_session(session.id).private_since is None


def _other_agent() -> str:
    from src.repositories import agents_repo

    created = agents_repo().create(id="theirs", owner_user_id="other1", name="Theirs", slug="theirs")
    return created["id"] if isinstance(created, dict) else "theirs"


def _refusing_callers(world) -> dict[str, dict]:
    from app.auth.access import mint_agent_session_jwt, mint_channel_session_jwt

    on_their_agent = _session("analyst@test.com", agent_id=_other_agent())
    cos_thread = _session("analyst@test.com", origin="cos_thread", agent_id="helper")
    cos_helper = _session("analyst@test.com", origin="cos_helper")
    channel = _session("analyst@test.com", origin="channel", surface=Surface.CHANNEL)
    slack_thread = _session("analyst@test.com", origin="slack_thread", surface=Surface.SLACK_THREAD)
    return {
        "someone else's agent": _bearer(_session_token("analyst@test.com", on_their_agent.id)),
        "someone else's agent, agent token": _bearer(mint_agent_session_jwt(on_their_agent.id)),
        "cos_thread origin": _bearer(_session_token("analyst@test.com", cos_thread.id)),
        "cos_helper origin": _bearer(_session_token("analyst@test.com", cos_helper.id)),
        "channel principal": _bearer(mint_channel_session_jwt(channel.id, "turn-1", 1)),
        "slack channel thread": _bearer(_session_token("analyst@test.com", slack_thread.id)),
    }


def test_a_session_that_cannot_be_private_is_refused_and_marked_nothing(vault):
    for label, headers in _refusing_callers(vault).items():
        response = _search(vault, headers, q="discount")
        assert response.status_code in (401, 403), (label, response.status_code, response.text)
        assert CANARY not in response.text, label
        if label not in NOT_EVEN_A_PERSON:
            assert response.json()["detail"]["reason"] == "session_not_private", (label, response.text)
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        marked = conn.execute(
            sa.text(
                "SELECT count(*) FROM chat_sessions WHERE private_since IS NOT NULL "
                "OR knowledge_repository_touched_at IS NOT NULL"
            )
        ).scalar_one()
    assert marked == 0


def _admin_callers(world) -> dict[str, dict]:
    from app.auth.elevation import ELEVATION_COOKIE, PAUSED
    from app.auth.view_as import VIEW_AS_COOKIE, sign_ticket

    view_as = sign_ticket(
        viewer_user_id="admin1",
        viewer_email="admin@test.com",
        target_user_id="analyst1",
        target_email="analyst@test.com",
    )
    return {
        "second person": {"headers": _bearer(world.tokens.other)},
        "admin": {"headers": _bearer(world.tokens.admin_session)},
        "admin PAT": {"headers": _bearer(world.tokens.admin)},
        "paused admin": {"cookies": {"access_token": world.tokens.admin_session, ELEVATION_COOKIE: PAUSED}},
        "view-as": {"cookies": {"access_token": world.tokens.admin_session, VIEW_AS_COOKIE: view_as}},
        "agent token": {"headers": _bearer(world.tokens.agent)},
    }


def test_nobody_but_the_owner_reads_the_repository(vault):
    _create(vault, vault.tokens.admin)
    reads = (
        ("GET", "/api/me/knowledge-repository/search", {"q": "discount"}),
        ("GET", "/api/me/knowledge-repository/files/knowledge-base/people/sam.md", {}),
        ("GET", "/api/me/knowledge-repository/links", {"path": "sam"}),
    )
    callers = {label: spec for label, spec in _admin_callers(vault).items()}
    callers |= {label: {"headers": headers} for label, headers in _refusing_callers(vault).items()}
    for label, spec in callers.items():
        vault.client.cookies.clear()
        vault.client.cookies.update(spec.get("cookies", {}))
        for method, path, params in reads:
            response = vault.client.request(method, path, params=params, headers=spec.get("headers", {}))
            body = response.text
            assert CANARY not in body and "sam.md" not in body and "widget" not in body, (label, path, body)
            if response.status_code == 200:
                assert json.loads(body).get("results", []) == [] or "results" not in json.loads(body), (label, path)
    vault.client.cookies.clear()


def test_the_tools_are_listed_only_where_the_repository_can_be_read(vault):
    from app.api.knowledge_repository import caller_may_read_repository

    own = _session("analyst@test.com", agent_id="helper")
    theirs = _session("analyst@test.com", agent_id=_other_agent())
    assert caller_may_read_repository(vault.tokens.owner)
    assert caller_may_read_repository(_session_token("analyst@test.com", own.id))
    assert not caller_may_read_repository(_session_token("analyst@test.com", theirs.id))
    assert not caller_may_read_repository(vault.tokens.other)
    assert not caller_may_read_repository(vault.tokens.agent)


def test_every_index_read_takes_a_repository_reader():
    missing = []
    for name, method in inspect.getmembers(KnowledgeRepositoryIndexPgRepository, predicate=inspect.isfunction):
        if name.startswith("_") or name in INDEX_WRITES:
            continue
        parameter = inspect.signature(method).parameters.get("reader")
        if (
            parameter is None
            or parameter.kind is not inspect.Parameter.KEYWORD_ONLY
            or parameter.annotation not in (RepositoryReader, "RepositoryReader")
        ):
            missing.append(name)
    assert not missing, f"an index read without a keyword-only RepositoryReader: {missing}"


def test_an_agent_exchange_answer_and_the_agent_it_consults_never_read_the_repository(vault, monkeypatch):
    from datetime import UTC, datetime

    import sqlalchemy as sa

    from app.chat import agent_jobs
    from app.worker.kinds import _agent_response_origin
    from src.agent_tasks.commands import dispatch_task
    from src.db_pg import get_engine
    from src.knowledge_repository import sandbox_route
    from src.repositories import agent_tasks_pg, agents_repo, chat_session_repo
    from src.source_access.session_origin import inherited_origin

    monkeypatch.setattr(agent_jobs, "durable_runs_enabled", lambda: True)
    agents_repo().create(id="answers", owner_user_id="analyst1", name="Answers", slug="answers", status="ready")
    topic = _session("analyst@test.com", agent_id="answers")
    with get_engine().begin() as conn:
        task = agent_tasks_pg.create_on(
            conn,
            task_id="task_exchange_a6",
            agent_id="answers",
            owner_user_id="analyst1",
            subject_id="agent-thread:thread-a6",
            subject_label="Other's agent asks: what did Sam agree?",
            topic_session_id=topic.id,
            origin_prompt="What discount did Sam agree?",
            state="queued",
            now=datetime.now(UTC),
        )
    assert dispatch_task(task) == "dispatched"
    with get_engine().connect() as conn:
        payload = conn.execute(
            sa.text("SELECT payload_json FROM jobs WHERE idempotency_key = 'agent-task:task_exchange_a6:1'")
        ).scalar_one()
    payload = payload if isinstance(payload, dict) else json.loads(payload)
    answering = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.API, agent_id="answers", origin=_agent_response_origin(payload)
    )
    consulted = chat_session_repo().create_session(
        user_email="analyst@test.com",
        surface=Surface.API,
        agent_id="answers",
        origin=inherited_origin(answering.id),
        delegated_from=answering.id,
        delegation_depth=1,
    )
    control = _session("analyst@test.com", origin="schedule", agent_id="answers", surface=Surface.API)
    assert _search(vault, _bearer(_session_token("analyst@test.com", control.id))).status_code == 200

    for session in (answering, consulted):
        response = _search(vault, _bearer(_session_token("analyst@test.com", session.id)), q="discount")
        assert response.status_code == 403 and CANARY not in response.text, response.text
        assert response.json()["detail"]["reason"] == "session_not_private"
        with pytest.raises(sandbox_route.SandboxRefusal):
            sandbox_route.resolve_owner(chat_session_repo().get_session(session.id))
        after = chat_session_repo().get_session(session.id)
        assert after.private_since is None and after.knowledge_repository_touched_at is None


def test_a_model_change_embeds_unchanged_notes_again(vault, monkeypatch):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    def lengths() -> set[int]:
        with get_engine().connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT cardinality(embedding) FROM knowledge_repository_chunks WHERE embedding IS NOT NULL"
                )
            ).all()
        return {row[0] for row in rows}

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_repository_chunks SET embedding = array_fill(0.1::real, ARRAY[7])"))
    assert lengths() == {7}
    monkeypatch.setattr("src.ingest.embeddings.embed_builtin_texts", lambda texts: [[0.2] * 384 for _ in texts])

    assert _index_now()["status"] == "indexed"

    assert lengths() == {384}


def test_note_search_never_reaches_a_configured_embedding_endpoint(vault, embedding_endpoint):
    served, _ = embedding_endpoint
    from src.ingest.embeddings import embed_texts

    assert embed_texts(["probe"]) is not None and len(served["requests"]) == 1
    served["requests"].clear()

    answer = _search(vault, _bearer(vault.tokens.owner))

    assert answer.status_code == 200 and answer.json()["results"]
    assert served["requests"] == []


def _mirror(sql: str, **params):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        result = conn.execute(sa.text(sql), params)
        return result.all() if result.returns_rows else []


def _mirrored_paths() -> dict[str, str]:
    rows = _mirror(
        "SELECT source_id, content_hash FROM search_documents WHERE kind = 'note_chunk' AND owner_ref = 'analyst1'"
    )
    return {row.source_id: row.content_hash for row in rows}


def _chunk_hashes() -> dict[str, str]:
    rows = _mirror(
        "SELECT c.user_id || '/' || c.path || '#' || c.ordinal AS sid, "
        "encode(sha256(convert_to(c.text, 'UTF8')), 'hex') AS h "
        "FROM knowledge_repository_chunks c WHERE c.user_id = 'analyst1'"
    )
    return {row.sid: row.h for row in rows}


def test_every_indexed_note_chunk_is_mirrored_with_its_label(vault):
    assert _chunk_hashes() and _mirrored_paths() == _chunk_hashes()
    rows = _mirror(
        "SELECT metadata ->> 'visibility' AS v, metadata ->> 'federation_scope' AS fs FROM search_documents "
        "WHERE kind = 'note_chunk' AND metadata ->> 'path' = 'knowledge-base/people/sam.md'"
    )
    assert rows and {(r.v, r.fs) for r in rows} == {("private", "none")}
    standup = _mirror(
        "SELECT metadata ->> 'federation_scope' AS fs FROM search_documents "
        "WHERE kind = 'note_chunk' AND metadata ->> 'path' = 'knowledge-base/topics/standup.md'"
    )
    assert {r.fs for r in standup} == {"org"}


def test_an_edit_a_delete_and_a_move_reach_the_mirror_in_the_same_run(vault):
    head = _commit(
        vault.work,
        {"knowledge-base/people/sam.md": "---\ntype: person\n---\n# Sam\n\nA rewritten note with fresh words.\n"},
        "edit",
    )
    _git(vault.work, "rm", "-q", "knowledge-base/personal/vet.md")
    _git(vault.work, "mv", "knowledge-base/topics/standup.md", "knowledge-base/topics/daily.md")
    head = _commit(vault.work, {}, "delete and move")
    assert b"ok refs/heads/main" in _push(vault, vault.tokens.owner, vault.head, head).content
    assert _index_now()["status"] == "indexed"

    assert _mirrored_paths() == _chunk_hashes()
    paths = {
        r.p for r in _mirror("SELECT DISTINCT metadata ->> 'path' AS p FROM search_documents WHERE kind = 'note_chunk'")
    }
    assert "knowledge-base/personal/vet.md" not in paths
    assert "knowledge-base/topics/standup.md" not in paths
    assert "knowledge-base/topics/daily.md" in paths


def test_a_relabel_moves_the_label_to_the_mirror(vault):
    from src.repositories import knowledge_repository_index_repo

    label = {"visibility": "private", "federation_scope": [], "visibility_source": "forced"}
    knowledge_repository_index_repo().relabel(
        "analyst1", {"knowledge-base/projects/widget/widget.md": label}, vault.head
    )

    rows = _mirror(
        "SELECT metadata ->> 'visibility' AS v FROM search_documents "
        "WHERE kind = 'note_chunk' AND metadata ->> 'path' = 'knowledge-base/projects/widget/widget.md'"
    )
    assert rows and {r.v for r in rows} == {"private"}


def test_the_copy_fills_an_empty_mirror_and_the_reconcile_repairs_drift(vault):
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    reader = RepositoryReader.relabel_sweep()
    assert index.owners_out_of_sync_with_search_index(reader=reader, limit=10) == []

    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")
    assert index.owners_out_of_sync_with_search_index(reader=reader, limit=10) == ["analyst1"]
    assert index.sync_search_index("analyst1") is True
    assert _mirrored_paths() == _chunk_hashes()

    victim = next(iter(_mirrored_paths()))
    _mirror("UPDATE search_documents SET content_hash = 'stale' WHERE source_id = :s", s=victim)
    _mirror(
        "INSERT INTO search_documents (kind, source_id, owner_ref, content, content_hash, tsv) "
        "VALUES ('note_chunk', 'analyst1/gone.md#0', 'analyst1', 'x', 'h', to_tsvector('simple', 'x'))"
    )
    assert index.owners_out_of_sync_with_search_index(reader=reader, limit=10) == ["analyst1"]
    assert index.sync_search_index("analyst1") is True
    assert _mirrored_paths() == _chunk_hashes()


def test_the_stored_vectors_of_a_chunk_follow_its_text(vault, monkeypatch):
    from src.knowledge_repository import search_mirror

    monkeypatch.setattr(search_mirror, "_fingerprints", lambda: [("bge-small", "fp-small", 384)])
    _mirror("UPDATE knowledge_repository_chunks SET embedding = array_fill(0.5::real, ARRAY[384])")
    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")
    from src.repositories import knowledge_repository_index_repo

    assert knowledge_repository_index_repo().sync_search_index("analyst1") is True
    assert _mirror("SELECT count(*) AS n FROM search_vectors WHERE model = 'fp-small'")[0].n == len(_chunk_hashes())

    victim = next(iter(_chunk_hashes()))
    _mirror(
        "UPDATE knowledge_repository_chunks SET text = text || ' changed' WHERE user_id || '/' || path || '#' || ordinal = :s",
        s=victim,
    )
    _mirror(
        "UPDATE knowledge_repository_chunks SET embedding = NULL WHERE user_id || '/' || path || '#' || ordinal = :s",
        s=victim,
    )
    assert knowledge_repository_index_repo().sync_search_index("analyst1") is True
    left = {
        r.sid
        for r in _mirror("SELECT d.source_id AS sid FROM search_vectors v JOIN search_documents d ON d.id = v.doc_id")
    }
    assert victim not in left and len(left) == len(_chunk_hashes()) - 1


def _read_notes_from_the_index(world, on: bool = True) -> None:
    sections = {"features": {"knowledge_repository_search_index": on}}
    response = world.client.post(
        "/api/admin/server-config", headers=_bearer(world.tokens.admin), json={"sections": sections}
    )
    assert response.status_code == 200, response.text


def test_search_from_the_one_index_finds_the_same_chunks_and_vectors_for_each_reader(vault, monkeypatch):
    from src.knowledge_repository import search_mirror
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    served = (builtin_model_key(), "fp-served", builtin_dimension())
    monkeypatch.setattr(
        "src.ingest.embeddings.embed_builtin_texts", lambda texts, model_key=None: [[0.5] * served[2] for _ in texts]
    )
    fingerprints = [("not-served", "fp-other", 7), served]
    monkeypatch.setattr(search_mirror, "_fingerprints", lambda: fingerprints)
    _mirror(f"UPDATE knowledge_repository_chunks SET embedding = array_fill(0.5::real, ARRAY[{served[2]}])")
    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")
    assert index.sync_search_index("analyst1") is True
    readers = [
        RepositoryReader.owner("analyst1"),
        RepositoryReader.private_session("analyst1", "session", normal_notes_only=True),
    ]
    searches = [{}, {"path_prefix": "knowledge-base/people/"}, {"note_type": "topic"}]
    columns = ("path", "ordinal", "section_path", "text", "title", "type", "kind", "visibility", "embedding")

    def found() -> list[list[tuple]]:
        return [
            sorted(
                tuple(row[column] for column in columns)
                for row in index.search_candidates(reader=reader, query="the", **search)
            )
            for reader in readers
            for search in searches
        ]

    def answered(query: str = "the") -> list[tuple]:
        response = _search(vault, _bearer(vault.tokens.owner), query)
        assert response.status_code == 200, response.text
        return sorted((hit["path"], str(hit["section"]), hit["score"]) for hit in response.json()["results"])

    before, answered_before = found(), answered()
    assert all(before[:3]) and before[0][0][-1] and answered_before
    assert len({row[0] for row in before[0]}) > len({row[0] for row in before[3]}) > 0
    _read_notes_from_the_index(vault)

    assert found() == before and answered() == answered_before
    _mirror(
        "INSERT INTO knowledge_repository_chunk_vectors (chunk_id, model, embedding) "
        f"SELECT id, :m, array_fill(0.75::real, ARRAY[{served[2]}]) FROM knowledge_repository_chunks "
        "ON CONFLICT (chunk_id, model) DO UPDATE SET embedding = EXCLUDED.embedding",
        m=served[0],
    )
    _mirror(
        f"UPDATE search_vectors SET embedding = array_fill(0.25::real, ARRAY[{served[2]}]) WHERE model = 'fp-served'"
    )
    assert found()[0][0][-1] == [0.25] * served[2]
    _mirror("DELETE FROM search_vectors")
    fallback = found()
    assert fallback[0][0][-1] == [0.75] * served[2] and answered() == answered_before
    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")
    assert not any(found())
    _read_notes_from_the_index(vault, on=False)
    assert found() == fallback


def test_search_from_the_one_index_never_crosses_people_or_trusts_a_stale_copy(vault):
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    _read_notes_from_the_index(vault)

    def found(reader) -> list[dict]:
        return index.search_candidates(reader=reader, query=CANARY)

    _create(vault, vault.tokens.other)
    pushed = _push(vault, vault.tokens.other, ZERO, vault.head)
    assert b"ok refs/heads/main" in pushed.content, pushed.content
    assert _index_now("other1")["status"] == "indexed"
    _mirror("UPDATE knowledge_repository_chunks SET text = text || ' of the other person' WHERE user_id = 'other1'")
    assert index.sync_search_index("other1") is True

    mine = found(RepositoryReader.owner("analyst1"))
    theirs = found(RepositoryReader.owner("other1"))
    assert mine and theirs
    assert not any("of the other person" in row["text"] for row in mine)
    assert all("of the other person" in row["text"] for row in theirs)
    victim = mine[0]["path"]

    def visible() -> bool:
        return victim in {row["path"] for row in found(RepositoryReader.owner("analyst1"))}

    own = "WHERE owner_ref = 'analyst1' AND metadata ->> 'path' = :p"
    _mirror(f"UPDATE search_documents SET content = content || ' old' {own}", p=victim)
    assert not visible()
    _mirror(f"UPDATE search_documents SET content = left(content, -4) {own}", p=victim)
    assert visible()
    _mirror(
        f"UPDATE search_documents SET metadata = jsonb_set(metadata, '{{visibility}}', '\"stale\"') {own}", p=victim
    )
    assert not visible()


def test_a_failing_mirror_never_fails_the_note_write(vault, monkeypatch):
    import sqlalchemy as sa

    from src.knowledge_repository import search_mirror
    from src.repositories import knowledge_repository_index_repo

    def broken(conn, *_args, **_kwargs):
        conn.execute(sa.text("SELECT 1 FROM no_such_table"))

    monkeypatch.setattr(search_mirror, "sync_paths", broken)

    knowledge_repository_index_repo().replace_file(
        "analyst1",
        file={"path": "extra.md", "blob_sha": "b", "commit_sha": "c", "visibility": "normal"},
        chunks=[{"ordinal": 0, "text": "fresh words", "section_path": None}],
        links=[],
    )

    assert "analyst1/extra.md#0" in _chunk_hashes()
    assert "analyst1/extra.md#0" not in _mirrored_paths()


def test_a_direct_delete_move_and_clear_reach_the_mirror_without_the_sync(vault):
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    index.delete_files("analyst1", ["knowledge-base/personal/vet.md"])
    index.move_file("analyst1", "knowledge-base/topics/standup.md", "knowledge-base/topics/daily.md", vault.head)

    assert _mirrored_paths() == _chunk_hashes()
    paths = {
        r.p for r in _mirror("SELECT DISTINCT metadata ->> 'path' AS p FROM search_documents WHERE kind = 'note_chunk'")
    }
    assert "knowledge-base/personal/vet.md" not in paths
    assert "knowledge-base/topics/standup.md" not in paths
    assert "knowledge-base/topics/daily.md" in paths

    index.clear("analyst1")
    assert _mirrored_paths() == {}


def _a_backend_waits_on_a_lock(blocked_by: int) -> bool:
    import time

    import sqlalchemy as sa

    from src.db_pg import get_engine

    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        with get_engine().connect() as conn:
            waiting = conn.execute(
                sa.text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock' AND :holder = ANY(pg_blocking_pids(pid))"
                ),
                {"holder": blocked_by},
            ).scalar()
        if waiting:
            return True
        time.sleep(0.1)
    return False


def test_the_repair_waits_for_a_writer_holding_the_source_row(vault):
    import threading

    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")
    finished = threading.Event()

    def repair():
        index.sync_search_index("analyst1")
        finished.set()

    with get_engine().begin() as writer:
        writer.execute(
            sa.text(
                "SELECT 1 FROM knowledge_repository_files "
                "WHERE user_id = 'analyst1' AND path = 'knowledge-base/people/sam.md' FOR UPDATE"
            )
        )
        holder = writer.execute(sa.text("SELECT pg_backend_pid()")).scalar()
        thread = threading.Thread(target=repair)
        thread.start()
        assert _a_backend_waits_on_a_lock(holder)
        assert not finished.is_set()
    assert finished.wait(60.0)
    thread.join()
    assert _mirrored_paths() == _chunk_hashes()


def test_a_direct_replace_file_reaches_the_mirror_without_the_sync(vault):
    from src.repositories import knowledge_repository_index_repo

    knowledge_repository_index_repo().replace_file(
        "analyst1",
        file={"path": "extra.md", "blob_sha": "b", "commit_sha": "c", "visibility": "normal"},
        chunks=[{"ordinal": 0, "text": "fresh words", "section_path": None}],
        links=[],
    )

    assert "analyst1/extra.md#0" in _mirrored_paths()
    assert _mirrored_paths() == _chunk_hashes()


def test_a_label_changed_behind_the_mirror_is_found_and_repaired(vault):
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    reader = RepositoryReader.relabel_sweep()
    _mirror(
        "UPDATE knowledge_repository_files SET federation_scope = 'org' WHERE path = 'knowledge-base/people/sam.md'"
    )
    assert index.owners_out_of_sync_with_search_index(reader=reader, limit=10) == ["analyst1"]

    assert index.sync_search_index("analyst1") is True

    rows = _mirror(
        "SELECT DISTINCT metadata ->> 'federation_scope' AS fs FROM search_documents "
        "WHERE kind = 'note_chunk' AND metadata ->> 'path' = 'knowledge-base/people/sam.md'"
    )
    assert [r.fs for r in rows] == ["org"]
    assert index.owners_out_of_sync_with_search_index(reader=reader, limit=10) == []


def test_documents_without_a_chunk_alone_make_an_owner_out_of_sync(vault):
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    reader = RepositoryReader.relabel_sweep()
    _mirror(
        "INSERT INTO search_documents (kind, source_id, owner_ref, content, content_hash, tsv, metadata) "
        "VALUES ('note_chunk', 'analyst1/gone.md#0', 'analyst1', 'x', 'h', to_tsvector('simple', 'x'), "
        '\'{"path": "gone.md", "ordinal": 0}\')'
    )
    assert index.owners_out_of_sync_with_search_index(reader=reader, limit=10) == ["analyst1"]

    assert index.sync_search_index("analyst1") is True
    assert index.owners_out_of_sync_with_search_index(reader=reader, limit=10) == []


def test_a_budget_that_runs_out_resumes_where_the_copy_stopped(vault, monkeypatch):
    from src.db_pg import get_engine
    from src.knowledge_repository import search_mirror

    monkeypatch.setattr(search_mirror, "SYNC_FILES", 1)
    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")
    counts = []
    for _ in range(20):
        done = search_mirror.sync_owner(get_engine(), "analyst1", seconds=0)
        counts.append(len(_mirrored_paths()))
        if done:
            break

    assert done is True
    assert counts[:-1] == sorted(set(counts[:-1])) and len(counts) > 2
    assert _mirrored_paths() == _chunk_hashes()


def test_the_vectors_of_two_models_reach_the_mirror_under_their_own_keys(vault, monkeypatch):
    from src.artifacts.search_models import builtin_config_for
    from src.repositories import knowledge_repository_index_repo

    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: True)
    small, large = builtin_config_for("bge-small").fingerprint, builtin_config_for("bge-m3").fingerprint
    index = knowledge_repository_index_repo()
    _mirror("UPDATE knowledge_repository_chunks SET embedding = array_fill(0.5::real, ARRAY[384])")
    ids = [r.id for r in _mirror("SELECT id FROM knowledge_repository_chunks WHERE user_id = 'analyst1' ORDER BY id")]
    total = len(ids)

    index.set_missing_embeddings(
        {chunk: [0.25] * 1024 for chunk in ids}, reader=RepositoryReader.indexer("analyst1"), model="bge-m3"
    )

    counts = {r.model: r.n for r in _mirror("SELECT model, count(*) AS n FROM search_vectors GROUP BY model")}
    assert counts == {small: total, large: total}
    dims = {
        r.model: r.dim
        for r in _mirror("SELECT model, max(cardinality(embedding)) AS dim FROM search_vectors GROUP BY model")
    }
    assert dims == {small: 384, large: 1024}


def test_the_sweep_queues_an_out_of_sync_owner_once(vault, monkeypatch):
    from src.knowledge_repository import indexer

    queued = []
    monkeypatch.setattr(indexer, "enqueue", lambda *args, **kwargs: queued.append(args[0]))
    monkeypatch.setattr("src.knowledge_repository.settings.feature_enabled", lambda: True)
    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")
    _mirror("UPDATE knowledge_repository_files SET label = jsonb_set(label, '{classifier_version}', '0'::jsonb)")

    indexer.run_relabel_sweep({})

    assert queued == ["analyst1"]


def test_another_owners_mirror_is_untouched_by_a_sync_and_a_clear(vault):
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    _mirror(
        "INSERT INTO search_documents (kind, source_id, owner_ref, content, content_hash, tsv, metadata) "
        "VALUES ('note_chunk', 'other/x.md#0', 'other', 'x', 'h', to_tsvector('simple', 'x'), "
        '\'{"path": "x.md", "ordinal": 0}\')'
    )

    index.sync_search_index("analyst1")
    index.clear("analyst1")

    assert [r.source_id for r in _mirror("SELECT source_id FROM search_documents WHERE owner_ref = 'other'")] == [
        "other/x.md#0"
    ]


def test_retiring_a_model_takes_its_vectors_out_of_the_mirror(vault, monkeypatch):
    from src.artifacts.search_models import builtin_config_for
    from src.repositories import knowledge_repository_index_repo

    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: True)
    small, large = builtin_config_for("bge-small").fingerprint, builtin_config_for("bge-m3").fingerprint
    index = knowledge_repository_index_repo()
    _mirror("UPDATE knowledge_repository_chunks SET embedding = array_fill(0.5::real, ARRAY[384])")
    ids = [r.id for r in _mirror("SELECT id FROM knowledge_repository_chunks ORDER BY id")]
    index.set_missing_embeddings(
        {chunk: [0.25] * 1024 for chunk in ids}, reader=RepositoryReader.indexer("analyst1"), model="bge-m3"
    )
    assert {r.model for r in _mirror("SELECT DISTINCT model FROM search_vectors")} == {small, large}

    index.drop_retired_vectors(reader=RepositoryReader.vector_state(), keep_model="bge-m3", limit=1000)

    assert {r.model for r in _mirror("SELECT DISTINCT model FROM search_vectors")} == {large}


def test_vectors_of_a_model_with_a_revision_are_not_mirrored(vault, monkeypatch):
    from src.artifacts import search_models
    from src.knowledge_repository import search_mirror
    from src.repositories import knowledge_repository_index_repo

    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: True)
    original = search_models._text
    monkeypatch.setattr(
        search_models, "_text", lambda *keys: "r1" if keys == ("embeddings", "model_revision") else original(*keys)
    )
    _mirror("UPDATE knowledge_repository_chunks SET embedding = array_fill(0.5::real, ARRAY[384])")
    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")

    assert search_mirror._fingerprints() == []
    knowledge_repository_index_repo().sync_search_index("analyst1")

    assert _mirrored_paths() == _chunk_hashes()
    assert _mirror("SELECT count(*) AS n FROM search_vectors")[0].n == 0


def test_a_revision_set_later_never_erases_the_vectors_already_mirrored(vault, monkeypatch):
    from src.artifacts import search_models
    from src.repositories import knowledge_repository_index_repo

    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: True)
    index = knowledge_repository_index_repo()
    _mirror("UPDATE knowledge_repository_chunks SET embedding = array_fill(0.5::real, ARRAY[384])")
    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")
    index.sync_search_index("analyst1")
    before = _mirror("SELECT count(*) AS n FROM search_vectors")[0].n
    assert before > 0
    original = search_models._text
    monkeypatch.setattr(
        search_models, "_text", lambda *keys: "r1" if keys == ("embeddings", "model_revision") else original(*keys)
    )

    label = {"visibility": "private", "federation_scope": [], "visibility_source": "forced"}
    index.relabel("analyst1", {"knowledge-base/people/sam.md": label}, vault.head)

    assert _mirror("SELECT count(*) AS n FROM search_vectors")[0].n == before


def test_a_retirement_waits_for_a_relabel_holding_the_note(vault, monkeypatch):
    import threading

    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import knowledge_repository_index_repo

    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: True)
    index = knowledge_repository_index_repo()
    _mirror("UPDATE knowledge_repository_chunks SET embedding = array_fill(0.5::real, ARRAY[384])")
    ids = [r.id for r in _mirror("SELECT id FROM knowledge_repository_chunks ORDER BY id")]
    index.set_missing_embeddings(
        {chunk: [0.25] * 1024 for chunk in ids}, reader=RepositoryReader.indexer("analyst1"), model="bge-m3"
    )
    finished = threading.Event()

    def retire():
        index.drop_retired_vectors(reader=RepositoryReader.vector_state(), keep_model="bge-m3", limit=1000)
        finished.set()

    with get_engine().begin() as relabeler:
        relabeler.execute(
            sa.text(
                "UPDATE knowledge_repository_files SET commit_sha = commit_sha "
                "WHERE user_id = 'analyst1' AND path = 'knowledge-base/people/sam.md'"
            )
        )
        holder = relabeler.execute(sa.text("SELECT pg_backend_pid()")).scalar()
        thread = threading.Thread(target=retire)
        thread.start()
        assert _a_backend_waits_on_a_lock(holder)
        assert not finished.is_set()
    assert finished.wait(60.0)
    thread.join()
    from src.artifacts.search_models import builtin_config_for

    assert {r.model for r in _mirror("SELECT DISTINCT model FROM search_vectors")} == {
        builtin_config_for("bge-m3").fingerprint
    }


def test_a_note_delete_takes_the_note_row_before_its_chunks(vault):
    import threading

    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import knowledge_repository_index_repo

    index = knowledge_repository_index_repo()
    path = "knowledge-base/people/sam.md"
    finished = threading.Event()

    def delete():
        index.delete_files("analyst1", [path])
        finished.set()

    with get_engine().begin() as holder:
        holder.execute(
            sa.text("SELECT 1 FROM knowledge_repository_files WHERE user_id = 'analyst1' AND path = :p FOR UPDATE"),
            {"p": path},
        )
        pid = holder.execute(sa.text("SELECT pg_backend_pid()")).scalar()
        thread = threading.Thread(target=delete)
        thread.start()
        assert _a_backend_waits_on_a_lock(pid)
        with get_engine().begin() as probe:
            free = probe.execute(
                sa.text(
                    "SELECT id FROM knowledge_repository_chunks WHERE user_id = 'analyst1' AND path = :p "
                    "FOR UPDATE NOWAIT"
                ),
                {"p": path},
            ).all()
        assert free
    assert finished.wait(60.0)
    thread.join()
    assert _mirror("SELECT 1 FROM knowledge_repository_files WHERE user_id = 'analyst1' AND path = :p", p=path) == []


def test_a_retirement_fills_its_batch_again_when_a_note_vanishes_during_the_lock_wait(vault, monkeypatch):
    import threading

    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import knowledge_repository_index_repo

    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: True)
    index = knowledge_repository_index_repo()
    _mirror("UPDATE knowledge_repository_chunks SET embedding = array_fill(0.5::real, ARRAY[384])")
    ids = [r.id for r in _mirror("SELECT id FROM knowledge_repository_chunks ORDER BY id")]
    index.set_missing_embeddings(
        {chunk: [0.25] * 1024 for chunk in ids}, reader=RepositoryReader.indexer("analyst1"), model="bge-m3"
    )
    first = _mirror("SELECT user_id, path FROM knowledge_repository_chunks ORDER BY id LIMIT 1")[0]
    doomed = _mirror(
        "SELECT count(*) AS n FROM knowledge_repository_chunks WHERE user_id = :u AND path = :p",
        u=first.user_id,
        p=first.path,
    )[0].n
    batch = 2
    assert 1 <= doomed and len(ids) - doomed >= batch
    result: list[int] = []

    def retire():
        result.append(
            index.drop_retired_vectors(reader=RepositoryReader.vector_state(), keep_model="bge-m3", limit=batch)
        )

    with get_engine().begin() as writer:
        writer.execute(
            sa.text("SELECT 1 FROM knowledge_repository_files WHERE user_id = 'analyst1' ORDER BY path FOR UPDATE")
        )
        pid = writer.execute(sa.text("SELECT pg_backend_pid()")).scalar()
        thread = threading.Thread(target=retire)
        thread.start()
        assert _a_backend_waits_on_a_lock(pid)
        for table in ("knowledge_repository_chunks", "knowledge_repository_files"):
            writer.execute(
                sa.text(f"DELETE FROM {table} WHERE user_id = :u AND path = :p"), {"u": first.user_id, "p": first.path}
            )
    thread.join(60.0)

    assert result == [batch]


def test_the_copy_gives_up_a_row_lock_it_cannot_get_and_resumes_later(vault, monkeypatch):
    import threading

    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.knowledge_repository import search_mirror

    monkeypatch.setattr(search_mirror, "LOCK_TIMEOUT", "300ms")
    _mirror("DELETE FROM search_documents WHERE kind = 'note_chunk'")
    with get_engine().begin() as writer:
        writer.execute(
            sa.text(
                "SELECT 1 FROM knowledge_repository_files "
                "WHERE user_id = 'analyst1' AND path = 'knowledge-base/people/sam.md' FOR UPDATE"
            )
        )
        result: list[bool] = []
        thread = threading.Thread(target=lambda: result.append(search_mirror.sync_owner(get_engine(), "analyst1")))
        thread.start()
        thread.join(30)
        assert result == [False]

    assert search_mirror.sync_owner(get_engine(), "analyst1") is True
    assert _mirrored_paths() == _chunk_hashes()


def test_the_sweep_queues_at_most_its_limit_of_owners_in_total(vault, monkeypatch):
    from src.knowledge_repository import indexer

    queued = []
    monkeypatch.setattr(indexer, "enqueue", lambda *args, **kwargs: queued.append(args[0]))
    monkeypatch.setattr(indexer, "RELABEL_SWEEP_LIMIT", 1)
    monkeypatch.setattr("src.knowledge_repository.settings.feature_enabled", lambda: True)
    _mirror(
        "INSERT INTO knowledge_repository_files (user_id, path, blob_sha, commit_sha, visibility, federation_scope, label) "
        "SELECT 'analyst2', path, blob_sha, commit_sha, visibility, federation_scope, label "
        "FROM knowledge_repository_files WHERE user_id = 'analyst1'"
    )
    _mirror(
        "INSERT INTO knowledge_repository_chunks (user_id, path, ordinal, section_path, text, tsv) "
        "SELECT 'analyst2', path, ordinal, section_path, text, tsv FROM knowledge_repository_chunks "
        "WHERE user_id = 'analyst1'"
    )
    _mirror(
        "UPDATE knowledge_repository_files SET label = jsonb_set(label, '{classifier_version}', '0'::jsonb) "
        "WHERE user_id = 'analyst1'"
    )

    indexer.run_relabel_sweep({})

    assert queued == ["analyst1"]
