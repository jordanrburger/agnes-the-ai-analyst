from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.chat.types import Surface
from src.knowledge_repository.reader import RepositoryReader
from tests.db_pg.test_knowledge_repository_isolation_pg import ZERO, _bearer, _commit, _create, _git, _pat, _push, world

pytestmark = pytest.mark.pg

__all__ = ["world"]

SHARED_WORD = "quokkashared9x"
PRIVATE_WORD = "numbatprivate4k"
PEOPLE_WORD = "dugongpeople2m"
OUTSIDE_WORD = "tapiroutside7j"
PLAN = "knowledge-base/projects/agnes/plan.md"
DESIGN = "knowledge-base/projects/agnes/design.md"
HIDDEN_PATH_PARTS = ("knowledge-base/people", "people/sam", "people/zdenek", "secret.md", "outside")
SNAPSHOT = Path(__file__).parents[2] / "src/knowledge_repository/privacy_snapshot.json"


def _policy(scope: list[str]) -> str:
    return json.dumps(
        {
            "policy": {
                **json.loads(SNAPSHOT.read_text())["policy"],
                "federation": {"enabled": True},
                "federation_defaults": [{"glob": "knowledge-base/projects/agnes/**", "scope": scope}],
            }
        }
    )


def _vault(scope: list[str]) -> dict[str, str]:
    return {
        ".scout-state/privacy-policy.json": _policy(scope),
        PLAN: (
            '---\ntype: project\nparticipants:\n  - "[[knowledge-base/people/zdenek|Zdeněk Šrotýř]]"\n'
            "related: knowledge-base/people/sam.md\n---\n# Plan\n\n"
            f"The {SHARED_WORD} rollout. Asked [[knowledge-base/people/zdenek|Zdeněk Šrotýř]] and [[people/sam]], "
            "see [the folder note](../../people/sam.md) and [[knowledge-base/projects/agnes/design|the design]] "
            "and [the docs](https://example.com/a/b.md). Older notes are in knowledge-base/people/sam.md here.\n"
        ),
        DESIGN: f"---\ntype: project\n---\n# Design\n\nThe {SHARED_WORD} design.\n",
        "knowledge-base/projects/agnes/secret.md": f"---\nvisibility: private\n---\n# Secret\n\n{PRIVATE_WORD}\n",
        "knowledge-base/projects/agnes/impossible.md": f"---\ndate: 2026-13-45\n---\n# Impossible\n\n{PRIVATE_WORD}\n",
        "knowledge-base/people/sam.md": (
            f"---\nfederation_scope: [person:max@test.com]\n---\n# Sam\n\n{PEOPLE_WORD} and {SHARED_WORD}\n"
        ),
        "knowledge-base/people/zdenek.md": f"# Zdenek\n\n{PEOPLE_WORD}\n",
        "knowledge-base/topics/outside.md": f"# Outside\n\n{OUTSIDE_WORD} and {SHARED_WORD}\n",
    }


def _index_owner() -> dict:
    from src.knowledge_repository.indexer import run

    return run({"user_id": "analyst1"})


def _session(email: str, *, origin: str = "session", agent_id: str | None = None, surface=Surface.WEB):
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email=email, surface=surface, origin=origin, agent_id=agent_id)


def _session_token(email: str, session_id: str) -> str:
    from app.auth.access import mint_session_jwt

    return mint_session_jwt(email, session_id)


@pytest.fixture
def shared_world(world, tmp_path):
    from app import instance_config
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump(
            {
                "knowledge_repository": {"enabled": True, "include_groups": ["Scouts"]},
                "features": {"knowledge_repository_sharing": True},
            }
        )
    )
    instance_config._instance_config = None
    users = users_repo()
    users.create(id="max1", email="Max@test.com", name="Max Reader")
    users.create(id="michal1", email="michal@test.com", name="Michal Hruska")
    users.create(id="teammate1", email="teammate@test.com", name="Team Mate")
    users.create(id="former1", email="former@test.com", name="Former Member")
    users.create(id="named_admin", email="named-admin@test.com", name="Named Admin")
    members = user_group_members_repo()
    team = user_groups_repo().create(name="Team", description="a shared group")
    for user_id in ("analyst1", "teammate1", "former1"):
        members.add_member(user_id, team["id"], source="admin")
    admin_group = user_groups_repo().get_by_name("Admin")
    members.add_member("named_admin", admin_group["id"], source="admin")
    scope = [
        "person:max@test.com",
        "person:michal@test.com",
        "person:named-admin@test.com",
        f"group:{team['id']}",
        f"group:{admin_group['id']}",
    ]
    _create(world, world.tokens.owner)
    head = _commit(world.work, _vault(scope), "vault")
    pushed = _push(world, world.tokens.owner, ZERO, head)
    assert b"ok refs/heads/main" in pushed.content, pushed.content
    assert _index_owner()["status"] == "indexed"
    world.head = head
    world.team = team["id"]
    world.scope = scope
    world.readers = SimpleNamespace(
        max=_pat("max1", "Max@test.com"),
        teammate=_pat("teammate1", "teammate@test.com"),
        former=_pat("former1", "former@test.com"),
        named_admin=_pat("named_admin", "named-admin@test.com"),
    )
    return world


def _surfaces(world, **kwargs) -> dict:
    get = world.client.get
    return {
        "list": get("/api/v1/me/shared-knowledge", **kwargs),
        "list owner": get("/api/v1/me/shared-knowledge", params={"owner": "analyst@test.com"}, **kwargs),
        "search": get("/api/v1/me/shared-knowledge/search", params={"q": SHARED_WORD}, **kwargs),
        "read": get(f"/api/v1/me/shared-knowledge/analyst@test.com/files/{PLAN}", **kwargs),
    }


def _assert_receives_nothing(answers: dict) -> None:
    for name, response in answers.items():
        text = response.text.replace(f'"query":"{SHARED_WORD}"', "")
        for leaked in (SHARED_WORD, PRIVATE_WORD, PEOPLE_WORD, OUTSIDE_WORD, "projects/agnes", "Plan"):
            assert leaked not in text, (name, response.text)
        if response.status_code == 200:
            body = response.json()
            assert not body.get("owners") and not body.get("results"), (name, body)
        else:
            assert response.status_code in (401, 403, 404), (name, response.status_code, response.text)


def _assert_no_hidden_path(response) -> None:
    for part in HIDDEN_PATH_PARTS:
        assert part not in response.text, (part, response.text)


def test_a_named_person_reads_the_shared_note_and_nothing_else(shared_world):
    headers = _bearer(shared_world.readers.max)
    answers = _surfaces(shared_world, headers=headers)
    assert {name: r.status_code for name, r in answers.items()} == dict.fromkeys(answers, 200)

    owners = answers["list"].json()["owners"]
    assert [(o["owner_email"], o["notes"]) for o in owners] == [("analyst@test.com", 2)]
    assert [f["folder"] for f in owners[0]["folders"]] == ["knowledge-base/projects/agnes"]

    hits = answers["search"].json()["results"]
    assert {hit["path"] for hit in hits} == {PLAN, DESIGN}
    label = hits[0]["origin_label"]
    assert label.endswith("repository, shared with you, Michal Hruska, Named Admin and Team")
    assert hits[0]["origin"] == "shared_knowledge"

    read = answers["read"].json()
    assert SHARED_WORD in read["text"] and read["origin_label"] == label
    for leaked in (PRIVATE_WORD, PEOPLE_WORD, OUTSIDE_WORD):
        assert leaked not in answers["search"].text and leaked not in answers["read"].text


def test_nobody_else_receives_anything(shared_world):
    from app.auth.elevation import ELEVATION_COOKIE, PAUSED
    from app.auth.view_as import VIEW_AS_COOKIE, sign_ticket

    w = shared_world
    view_as_named = sign_ticket(
        viewer_user_id="admin1", viewer_email="admin@test.com", target_user_id="max1", target_email="Max@test.com"
    )
    callers = {
        "owner": {"headers": _bearer(w.tokens.owner)},
        "person not in scope": {"headers": _bearer(w.tokens.other)},
        "admin not named": {"headers": _bearer(w.tokens.admin)},
        "admin session not named": {"headers": _bearer(w.tokens.admin_session)},
        "paused admin not named": {"cookies": {"access_token": w.tokens.admin_session, ELEVATION_COOKIE: PAUSED}},
        "view-as of a person in scope": {
            "cookies": {"access_token": w.tokens.admin_session, VIEW_AS_COOKIE: view_as_named}
        },
        "agent token": {"headers": _bearer(w.tokens.agent)},
    }
    for name, kwargs in callers.items():
        w.client.cookies.clear()
        answers = _surfaces(w, **kwargs)
        w.client.cookies.clear()
        try:
            _assert_receives_nothing(answers)
        except AssertionError as exc:
            raise AssertionError(f"{name}: {exc}") from exc


def test_a_service_account_receives_nothing(shared_world):
    from src.repositories import users_repo

    users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    _assert_receives_nothing(_surfaces(shared_world, headers=_bearer(_pat("svc1", "svc@test.com"))))


def test_session_callers_that_are_not_alone_receive_nothing(shared_world):
    from app.auth.access import mint_channel_session_jwt
    from src.repositories import agents_repo

    w = shared_world
    theirs = agents_repo().create(id="theirs", owner_user_id="other1", name="Theirs", slug="theirs")
    theirs_id = theirs["id"] if isinstance(theirs, dict) else "theirs"
    on_their_agent = _session("Max@test.com", agent_id=theirs_id)
    channel = _session("Max@test.com", origin="channel", surface=Surface.CHANNEL)
    slack_thread = _session("Max@test.com", origin="slack_thread", surface=Surface.SLACK_THREAD)
    slack_dm = _session("Max@test.com", origin="slack_dm", surface=Surface.SLACK_DM)
    cos = _session("Max@test.com", origin="cos_thread")
    callers = {
        "someone else's agent": _session_token("Max@test.com", on_their_agent.id),
        "chat channel principal": mint_channel_session_jwt(channel.id, "turn-1", 1),
        "slack channel thread": _session_token("Max@test.com", slack_thread.id),
        "slack direct message": _session_token("Max@test.com", slack_dm.id),
        "agent to agent origin": _session_token("Max@test.com", cos.id),
    }
    for name, token in callers.items():
        answers = _surfaces(w, headers=_bearer(token))
        try:
            _assert_receives_nothing(answers)
        except AssertionError as exc:
            raise AssertionError(f"{name}: {exc}") from exc
    for session in (on_their_agent, slack_dm, cos):
        from src.repositories import chat_session_repo

        assert chat_session_repo().get_session(session.id).private_since is None


def test_the_first_shared_read_makes_the_reader_s_conversation_private(shared_world):
    from src.repositories import chat_session_repo

    session = _session("Max@test.com")
    headers = _bearer(_session_token("Max@test.com", session.id))

    empty = shared_world.client.get("/api/v1/me/shared-knowledge/search", params={"q": "nomatchword"}, headers=headers)
    assert empty.status_code == 200 and empty.json()["results"] == []
    assert chat_session_repo().get_session(session.id).private_since is None

    read = shared_world.client.get(f"/api/v1/me/shared-knowledge/analyst@test.com/files/{PLAN}", headers=headers)
    assert read.status_code == 200 and SHARED_WORD in read.text
    marked = chat_session_repo().get_session(session.id)
    assert marked.private_since is not None and marked.knowledge_repository_touched_at is not None
    assert chat_session_repo().shared_reads(session.id) == {"analyst1": [PLAN]}


def test_links_to_unshared_notes_show_their_text_never_their_path(shared_world):
    headers = _bearer(shared_world.readers.max)
    read = shared_world.client.get(f"/api/v1/me/shared-knowledge/analyst@test.com/files/{PLAN}", headers=headers)
    search = shared_world.client.get("/api/v1/me/shared-knowledge/search", params={"q": SHARED_WORD}, headers=headers)
    assert read.status_code == 200 and search.status_code == 200

    _assert_no_hidden_path(read)
    _assert_no_hidden_path(search)
    body = read.json()
    assert "Zdeněk Šrotýř" in body["text"] and "the folder note" in body["text"]
    assert "[[knowledge-base/projects/agnes/design|the design]]" in body["text"]
    assert "[the docs](https://example.com/a/b.md)" in body["text"]
    assert body["frontmatter"]["participants"] == ["Zdeněk Šrotýř"]
    assert body["frontmatter"]["related"] == "sam"


def test_a_name_never_reaches_a_hidden_note_and_names_every_visible_match(shared_world):
    w = shared_world
    headers = _bearer(w.readers.max)

    def read(target: str):
        return w.client.get(f"/api/v1/me/shared-knowledge/analyst@test.com/files/{target}", headers=headers)

    missing = read("no-such-note")
    assert missing.status_code == 404
    for target in ("secret", "impossible", "people/sam", "zdenek", "knowledge-base/people/zdenek", "outside"):
        hidden = read(target)
        assert (hidden.status_code, hidden.json()) == (404, missing.json()), (target, hidden.text)

    twin = "knowledge-base/projects/agnes/sub/design.md"
    head = _commit(w.work, {twin: "# Another design\n"}, "twin")
    assert b"ok refs/heads/main" in _push(w, w.tokens.owner, w.head, head).content
    _index_owner()
    from src.repositories import chat_session_repo

    session = _session("Max@test.com")
    both = w.client.get(
        "/api/v1/me/shared-knowledge/analyst@test.com/files/design",
        headers=_bearer(_session_token("Max@test.com", session.id)),
    )
    assert both.status_code == 409 and both.json()["detail"]["candidates"] == [DESIGN, twin], both.text
    assert chat_session_repo().get_session(session.id).private_since is not None


def test_a_group_member_reads_and_a_former_member_does_not(shared_world):
    from src.repositories import user_group_members_repo

    w = shared_world
    assert all(r.status_code == 200 for r in _surfaces(w, headers=_bearer(w.readers.former)).values())
    assert _surfaces(w, headers=_bearer(w.readers.teammate))["read"].status_code == 200

    user_group_members_repo().remove_member("former1", w.team)
    _assert_receives_nothing(_surfaces(w, headers=_bearer(w.readers.former)))
    assert _surfaces(w, headers=_bearer(w.readers.teammate))["read"].status_code == 200

    user_group_members_repo().remove_member("analyst1", w.team)
    _assert_receives_nothing(_surfaces(w, headers=_bearer(w.readers.teammate)))


def test_a_role_group_never_admits_and_a_named_admin_reads_as_a_person(shared_world):
    w = shared_world
    from src.repositories import user_groups_repo

    admin_group = f"group:{user_groups_repo().get_by_name('Admin')['id']}"
    assert RepositoryReader.shared("named_admin", "analyst1").principals == ("person:named-admin@test.com",)
    assert admin_group not in RepositoryReader.shared("admin1", "analyst1").principals
    _assert_receives_nothing(_surfaces(w, headers=_bearer(w.tokens.admin)))
    assert _surfaces(w, headers=_bearer(w.readers.named_admin))["read"].status_code == 200


def test_org_scope_admits_nobody(shared_world):
    w = shared_world
    head = _commit(
        w.work, {".scout-state/privacy-policy.json": _policy([]).replace('"scope": []', '"scope": "org"')}, "org"
    )
    assert b"ok refs/heads/main" in _push(w, w.tokens.owner, w.head, head).content
    _index_owner()
    _assert_receives_nothing(_surfaces(w, headers=_bearer(w.readers.max)))


def test_a_deactivated_reader_and_a_deactivated_owner_admit_nobody(shared_world):
    from src.repositories import users_repo

    w = shared_world
    assert RepositoryReader.shared("max1", "analyst1").principals
    users_repo().update("max1", active=False)
    assert RepositoryReader.shared("max1", "analyst1").principals == ()
    users_repo().update("max1", active=True)
    users_repo().update("analyst1", active=False)
    assert RepositoryReader.shared("max1", "analyst1").principals == ()
    users_repo().update("analyst1", active=True)
    assert w.head


def test_after_unshare_and_a_sync_the_next_read_answers_404_before_the_index_runs(shared_world):
    w = shared_world
    headers = _bearer(w.readers.max)
    assert _surfaces(w, headers=headers)["read"].status_code == 200

    narrowed = [p for p in w.scope if p != "person:max@test.com"]
    head = _commit(w.work, {".scout-state/privacy-policy.json": _policy(narrowed)}, "unshare")
    assert b"ok refs/heads/main" in _push(w, w.tokens.owner, w.head, head).content

    assert _surfaces(w, headers=headers)["read"].status_code == 404
    _index_owner()
    _assert_receives_nothing(_surfaces(w, headers=headers))
    assert _surfaces(w, headers=_bearer(w.readers.teammate))["read"].status_code == 200


def test_a_note_turned_private_leaves_the_share_at_the_next_sync(shared_world):
    w = shared_world
    headers = _bearer(w.readers.max)
    head = _commit(w.work, {DESIGN: f"---\nvisibility: private\n---\n# Design\n\n{SHARED_WORD}\n"}, "private")
    assert b"ok refs/heads/main" in _push(w, w.tokens.owner, w.head, head).content

    design = w.client.get(f"/api/v1/me/shared-knowledge/analyst@test.com/files/{DESIGN}", headers=headers)
    search = w.client.get("/api/v1/me/shared-knowledge/search", params={"q": SHARED_WORD}, headers=headers)
    assert design.status_code == 404
    assert {hit["path"] for hit in search.json()["results"]} == {PLAN}


def test_a_recipient_finds_a_shared_note_by_a_czech_word(shared_world):
    w = shared_world
    head = _commit(
        w.work, {DESIGN: "---\ntype: project\n---\n# Design\n\nPříloha ke smlouvě o nájmu čeká na podpis.\n"}, "czech"
    )
    assert b"ok refs/heads/main" in _push(w, w.tokens.owner, w.head, head).content
    _index_owner()

    search = w.client.get(
        "/api/v1/me/shared-knowledge/search", params={"q": "smlouvě nájmu"}, headers=_bearer(w.readers.max)
    )
    assert {hit["path"] for hit in search.json()["results"]} == {DESIGN}


def test_an_unknown_owner_and_one_who_shares_nothing_answer_alike(shared_world):
    w = shared_world
    headers = _bearer(w.readers.max)
    unknown = w.client.get("/api/v1/me/shared-knowledge/nobody@test.com/files/a.md", headers=headers)
    nothing = w.client.get("/api/v1/me/shared-knowledge/other@test.com/files/a.md", headers=headers)
    assert unknown.status_code == nothing.status_code == 404
    assert unknown.json() == nothing.json()
    assert unknown.json()["detail"]["code"] == "owner_not_found"
    unshared = w.client.get(
        "/api/v1/me/shared-knowledge/analyst@test.com/files/knowledge-base/people/sam.md", headers=headers
    )
    missing = w.client.get(
        "/api/v1/me/shared-knowledge/analyst@test.com/files/knowledge-base/people/none.md", headers=headers
    )
    assert unshared.status_code == missing.status_code == 404 and unshared.json() == missing.json()


def test_the_audit_records_paths_and_never_the_query(shared_world):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    w = shared_world
    headers = _bearer(w.readers.max)
    w.client.get("/api/v1/me/shared-knowledge/search", params={"q": SHARED_WORD}, headers=headers)
    w.client.get(f"/api/v1/me/shared-knowledge/analyst@test.com/files/{PLAN}", headers=headers)
    with get_engine().connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT action, params FROM audit_log WHERE action LIKE 'knowledge_repository.shared_%' ORDER BY timestamp"
            )
        ).all()
    by_action = {row[0]: (row[1] if isinstance(row[1], dict) else json.loads(row[1])) for row in rows}
    assert SHARED_WORD not in json.dumps(by_action)
    searched = by_action["knowledge_repository.shared_searched"]
    assert searched["owner_user_id"] == "analyst1" and searched["reader_user_id"] == "max1"
    assert {hit["path"] for hit in searched["hits"]} == {PLAN, DESIGN}
    assert searched["query_hash"]
    read = by_action["knowledge_repository.shared_read"]
    assert read["path"] == PLAN and read["admitted_by"] == "person:max@test.com"


def test_the_tools_are_listed_only_for_someone_with_shared_notes(shared_world):
    from app.api.shared_knowledge import caller_has_shared_notes

    w = shared_world
    assert caller_has_shared_notes(w.readers.max)
    assert not caller_has_shared_notes(w.tokens.other)
    assert not caller_has_shared_notes(w.tokens.owner)
    assert not caller_has_shared_notes(w.tokens.agent)
    own_chat = _session("Max@test.com")
    dm = _session("Max@test.com", origin="slack_dm", surface=Surface.SLACK_DM)
    assert caller_has_shared_notes(_session_token("Max@test.com", own_chat.id))
    assert not caller_has_shared_notes(_session_token("Max@test.com", dm.id))


def test_the_switch_off_answers_404_and_hides_the_tools(shared_world, tmp_path):
    from app import instance_config
    from app.api.shared_knowledge import caller_has_shared_notes

    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump({"knowledge_repository": {"enabled": True, "include_groups": ["Scouts"]}})
    )
    instance_config._instance_config = None
    w = shared_world
    answers = _surfaces(w, headers=_bearer(w.readers.max))
    assert {r.status_code for r in answers.values()} == {404}
    assert answers["list"].json()["detail"]["code"] == "knowledge_repository_sharing_disabled"
    assert not caller_has_shared_notes(w.readers.max)


def test_an_owner_who_left_the_rollout_group_shares_nothing(shared_world):
    from src.repositories import user_group_members_repo, user_groups_repo

    w = shared_world
    scouts = user_groups_repo().get_by_name("Scouts")
    user_group_members_repo().remove_member("analyst1", scouts["id"])
    _assert_receives_nothing(_surfaces(w, headers=_bearer(w.readers.max)))
    assert _git(w.work, "rev-parse", "HEAD")


def test_a_note_with_a_value_yaml_cannot_build_does_not_break_the_index(shared_world):
    from src.knowledge_repository.privacy import Unparseable, parse_frontmatter

    with pytest.raises(Unparseable):
        parse_frontmatter("---\ndate: 2026-13-45\n---\n")
    with pytest.raises(Unparseable):
        parse_frontmatter("---\nn: !!bool foo\n---\n")
    from src.repositories import knowledge_repository_index_repo

    row = knowledge_repository_index_repo().file(
        reader=RepositoryReader.owner("analyst1"), path="knowledge-base/projects/agnes/impossible.md"
    )
    assert row["visibility"] == "private" and row["label"]["warnings"] == ["frontmatter-unparseable"]
    owner_read = shared_world.client.get(
        "/api/me/knowledge-repository/files/knowledge-base/projects/agnes/impossible.md",
        headers=_bearer(shared_world.tokens.owner),
    )
    assert owner_read.status_code == 200


def test_a_repository_labelled_by_an_earlier_classifier_shares_without_a_new_push(shared_world):
    import sqlalchemy as sa

    from src.knowledge_repository.indexer import JOB_KIND, run, run_relabel_sweep
    from src.repositories import jobs_repo, knowledge_repository_index_repo

    with knowledge_repository_index_repo()._engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE knowledge_repository_files SET federation_scope = 'none', "
                "label = jsonb_set(jsonb_set(label, '{classifier_version}', '2'), '{federation_scope}', '[]')"
            )
        )
        conn.execute(sa.text("DELETE FROM jobs WHERE kind = :kind"), {"kind": JOB_KIND})
    search = {"params": {"q": SHARED_WORD}, "headers": _bearer(shared_world.readers.max)}

    assert shared_world.client.get("/api/v1/me/shared-knowledge/search", **search).json()["results"] == []
    assert jobs_repo().list_by_idempotency_prefix(f"{JOB_KIND}:analyst1") == []
    assert run_relabel_sweep({}) == {"status": "ok", "queued": 1}
    job = jobs_repo().list_by_idempotency_prefix(f"{JOB_KIND}:analyst1")[0]
    assert job["payload_json"] == {"user_id": "analyst1"}

    assert run(job["payload_json"])["status"] == "indexed"
    results = shared_world.client.get("/api/v1/me/shared-knowledge/search", **search).json()["results"]
    assert PLAN in {hit["path"] for hit in results}
    assert run_relabel_sweep({}) == {"status": "ok", "queued": 0}
    assert _index_owner()["status"] == "current"


def test_the_shared_gate_refuses_a_channel_principal_on_its_own(shared_world):
    from fastapi import HTTPException, Request

    from app.api.shared_knowledge import shared_caller
    from app.auth.session_principal import ChannelPrincipal

    session = _session("Max@test.com")
    request = Request({"type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": []})
    channel = ChannelPrincipal(
        session_id=session.id,
        channel_id="channel-1",
        thread_id="thread-1",
        agent_id="helper",
        member_user_ids=("max1",),
        turn_id="turn-1",
        attempt=1,
        actor_user_id="max1",
        intersection={},
    )
    with pytest.raises(HTTPException) as refused:
        shared_caller(request, user=channel)
    assert refused.value.status_code == 404


def test_search_does_not_match_words_only_a_hidden_link_target_holds(shared_world):
    w = shared_world
    headers = _bearer(w.readers.max)
    for word in ("people", "zdenek"):
        probe = w.client.get("/api/v1/me/shared-knowledge/search", params={"q": word}, headers=headers)
        assert probe.status_code == 200 and probe.json()["results"] == [], (word, probe.text)
    kept = w.client.get("/api/v1/me/shared-knowledge/search", params={"q": "design"}, headers=headers)
    assert {hit["path"] for hit in kept.json()["results"]} == {PLAN, DESIGN}


def test_a_shadow_replay_never_calls_the_shared_tools():
    import asyncio
    from types import SimpleNamespace as NS

    from app.chat.run_shadow import ShadowGate

    gate = ShadowGate.__new__(ShadowGate)
    gate.state = NS(write_attempts=0)
    tool = NS(tool_def=NS(metadata={"read_only": True}))
    for name in ("shared_with_me", "shared_knowledge_search", "shared_knowledge_read"):
        with pytest.raises(Exception, match=name):
            asyncio.run(gate.call_tool(name, {}, None, tool))
    assert gate.state.write_attempts == 3


def test_shared_note_search_never_reaches_a_configured_embedding_endpoint(shared_world, embedding_endpoint):
    served, _ = embedding_endpoint
    from src.ingest.embeddings import embed_texts

    assert embed_texts(["probe"]) is not None and len(served["requests"]) == 1
    served["requests"].clear()

    answer = shared_world.client.get(
        "/api/v1/me/shared-knowledge/search",
        params={"q": SHARED_WORD},
        headers=_bearer(shared_world.readers.max),
    )

    assert answer.status_code == 200 and answer.json()["results"]
    assert served["requests"] == []
