from __future__ import annotations

import json
import threading
import time
import types
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
READER_BASE = f"https://{HOST}"
OWNER, BOB, CAROL = "analyst1", "bob1", "carol1"
EMAILS = {OWNER: "analyst@test.com", BOB: "bob@test.com", CAROL: "carol@test.com"}
MARKER = "Zanzibar quarterly marker"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setattr("app.api.sharing.notify_new_grantees", lambda *a, **k: None)


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("artifact access ends are Postgres-only (A3 ratchet)")
    from app.artifacts.reader_auth import VIEWER_COOKIE
    from app.auth.jwt import create_access_token
    from src.artifacts.secrets import mint_viewer_cookie
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    for uid in (BOB, CAROL):
        users_repo().create(id=uid, email=EMAILS[uid], name=uid)
    groups = {}
    for key, member in (("g1", BOB), ("g2", CAROL)):
        groups[key] = user_groups_repo().create(name=f"ends-{key}")["id"]
        user_group_members_repo().add_member(member, groups[key], source="test")
        user_group_members_repo().add_member(OWNER, groups[key], source="test")
    client = seeded_app_both["client"]
    tokens = {uid: {"Authorization": f"Bearer {create_access_token(uid, EMAILS[uid])}"} for uid in (OWNER, BOB, CAROL)}
    tokens["admin"] = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    readers = {}
    for uid in (BOB, CAROL):
        reader = TestClient(client.app, base_url=READER_BASE, follow_redirects=False)
        reader.cookies.set(f"__Host-{VIEWER_COOKIE}", mint_viewer_cookie(uid, HOST), domain=HOST)
        readers[uid] = reader
    anonymous = TestClient(client.app, base_url=READER_BASE, follow_redirects=False)
    return types.SimpleNamespace(client=client, tokens=tokens, groups=groups, readers=readers, anonymous=anonymous)


def _sql(statement: str, **params) -> None:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def _make(world, **columns) -> dict:
    created = world.client.post(
        "/api/artifacts",
        json={"markdown": f"# Report\n\n{MARKER}\n", "title": "Ends report"},
        headers=world.tokens[OWNER],
    )
    assert created.status_code == 201, created.text
    artifact = created.json()
    if columns:
        sets = ", ".join(f"{name} = :{name}" for name in columns)
        _sql(f"UPDATE artifacts SET {sets} WHERE id = :id", id=artifact["id"], **columns)
    return artifact


def _share(world, artifact: dict, **body) -> None:
    response = world.client.put(f"/api/sharing/artifact/{artifact['id']}", json=body, headers=world.tokens[OWNER])
    assert response.status_code == 200, response.text


def _end(artifact: dict, kind: str, target_id: str = "", *, elapsed: bool = True) -> None:
    from src.repositories import artifact_access_ends_repo

    moment = datetime.now(UTC) + (timedelta(minutes=-5) if elapsed else timedelta(days=1))
    artifact_access_ends_repo().set(artifact["id"], kind, target_id, moment, set_by=OWNER)


def _api(world, artifact: dict, user: str) -> int:
    return world.client.get(f"/api/artifacts/{artifact['id']}", headers=world.tokens[user]).status_code


def _listed(world, user: str, query: str = "Ends report") -> set[str]:
    response = world.client.get(f"/api/artifacts?q={query}&limit=100", headers=world.tokens[user])
    assert response.status_code == 200, response.text
    return {row["id"] for row in response.json()["data"]}


def _user(uid: str) -> dict:
    return {"id": uid, "email": EMAILS[uid], "is_admin": False}


def test_a_passed_public_end_closes_the_link_to_anonymous_and_ungranted_readers_but_not_to_grantees(world):
    artifact = _make(world, visibility="public")
    share = artifact["share_id"]
    _share(world, artifact, group_ids=[world.groups["g2"]])
    assert MARKER in world.anonymous.get(f"/p/{share}").text
    assert world.readers[BOB].get(f"/p/{share}").status_code == 200

    _end(artifact, "public_link")

    closed = world.anonymous.get(f"/p/{share}")
    assert closed.status_code != 200 and MARKER not in closed.text
    assert world.readers[BOB].get(f"/p/{share}").status_code == 404
    assert world.readers[CAROL].get(f"/p/{share}").status_code == 200
    assert _api(world, artifact, BOB) == 404
    assert _api(world, artifact, CAROL) == 200
    assert _api(world, artifact, OWNER) == 200


def test_a_public_end_in_the_future_changes_nothing_anywhere(world):
    artifact = _make(world, visibility="public")
    _share(world, artifact, group_ids=[world.groups["g1"]], users=[{"email": EMAILS[CAROL], "level": "read"}])
    _end(artifact, "public_link", elapsed=False)
    _end(artifact, "group", world.groups["g1"], elapsed=False)
    _end(artifact, "user", CAROL, elapsed=False)
    assert MARKER in world.anonymous.get(f"/p/{artifact['share_id']}").text
    assert world.readers[BOB].get(f"/p/{artifact['share_id']}").status_code == 200
    assert _api(world, artifact, BOB) == 200
    assert _api(world, artifact, CAROL) == 200
    assert artifact["id"] in _listed(world, BOB) and artifact["id"] in _listed(world, CAROL)


def test_a_public_end_does_not_wake_a_stored_everyone_audience(world):
    artifact = _make(world, visibility="public", instance_audience="everyone")
    assert world.readers[BOB].get(f"/p/{artifact['share_id']}").status_code == 200
    _end(artifact, "public_link")
    assert _api(world, artifact, BOB) == 404
    assert world.readers[BOB].get(f"/p/{artifact['share_id']}").status_code == 404
    assert artifact["id"] not in _listed(world, BOB)


def test_the_public_snapshot_gate_and_the_engagement_link_close_with_the_link(world):
    from app.artifacts.reader_auth import public_snapshot_allowed
    from src.artifacts import engagement
    from src.repositories import artifacts_repo

    artifact = _make(
        world,
        visibility="public",
        data_mode="shared",
        public_snapshot_allowed=True,
        readership_enabled=True,
    )
    live = artifacts_repo().get(artifact["id"])
    assert public_snapshot_allowed(live) and engagement.link_open(live)
    _end(artifact, "public_link")
    ended = artifacts_repo().get(artifact["id"])
    assert not public_snapshot_allowed(ended)
    assert not engagement.link_open(ended)


def test_an_anonymous_asset_token_stops_working_when_the_link_ends(world, monkeypatch):
    from app.artifacts import asset_delivery
    from src.repositories import artifacts_repo

    artifact = _make(world, visibility="public")
    row = artifacts_repo().get(artifact["id"])
    claims = {
        "art": row["id"],
        "h": "a" * 64,
        "gen": row["share_generation"],
        "sub": "",
        "pep": row["password_epoch"],
        "pg": "page",
        "rev": 1,
    }
    monkeypatch.setattr(asset_delivery, "read_asset_token", lambda token, host: claims)
    monkeypatch.setattr(
        "src.repositories.artifact_assets_repo", lambda: types.SimpleNamespace(readable=lambda *a, **k: True)
    )
    assert asset_delivery._by_token(None, row["share_id"], "a" * 64, "token") is not None
    _end(artifact, "public_link")
    assert asset_delivery._by_token(None, row["share_id"], "a" * 64, "token") is None


def test_the_agent_read_surfaces_lose_the_public_fallback(world):
    from app.artifacts.access import agent_read_level, sandbox_read_level
    from src.repositories import artifacts_repo

    artifact = _make(world, visibility="public")
    row = artifacts_repo().get(artifact["id"])
    assert agent_read_level(_user(BOB), row, row["share_id"]) == "read"
    _end(artifact, "public_link")
    ended = artifacts_repo().get(artifact["id"])
    assert agent_read_level(_user(BOB), ended, ended["share_id"]) is None
    assert sandbox_read_level(_user(BOB), ended, ended["share_id"]) is None


def test_reader_space_members_and_the_space_map_label_follow_the_end(world):
    from starlette.requests import Request

    from app.artifacts import space_map_reader
    from app.artifacts.reader_auth import ReaderContext, resolve_space_members
    from src.repositories import artifacts_repo

    parent = _make(world, visibility="public")
    member = _make(world, visibility="public")
    repo = artifacts_repo()
    parent_row = repo.get(parent["id"])
    context = ReaderContext(artifact=parent_row, actor={"id": BOB, "level": "read"}, level="read", user=_user(BOB))
    request = Request({"type": "http", "method": "GET", "headers": [], "path": "/", "query_string": b""})
    assert set(resolve_space_members(request, context, {member["id"]: repo.get(member["id"])}, repo=repo)) == {
        member["id"]
    }

    _sql("UPDATE artifacts SET password_hash = 'x' WHERE id = :id", id=member["id"])
    locked = repo.get_many_with_heads([member["id"]])
    assert space_map_reader._authorize(request, context)(locked)[member["id"]].reason == "password"

    _end(member, "public_link")
    assert resolve_space_members(request, context, {member["id"]: repo.get(member["id"])}, repo=repo) == {}
    ended = repo.get_many_with_heads([member["id"]])
    assert space_map_reader._authorize(request, context)(ended)[member["id"]].reason == "no_access"


def test_a_passed_group_end_covers_both_layers_everywhere(world):
    artifact = _make(world)
    g1 = world.groups["g1"]
    _share(world, artifact, group_ids=[g1], levels={g1: "manage"})
    assert _api(world, artifact, BOB) == 200 and artifact["id"] in _listed(world, BOB)

    _end(artifact, "group", g1)

    assert _api(world, artifact, BOB) == 404
    assert artifact["id"] not in _listed(world, BOB)
    assert world.readers[BOB].get(f"/p/{artifact['share_id']}/meta").status_code == 404
    facets = world.client.get("/api/artifacts/facets?q=Ends report", headers=world.tokens[BOB])
    assert facets.json()["total"] == 0
    from app.artifacts.access import readable_artifact_ids

    assert artifact["id"] not in readable_artifact_ids(_user(BOB))


def test_a_passed_person_end_closes_the_direct_share(world):
    artifact = _make(world)
    _share(world, artifact, users=[{"email": EMAILS[CAROL], "level": "manage"}])
    assert _api(world, artifact, CAROL) == 200
    _end(artifact, "user", CAROL)
    assert _api(world, artifact, CAROL) == 404
    assert artifact["id"] not in _listed(world, CAROL)


def test_everyone_ends_through_the_column_the_scope_grant_and_a_carrier_group_member(world):
    from src.grant_scopes import carrier_group_id
    from src.repositories import user_group_members_repo

    column = _make(world, visibility="instance", instance_audience="everyone")
    scoped = _make(world)
    _share(world, scoped, group_ids=["everyone"])
    for artifact in (column, scoped):
        assert _api(world, artifact, BOB) == 200
    user_group_members_repo().add_member(BOB, carrier_group_id(), source="test")
    for artifact in (column, scoped):
        assert _api(world, artifact, BOB) == 200
        _end(artifact, "everyone")
        assert _api(world, artifact, BOB) == 404, artifact["id"]
        assert artifact["id"] not in _listed(world, BOB)
        assert _api(world, artifact, OWNER) == 200


def test_ending_one_path_leaves_the_persons_other_paths_open(world):
    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo

    artifact = _make(world)
    g1 = world.groups["g1"]
    _share(world, artifact, group_ids=[g1], levels={g1: "manage"}, users=[{"email": EMAILS[BOB], "level": "read"}])
    _end(artifact, "group", g1)
    assert effective_level(_user(BOB), artifacts_repo().get(artifact["id"])) == "read"
    assert _api(world, artifact, BOB) == 200
    _end(artifact, "user", BOB)
    assert _api(world, artifact, BOB) == 404


def test_the_owner_keeps_every_level_whatever_ends(world):
    artifact = _make(world, visibility="public", instance_audience="everyone")
    _share(
        world, artifact, group_ids=[world.groups["g1"], "everyone"], users=[{"email": EMAILS[CAROL], "level": "read"}]
    )
    for kind, target in (("public_link", ""), ("everyone", ""), ("group", world.groups["g1"]), ("user", CAROL)):
        _end(artifact, kind, target)
    assert _api(world, artifact, OWNER) == 200
    assert artifact["id"] in _listed(world, OWNER)
    assert (
        world.client.put(
            f"/api/sharing/artifact/{artifact['id']}", json={"group_ids": []}, headers=world.tokens[OWNER]
        ).status_code
        == 200
    )


def test_an_ended_editor_grant_loses_manager_metadata_in_the_list(world):
    artifact = _make(world)
    g1 = world.groups["g1"]
    _share(world, artifact, group_ids=[g1], levels={g1: "manage"}, users=[{"email": EMAILS[BOB], "level": "read"}])
    row = next(r for r in world.client.get("/api/artifacts?q=Ends report", headers=world.tokens[BOB]).json()["data"])
    assert row["capabilities"]["edit"] is True
    _end(artifact, "group", g1)
    row = next(r for r in world.client.get("/api/artifacts?q=Ends report", headers=world.tokens[BOB]).json()["data"])
    assert row["capabilities"]["edit"] is False


def test_the_access_label_counts_only_targets_that_have_not_ended(world):
    public = _make(world, visibility="public", instance_audience="everyone")
    shared = _make(world)
    _share(world, shared, group_ids=[world.groups["g1"]])

    def label(artifact):
        rows = world.client.get("/api/artifacts?q=Ends report&limit=100", headers=world.tokens[OWNER]).json()["data"]
        return next(r for r in rows if r["id"] == artifact["id"])["access_label"]

    assert label(public) == "public" and label(shared) == "selected"
    _end(public, "public_link")
    _end(shared, "group", world.groups["g1"])
    assert label(public) == "only_owner"
    assert label(shared) == "only_owner"


def test_the_reads_report_each_end_and_whether_it_has_passed(world):
    artifact = _make(world, visibility="public")
    g1 = world.groups["g1"]
    _share(world, artifact, group_ids=[g1, "everyone"], users=[{"email": EMAILS[CAROL], "level": "read"}])
    _end(artifact, "group", g1)
    _end(artifact, "everyone", elapsed=False)
    _end(artifact, "user", CAROL)
    _end(artifact, "public_link", elapsed=False)

    state = world.client.get(f"/api/sharing/artifact/{artifact['id']}", headers=world.tokens[OWNER]).json()
    assert state["group_ends"][g1]["ended"] is True
    assert state["group_ends"]["everyone"]["ended"] is False
    assert state["group_ends"]["everyone"]["ends_at"]
    assert state["users"][0]["ended"] is True and state["users"][0]["ends_at"]
    detail = world.client.get(f"/api/artifacts/{artifact['id']}", headers=world.tokens[OWNER]).json()
    assert detail["public_link_ended"] is False and detail["public_link_ends_at"]
    assert detail["everyone_ended"] is False and detail["everyone_ends_at"]


def test_a_cover_is_not_cached_while_any_end_date_is_set(world):
    artifact = _make(world)
    plain = world.client.get(f"/api/artifacts/{artifact['id']}/cover", headers=world.tokens[OWNER])
    assert plain.status_code == 200 and "max-age=300" in plain.headers["cache-control"]
    _end(artifact, "group", world.groups["g1"], elapsed=False)
    guarded = world.client.get(f"/api/artifacts/{artifact['id']}/cover", headers=world.tokens[OWNER])
    assert guarded.headers["cache-control"] == "private, no-store"


def test_a_watch_answer_is_relayed_only_while_every_source_is_still_readable(world, monkeypatch):
    from app.artifacts import watch_delivery

    first, second = _make(world), _make(world)
    for artifact, group in ((first, "g1"), (second, "g1")):
        _share(world, artifact, group_ids=[world.groups[group]])
    delivered: list[str] = []
    channel = {"id": "chan", "user_id": BOB, "name": "Watch", "deliver_to": "agnes"}
    job = {"payload_json": {"metadata": {"artifact_ids": [first["id"], second["id"]]}, "result": {"answer": "hi"}}}
    monkeypatch.setattr(watch_delivery, "_repo", lambda: types.SimpleNamespace(get_channel=lambda cid: channel))
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: types.SimpleNamespace(get=lambda jid: job))
    monkeypatch.setattr(watch_delivery, "notify_in_app", lambda user_id, payload: delivered.append(user_id) or True)
    payload = {"channel_id": "chan", "job_id": "job", "status": "completed"}

    assert watch_delivery.relay_agent_result_outcome(payload) == watch_delivery.RELAY_DELIVERED
    _end(second, "group", world.groups["g1"])
    delivered.clear()
    assert watch_delivery.relay_agent_result_outcome(payload) == watch_delivery.RELAY_PERMANENT
    assert delivered == []
    failed = {**payload, "status": "failed"}
    assert watch_delivery.relay_agent_result_outcome(failed) == watch_delivery.RELAY_DELIVERED
    assert delivered == [BOB]


def test_a_watch_answer_without_recorded_sources_arrives_without_its_content(world, monkeypatch):
    from app.artifacts import watch_delivery

    sent: list[str] = []
    channel = {"id": "chan", "user_id": BOB, "name": "Watch", "deliver_to": "agnes"}
    job = {"payload_json": {"metadata": {"trigger": "artifact_watch"}, "result": {"answer": "secret figures"}}}
    monkeypatch.setattr(watch_delivery, "_repo", lambda: types.SimpleNamespace(get_channel=lambda cid: channel))
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: types.SimpleNamespace(get=lambda jid: job))
    monkeypatch.setattr(watch_delivery, "notify_in_app", lambda user_id, payload: sent.append(repr(payload)) or True)

    outcome = watch_delivery.relay_agent_result_outcome({"channel_id": "chan", "job_id": "job", "status": "completed"})

    assert outcome == watch_delivery.RELAY_DELIVERED
    assert len(sent) == 1 and "secret figures" not in sent[0] and "open the session" in sent[0]


def test_the_schema_refuses_rows_that_name_no_real_target(world):
    artifact = _make(world)
    base = {
        "a": artifact["id"],
        "e": datetime.now(UTC) + timedelta(days=1),
        "s": "00000000-0000-4000-8000-000000000001",
    }
    bad = (
        ("group", ""),
        ("user", ""),
        ("public_link", "someone"),
        ("everyone", "g"),
        ("team", "g"),
    )
    from src.repositories import artifacts_repo

    for kind, target in bad:
        with pytest.raises(sa.exc.IntegrityError), artifacts_repo().engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_access_ends (artifact_id, target_kind, target_id, ends_at, schedule_id) "
                    "VALUES (:a, :k, :t, :e, CAST(:s AS uuid))"
                ),
                {**base, "k": kind, "t": target},
            )
    with pytest.raises(sa.exc.IntegrityError), artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_access_ends (artifact_id, target_kind, target_id, ends_at, schedule_id) "
                "VALUES (:a, 'public_link', '', 'infinity', CAST(:s AS uuid))"
            ),
            base,
        )


def test_setting_the_same_end_twice_keeps_the_schedule_and_a_new_end_replaces_it(world):
    from src.repositories import artifact_access_ends_repo

    artifact = _make(world)
    repo = artifact_access_ends_repo()
    first = datetime.now(UTC) + timedelta(days=3)
    assert repo.set(artifact["id"], "public_link", "", first) is True
    schedule = repo.get(artifact["id"], "public_link")["schedule_id"]
    assert repo.set(artifact["id"], "public_link", "", first) is False
    assert repo.get(artifact["id"], "public_link")["schedule_id"] == schedule
    assert repo.set(artifact["id"], "public_link", "", first + timedelta(days=1)) is True
    assert repo.get(artifact["id"], "public_link")["schedule_id"] != schedule
    assert repo.delete(artifact["id"], "public_link") is True
    assert repo.get(artifact["id"], "public_link") is None


@pytest.mark.parametrize("kind", ["group", "everyone"])
def test_agents_and_co_sessions_lose_an_ended_grant_but_keep_a_live_one(world, kind):
    from app.artifacts.access import effective_level
    from app.artifacts.reader_auth import reader_level
    from app.auth.session_principal import AgentPrincipal, SessionPrincipal
    from src.agent_scope_intersection import identity_ids_for_type
    from src.grant_intersection import compute_grant_intersection
    from src.repositories import artifacts_repo

    artifact = _make(world)
    target = world.groups["g1"] if kind == "group" else "everyone"
    _share(world, artifact, group_ids=[target])

    def levels() -> list[str | None]:
        row = artifacts_repo().get(artifact["id"])
        agent = AgentPrincipal(
            session_id="s",
            agent_id="agt",
            owner_user_id=BOB,
            owner_email=EMAILS[BOB],
            intersection={"artifact": identity_ids_for_type(BOB, "artifact")},
        )
        co_session = SessionPrincipal(
            session_id="s",
            participant_user_ids=[BOB],
            participant_emails=[EMAILS[BOB]],
            intersection=compute_grant_intersection([EMAILS[BOB]]),
        )
        return [fn(p, row) for p in (agent, co_session) for fn in (effective_level, reader_level)]

    assert levels() == ["read"] * 4
    _end(artifact, kind, target if kind == "group" else "")
    assert levels() == [None] * 4


def test_a_loaded_artifact_decides_from_its_instant_not_from_a_stale_flag(world):
    from datetime import UTC, datetime, timedelta

    from app.artifacts.access import everyone_column_active, public_link_active
    from src.repositories import artifacts_repo

    public = artifacts_repo().get(_make(world, visibility="public")["id"])
    past = datetime.now(UTC) - timedelta(minutes=1)
    assert public_link_active(public)
    assert not public_link_active({**public, "public_link_ended": False, "public_link_ends_at": past})

    column = _make(world, visibility="instance", instance_audience="everyone")
    _end(column, "everyone")
    loaded = artifacts_repo().get(column["id"])
    loaded.pop("everyone_ends_at")
    assert not everyone_column_active({**loaded, "everyone_ended": None})
    assert not everyone_column_active({**loaded, "everyone_ended": False})


def test_the_reach_summary_producers_mark_ended_targets_and_the_card_drops_them(world):
    from app.artifacts.page_context import people_for
    from app.artifacts.reach_summary import reach_summary_for
    from app.web.artifact_page_state import artifact_shared_with
    from src.artifacts.service import service
    from src.repositories import artifacts_repo

    artifact = _make(world)
    g1 = world.groups["g1"]
    _share(world, artifact, group_ids=[g1], users=[{"email": EMAILS[CAROL], "level": "read"}])
    svc = service()
    assert [p["ended"] for p in people_for(svc, artifact["id"])] == [False]
    assert [g["ended"] for g in artifact_shared_with(artifacts_repo(), artifact["id"])] == [False]
    _end(artifact, "group", g1)
    _end(artifact, "user", CAROL)
    people = people_for(svc, artifact["id"])
    groups = artifact_shared_with(artifacts_repo(), artifact["id"])
    assert [p["ended"] for p in people] == [True] and [g["ended"] for g in groups] == [True]
    summary = reach_summary_for(
        artifacts_repo().get(artifact["id"]),
        svc=svc,
        viewer_id=OWNER,
        level="owner",
        owner_label="Owner",
        shared_with=groups,
        data_settings=None,
        people=people,
    )
    assert summary["who"]["text"] == "Only you"


@pytest.fixture
def viewer_switch(monkeypatch):
    import app.switches

    state = {"on": True}
    real = app.switches.switch_value
    monkeypatch.setattr(
        "app.switches.switch_value", lambda name: state["on"] if name == "artifact_viewer" else real(name)
    )
    return state


def _viewer(world, artifact: dict, include: str = "viewer") -> dict:
    response = world.client.get(f"/api/artifacts/{artifact['id']}?include={include}", headers=world.tokens[OWNER])
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("viewer_on", [True, False])
def test_the_viewer_sharing_mark_counts_only_access_that_has_not_ended(world, viewer_switch, viewer_on):
    viewer_switch["on"] = viewer_on
    g1, g2 = world.groups["g1"], world.groups["g2"]
    by_group, by_everyone, mixed = _make(world), _make(world), _make(world)
    column = _make(world, visibility="instance", instance_audience="everyone")
    public = _make(world, visibility="public")
    _share(world, by_group, group_ids=[g1])
    _share(world, by_everyone, group_ids=["everyone"])
    _share(
        world,
        mixed,
        group_ids=[g1, g2],
        users=[{"email": EMAILS[BOB], "level": "read"}, {"email": EMAILS[CAROL], "level": "read"}],
    )
    assert _viewer(world, by_group)["viewer"]["sharing"]["level"] == "groups"
    assert _viewer(world, by_everyone)["viewer"]["sharing"]["level"] == "everyone"
    assert _viewer(world, column)["viewer"]["sharing"]["level"] == "everyone"
    assert _viewer(world, public)["viewer"]["sharing"]["level"] == "public"

    _end(by_group, "group", g1)
    _end(by_everyone, "everyone")
    _end(column, "everyone")
    _end(public, "public_link")
    _end(mixed, "group", g2)
    _end(mixed, "user", CAROL)

    for artifact in (by_group, by_everyone, column, public):
        assert _viewer(world, artifact)["viewer"]["sharing"]["level"] == "private", artifact["id"]
    assert _viewer(world, mixed)["viewer"]["sharing"] == {"level": "groups", "groups": ["ends-g1"], "people": 1}


def test_the_viewer_reach_card_drops_a_person_whose_access_ended(world):
    artifact = _make(world)
    _share(world, artifact, users=[{"email": EMAILS[CAROL], "level": "read"}])
    assert _viewer(world, artifact, "settings")["settings"]["reach"]["who"]["text"] != "Only you"
    _end(artifact, "user", CAROL)
    body = _viewer(world, artifact, "settings")
    assert body["settings"]["reach"]["who"]["text"] == "Only you"
    assert body["viewer"]["sharing"]["level"] == "private"


def test_the_sharing_audience_follows_the_end(world):
    from app.services.library_sharing import artifact_audience

    column = _make(world, visibility="instance", instance_audience="everyone")
    public = _make(world, visibility="public")
    assert artifact_audience(column["id"]) == "everyone"
    assert artifact_audience(public["id"]) == "public_link"
    _end(column, "everyone")
    _end(public, "public_link")
    assert artifact_audience(column["id"]) is None
    assert artifact_audience(public["id"]) is None


def test_the_sharing_visibility_counts_only_targets_that_have_not_ended(world):
    from app.services.library_sharing import visibility_for

    by_group, by_person, by_everyone = _make(world), _make(world), _make(world)
    _share(world, by_group, group_ids=[world.groups["g1"]])
    _share(world, by_person, users=[{"email": EMAILS[CAROL], "level": "read"}])
    _share(world, by_everyone, group_ids=["everyone"])
    assert [visibility_for("artifact", a["id"]) for a in (by_group, by_person, by_everyone)] == [
        "shared",
        "shared",
        "workspace",
    ]
    _end(by_group, "group", world.groups["g1"])
    _end(by_person, "user", CAROL)
    _end(by_everyone, "everyone")
    assert [visibility_for("artifact", a["id"]) for a in (by_group, by_person, by_everyone)] == ["private"] * 3


def test_a_database_verdict_of_ended_is_not_reopened_by_a_slower_app_clock(world):
    from datetime import UTC, datetime, timedelta

    from app.artifacts.access import everyone_column_active, public_link_active
    from src.repositories import artifacts_repo

    soon = datetime.now(UTC) + timedelta(seconds=30)
    public = artifacts_repo().get(_make(world, visibility="public")["id"])
    assert not public_link_active({**public, "public_link_ended": True, "public_link_ends_at": soon})
    column = artifacts_repo().get(_make(world, visibility="instance", instance_audience="everyone")["id"])
    assert not everyone_column_active({**column, "everyone_ended": True, "everyone_ends_at": soon})


def test_an_unknown_verdict_with_no_instant_asks_the_database(world):
    from app.artifacts.access import everyone_column_active, public_link_active

    public = _make(world, visibility="public")
    column = _make(world, visibility="instance", instance_audience="everyone")
    _end(public, "public_link")
    _end(column, "everyone")
    bare_public = {"id": public["id"], "visibility": "public", "public_link_ends_at": None}
    bare_column = {
        "id": column["id"],
        "visibility": "instance",
        "instance_audience": "everyone",
        "everyone_ends_at": None,
    }
    for flag in ({}, {"public_link_ended": None}):
        assert not public_link_active({**bare_public, **flag})
    for flag in ({}, {"everyone_ended": None}):
        assert not everyone_column_active({**bare_column, **flag})


def _future(days: int = 2) -> datetime:
    return (datetime.now(UTC) + timedelta(days=days)).replace(microsecond=0)


def _put(world, artifact: dict, who: str = OWNER, **body):
    return world.client.put(f"/api/sharing/artifact/{artifact['id']}", json=body, headers=world.tokens[who])


def _stored(artifact: dict) -> dict:
    from src.repositories import artifact_access_ends_repo

    return {(r["target_kind"], r["target_id"]): r for r in artifact_access_ends_repo().list_for(artifact["id"])}


def _generation(artifact: dict) -> int:
    from src.repositories import artifacts_repo

    return int(artifacts_repo().get(artifact["id"])["share_generation"])


def _audits(artifact: dict, action: str) -> list[dict]:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action, limit=100)
    found = []
    for row in sorted(rows, key=lambda r: r["timestamp"]):
        if artifact["id"] not in (row.get("resource") or ""):
            continue
        params = row.get("params")
        found.append(json.loads(params) if isinstance(params, str) else params or {})
    return found


def _changes(artifact: dict, action: str) -> list[list[dict]]:
    return [a["end_changes"] for a in _audits(artifact, action) if a.get("end_changes")]


def _elapse(artifact: dict, kind: str, target_id: str = "") -> None:
    _sql(
        "UPDATE artifact_access_ends SET ends_at = clock_timestamp() - interval '1 minute' "
        "WHERE artifact_id = :a AND target_kind = :k AND target_id = :t",
        a=artifact["id"],
        k=kind,
        t=target_id,
    )


def _error(response) -> str:
    detail = response.json()["detail"]
    return detail["error"] if isinstance(detail, dict) else detail


def _wait_for_lock_waiter() -> None:
    from src.repositories import artifacts_repo

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        with artifacts_repo().engine.connect() as conn:
            waiting = conn.execute(
                sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
            ).scalar_one()
        if waiting:
            return
        time.sleep(0.05)
    raise AssertionError("the second write never waited on the reach lock")


def _pause_first(monkeypatch, module, attr: str) -> tuple[threading.Event, threading.Event]:
    real = getattr(module, attr)
    paused, go, latch, state = threading.Event(), threading.Event(), threading.Lock(), {"first": True}

    def hold(*args, **kwargs):
        with latch:
            first, state["first"] = state["first"], False
        if first:
            paused.set()
            assert go.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, attr, hold)
    return paused, go


def test_an_end_is_set_replaced_cleared_and_left_alone_when_omitted(world):
    artifact = _make(world)
    g1 = world.groups["g1"]
    first, second = _future(2), _future(5)
    bob = {"email": EMAILS[BOB], "level": "read"}

    response = _put(
        world,
        artifact,
        group_ids=[g1],
        users=[{**bob, "ends_at": first.isoformat()}],
        group_ends_at={g1: first.isoformat()},
    )
    assert response.status_code == 200, response.text
    state = response.json()
    assert datetime.fromisoformat(state["group_ends"][g1]["ends_at"]) == first
    assert datetime.fromisoformat(state["users"][0]["ends_at"]) == first
    kept = _stored(artifact)
    assert kept[("group", g1)]["ends_at"] == first and kept[("user", BOB)]["ends_at"] == first

    assert _put(world, artifact, group_ids=[g1], users=[bob]).status_code == 200
    untouched = _stored(artifact)
    assert untouched[("group", g1)]["schedule_id"] == kept[("group", g1)]["schedule_id"]
    assert untouched[("user", BOB)]["schedule_id"] == kept[("user", BOB)]["schedule_id"]

    assert _put(world, artifact, group_ends_at={g1: second.isoformat()}).status_code == 200
    replaced = _stored(artifact)
    assert replaced[("group", g1)]["ends_at"] == second
    assert replaced[("group", g1)]["schedule_id"] != kept[("group", g1)]["schedule_id"]
    assert replaced[("user", BOB)]["schedule_id"] == kept[("user", BOB)]["schedule_id"]

    assert _put(world, artifact, users=[{**bob, "ends_at": None}], group_ends_at={g1: None}).status_code == 200
    assert _stored(artifact) == {}
    assert _api(world, artifact, BOB) == 200


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("2030-01-01", "invalid_access_end"),
        ("2030-01-01T10:00:00", "invalid_access_end"),
        ("next tuesday", "invalid_access_end"),
        ("0001-01-01T00:00:00+01:00", "invalid_access_end"),
        ("past", "access_end_in_past"),
    ],
)
def test_a_date_without_an_offset_and_a_past_instant_are_refused_and_nothing_is_written(world, value, code):
    if value == "past":
        value = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    artifact = _make(world)
    response = _put(world, artifact, users=[{"email": EMAILS[BOB], "level": "read", "ends_at": value}])
    assert response.status_code == 422, response.text
    assert _error(response) == code
    assert _put(world, artifact, group_ends_at={world.groups["g1"]: value}).status_code == 422
    state = world.client.get(f"/api/sharing/artifact/{artifact['id']}", headers=world.tokens[OWNER]).json()
    assert state["users"] == []
    assert _stored(artifact) == {}


def test_an_end_needs_stored_access_to_end(world):
    artifact = _make(world)
    g2 = world.groups["g2"]
    soon = _future().isoformat()
    unshared = _put(world, artifact, group_ends_at={g2: soon})
    assert unshared.status_code == 422 and _error(unshared) == "access_end_without_access"
    nobody = _put(world, artifact, group_ends_at={"everyone": soon})
    assert nobody.status_code == 422 and _error(nobody) == "access_end_without_access"
    owner = _put(world, artifact, users=[{"email": EMAILS[OWNER], "level": "read", "ends_at": soon}])
    assert owner.status_code == 422 and _error(owner) == "access_end_without_access"
    assert _put(world, artifact, group_ends_at={g2: None}).status_code == 200
    together = _put(world, artifact, group_ids=[g2], group_ends_at={g2: soon})
    assert together.status_code == 200, together.text
    assert ("group", g2) in _stored(artifact)


def test_extending_or_clearing_an_end_on_a_foreign_group_is_refused_and_shortening_is_not(world):
    from src.repositories import user_groups_repo

    artifact = _make(world)
    foreign = user_groups_repo().create(name="ends-foreign")["id"]
    soon, later, sooner = _future(3), _future(9), _future(1)
    admin = _put(world, artifact, "admin", group_ids=[foreign], group_ends_at={foreign: soon.isoformat()})
    assert admin.status_code == 200, admin.text

    for wanted in (later.isoformat(), None):
        refused = _put(world, artifact, group_ends_at={foreign: wanted})
        assert refused.status_code == 403 and _error(refused) == "group_not_shareable", refused.text
    assert _stored(artifact)[("group", foreign)]["ends_at"] == soon

    assert _put(world, artifact, group_ends_at={foreign: sooner.isoformat()}).status_code == 200
    assert _stored(artifact)[("group", foreign)]["ends_at"] == sooner

    _elapse(artifact, "group", foreign)
    revived = _put(world, artifact, group_ends_at={foreign: later.isoformat()})
    assert revived.status_code == 403 and _error(revived) == "group_not_shareable"
    assert _put(world, artifact, group_ids=[foreign]).status_code == 200
    assert _stored(artifact)[("group", foreign)]["ends_at"] < datetime.now(UTC)


def _account_covering(world, group_ids: list[str]) -> str:
    created = world.client.post(
        "/api/admin/service-accounts", json={"name": "svc", "slug": "svc-ends"}, headers=world.tokens["admin"]
    )
    assert created.status_code == 201, created.text
    account_id = created.json()["id"]
    _set_audience(world, account_id, group_ids)
    return account_id


def _set_audience(world, account_id: str, group_ids: list[str]) -> None:
    response = world.client.put(
        f"/api/admin/service-accounts/{account_id}/artifact-audience",
        json={"group_ids": group_ids},
        headers=world.tokens["admin"],
    )
    assert response.status_code == 200, response.text


def test_widening_an_end_applies_the_audience_rule_and_a_mixed_request_is_not_exempt(world):
    g1, g2 = world.groups["g1"], world.groups["g2"]
    account = _account_covering(world, [g1, g2])
    artifact = _make(world)
    bob = {"email": EMAILS[BOB], "level": "read"}
    carol = {"email": EMAILS[CAROL], "level": "read"}
    soon = _future(3).isoformat()
    seeded = _put(
        world,
        artifact,
        group_ids=[g1],
        users=[{**bob, "ends_at": soon}, {**carol, "ends_at": soon}],
        group_ends_at={g1: soon},
    )
    assert seeded.status_code == 200, seeded.text
    live = world.client.put(
        f"/api/artifacts/{artifact['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account},
        headers=world.tokens[OWNER],
    )
    assert live.status_code == 200, live.text
    _set_audience(world, account, [g2])

    later = _future(9).isoformat()
    for wanted in (later, None):
        extended = _put(world, artifact, group_ends_at={g1: wanted})
        assert extended.status_code == 409 and _error(extended) == "audience_exceeded", extended.text
    assert _put(world, artifact, group_ends_at={g1: _future(1).isoformat()}).status_code == 200

    extend_bob = _put(world, artifact, users=[{**bob, "ends_at": later}, carol])
    assert extend_bob.status_code == 409 and _error(extend_bob) == "audience_exceeded"

    nearer = _future(1).isoformat()
    mixed = _put(
        world,
        artifact,
        users=[{**bob, "level": "contribute", "ends_at": nearer}, {**carol, "ends_at": nearer}],
    )
    assert mixed.status_code == 409 and _error(mixed) == "audience_exceeded"

    shortened = _put(world, artifact, users=[{**bob, "ends_at": nearer}, {**carol, "ends_at": nearer}])
    assert shortened.status_code == 200, shortened.text


def test_an_ended_grant_sent_again_without_an_end_stays_ended_until_an_explicit_end_or_null(world):
    artifact = _make(world)
    bob = {"email": EMAILS[BOB], "level": "read"}
    assert _put(world, artifact, users=[{**bob, "ends_at": _future().isoformat()}]).status_code == 200
    _elapse(artifact, "user", BOB)
    before = _stored(artifact)[("user", BOB)]
    assert _api(world, artifact, BOB) == 404

    assert _put(world, artifact, users=[bob]).status_code == 200
    after = _stored(artifact)[("user", BOB)]
    assert (after["ends_at"], after["schedule_id"]) == (before["ends_at"], before["schedule_id"])
    assert _api(world, artifact, BOB) == 404

    assert _put(world, artifact, users=[{**bob, "ends_at": None}]).status_code == 200
    assert _stored(artifact) == {}
    assert _api(world, artifact, BOB) == 200


def test_a_deadline_only_write_is_a_change_with_old_and_new_in_the_audit_and_a_retry_is_not(world):
    artifact = _make(world)
    bob = {"email": EMAILS[BOB], "level": "read"}
    first, second = _future(2), _future(6)
    assert _put(world, artifact, users=[{**bob, "ends_at": first.isoformat()}]).status_code == 200
    generation = _generation(artifact)
    schedule = _stored(artifact)[("user", BOB)]["schedule_id"]

    assert _put(world, artifact, users=[{**bob, "ends_at": second.isoformat()}]).status_code == 200
    assert _generation(artifact) > generation
    assert _changes(artifact, "artifact.share.update")[-1] == [
        {
            "target_kind": "user",
            "target_id": BOB,
            "old_ends_at": first.isoformat(),
            "new_ends_at": second.isoformat(),
        }
    ]
    replaced = _stored(artifact)[("user", BOB)]["schedule_id"]
    assert replaced != schedule

    recorded = len(_changes(artifact, "artifact.share.update"))
    assert _put(world, artifact, users=[{**bob, "ends_at": second.isoformat()}]).status_code == 200
    assert _stored(artifact)[("user", BOB)]["schedule_id"] == replaced
    assert len(_changes(artifact, "artifact.share.update")) == recorded


def test_the_public_link_end_is_written_with_the_visibility_and_a_retry_is_a_no_op(world):
    artifact = _make(world)
    base = f"/api/artifacts/{artifact['id']}/visibility"
    headers = world.tokens[OWNER]
    first, second = _future(2), _future(6)

    made = world.client.put(base, json={"visibility": "public", "ends_at": first.isoformat()}, headers=headers)
    assert made.status_code == 200, made.text
    assert datetime.fromisoformat(made.json()["public_link_ends_at"]) == first
    generation = _generation(artifact)
    schedule = _stored(artifact)[("public_link", "")]["schedule_id"]

    retry = world.client.put(base, json={"visibility": "public", "ends_at": first.isoformat()}, headers=headers)
    assert retry.status_code == 200
    assert _generation(artifact) == generation
    assert _stored(artifact)[("public_link", "")]["schedule_id"] == schedule

    moved = world.client.put(base, json={"visibility": "public", "ends_at": second.isoformat()}, headers=headers)
    assert moved.status_code == 200
    assert _generation(artifact) > generation
    change = _changes(artifact, "artifact.visibility.update")[-1][0]
    assert change["old_ends_at"] == first.isoformat() and change["new_ends_at"] == second.isoformat()

    untouched = world.client.put(base, json={"visibility": "public"}, headers=headers)
    assert untouched.status_code == 200 and _stored(artifact)[("public_link", "")]["ends_at"] == second

    private = world.client.put(base, json={"visibility": "instance"}, headers=headers)
    assert private.status_code == 200
    assert _stored(artifact) == {}
    refused = world.client.put(base, json={"visibility": "instance", "ends_at": first.isoformat()}, headers=headers)
    assert refused.status_code == 422 and _error(refused) == "access_end_without_access"


def test_a_role_change_and_one_layer_keep_the_end_and_the_whole_target_going_removes_it(world):
    artifact = _make(world)
    g1 = world.groups["g1"]
    soon = _future(3).isoformat()
    bob = {"email": EMAILS[BOB], "level": "read", "ends_at": soon}
    seeded = _put(world, artifact, group_ids=[g1], levels={g1: "manage"}, users=[bob], group_ends_at={g1: soon})
    assert seeded.status_code == 200, seeded.text
    kept = _stored(artifact)

    assert _put(world, artifact, users=[{**bob, "level": "contribute"}]).status_code == 200
    assert _stored(artifact)[("user", BOB)]["schedule_id"] == kept[("user", BOB)]["schedule_id"]

    assert _put(world, artifact, group_ids=[], levels={g1: "manage"}).status_code == 200
    assert _stored(artifact)[("group", g1)]["schedule_id"] == kept[("group", g1)]["schedule_id"]

    assert _put(world, artifact, remove_group_ids=[g1], users=[]).status_code == 200
    assert _stored(artifact) == {}


def test_the_everyone_end_survives_one_form_and_goes_with_the_last(world):
    artifact = _make(world)
    headers = world.tokens[OWNER]
    url = f"/api/artifacts/{artifact['id']}"
    soon = _future(3).isoformat()
    assert world.client.patch(url, json={"instance_audience": "everyone"}, headers=headers).status_code == 200
    assert _put(world, artifact, group_ids=["everyone"], group_ends_at={"everyone": soon}).status_code == 200
    kept = _stored(artifact)[("everyone", "")]

    assert _put(world, artifact, group_ids=[]).status_code == 200
    assert _stored(artifact)[("everyone", "")]["schedule_id"] == kept["schedule_id"]

    assert _put(world, artifact, group_ids=["everyone"]).status_code == 200
    assert world.client.patch(url, json={"instance_audience": "shared"}, headers=headers).status_code == 200
    assert _stored(artifact)[("everyone", "")]["schedule_id"] == kept["schedule_id"]

    assert _put(world, artifact, group_ids=[]).status_code == 200
    assert _stored(artifact) == {}


def test_an_editor_cannot_change_the_audience_while_everyone_has_an_end_but_the_owner_can(world):
    artifact = _make(world)
    owner, editor = world.tokens[OWNER], world.tokens[CAROL]
    url = f"/api/artifacts/{artifact['id']}"
    assert _put(world, artifact, users=[{"email": EMAILS[CAROL], "level": "manage"}]).status_code == 200
    assert world.client.patch(url, json={"instance_audience": "everyone"}, headers=owner).status_code == 200
    set_ = world.client.patch(url, json={"everyone_ends_at": _future(3).isoformat()}, headers=owner)
    assert set_.status_code == 200, set_.text
    assert set_.json()["everyone_ends_at"] is not None

    blocked = world.client.patch(url, json={"instance_audience": "shared"}, headers=editor)
    assert blocked.status_code == 403 and _error(blocked) == "access_end_owner_only", blocked.text
    assert world.client.patch(url, json={"instance_audience": "everyone"}, headers=editor).status_code == 200
    extend = world.client.patch(url, json={"everyone_ends_at": _future(9).isoformat()}, headers=editor)
    assert extend.status_code == 403
    assert ("everyone", "") in _stored(artifact)

    assert world.client.patch(url, json={"instance_audience": "shared"}, headers=owner).status_code == 200
    assert _stored(artifact) == {}
    admin = world.client.patch(url, json={"instance_audience": "everyone"}, headers=world.tokens["admin"])
    assert admin.status_code == 200


def test_the_everyone_end_deadline_is_a_settings_change_and_a_retry_is_not(world):
    artifact = _make(world, instance_audience="everyone")
    url = f"/api/artifacts/{artifact['id']}"
    headers = world.tokens[OWNER]
    first, second = _future(2), _future(6)
    assert world.client.patch(url, json={"everyone_ends_at": first.isoformat()}, headers=headers).status_code == 200
    generation = _generation(artifact)
    schedule = _stored(artifact)[("everyone", "")]["schedule_id"]

    assert world.client.patch(url, json={"everyone_ends_at": first.isoformat()}, headers=headers).status_code == 200
    assert _generation(artifact) == generation
    assert _stored(artifact)[("everyone", "")]["schedule_id"] == schedule

    assert world.client.patch(url, json={"everyone_ends_at": second.isoformat()}, headers=headers).status_code == 200
    assert _generation(artifact) > generation
    change = _changes(artifact, "artifact.settings.update")[-1][0]
    assert change["old_ends_at"] == first.isoformat() and change["new_ends_at"] == second.isoformat()

    cleared = world.client.patch(url, json={"everyone_ends_at": None}, headers=headers)
    assert cleared.status_code == 200 and _stored(artifact) == {}


def test_an_ended_end_is_recorded_once_before_it_is_replaced_or_removed(world):
    from src.repositories import artifact_access_ends_repo, artifacts_repo

    artifact = _make(world)
    bob = {"email": EMAILS[BOB], "level": "read"}
    assert _put(world, artifact, users=[{**bob, "ends_at": _future().isoformat()}]).status_code == 200
    _elapse(artifact, "user", BOB)
    old = _stored(artifact)[("user", BOB)]

    assert _put(world, artifact, users=[{**bob, "ends_at": _future(4).isoformat()}]).status_code == 200
    ended = _audits(artifact, "artifact.access.ended")
    assert len(ended) == 1
    assert ended[0]["target_kind"] == "user" and ended[0]["target_id"] == BOB
    assert ended[0]["ends_at"] == old["ends_at"].isoformat() and ended[0]["schedule_id"] == str(old["schedule_id"])
    assert _stored(artifact)[("user", BOB)]["ended_recorded_at"] is None

    _elapse(artifact, "user", BOB)
    with artifacts_repo().engine.begin() as conn:
        assert artifact_access_ends_repo().record_ended_in(conn, artifact["id"], "user", BOB) is True
        assert artifact_access_ends_repo().record_ended_in(conn, artifact["id"], "user", BOB) is False
    assert _put(world, artifact, users=[]).status_code == 200
    assert len(_audits(artifact, "artifact.access.ended")) == 2


def test_two_puts_extending_the_same_end_serialize_under_the_reach_lock(world, monkeypatch):
    import app.api.sharing as sharing

    artifact = _make(world)
    bob = {"email": EMAILS[BOB], "level": "read"}
    start, one, two = _future(2), _future(5), _future(8)
    assert _put(world, artifact, users=[{**bob, "ends_at": start.isoformat()}]).status_code == 200

    paused, go = _pause_first(monkeypatch, sharing, "_guard_artifact_audience")
    out: dict[str, object] = {}

    def write(key: str, moment: datetime) -> None:
        out[key] = _put(world, artifact, users=[{**bob, "ends_at": moment.isoformat()}])

    first = threading.Thread(target=write, args=("one", one))
    first.start()
    assert paused.wait(20)
    second = threading.Thread(target=write, args=("two", two))
    second.start()
    _wait_for_lock_waiter()
    go.set()
    first.join(30)
    second.join(30)

    assert out["one"].status_code == 200 and out["two"].status_code == 200
    rows = [r for r in _stored(artifact).values() if r["target_kind"] == "user"]
    assert len(rows) == 1 and rows[0]["ends_at"] == two
    changes = [c[0] for c in _changes(artifact, "artifact.share.update")]
    assert (changes[-2]["old_ends_at"], changes[-2]["new_ends_at"]) == (start.isoformat(), one.isoformat())
    assert (changes[-1]["old_ends_at"], changes[-1]["new_ends_at"]) == (one.isoformat(), two.isoformat())


@pytest.mark.parametrize("operation", ["sharing", "visibility"])
def test_an_end_written_after_ownership_moved_is_refused(world, monkeypatch, operation):
    import src.artifacts.audience as audience

    artifact = _make(world)
    soon = _future(3).isoformat()
    paused, go = _pause_first(monkeypatch, audience, "audience_covers")
    out: dict[str, object] = {}

    def transfer() -> None:
        out["transfer"] = world.client.post(
            f"/api/admin/artifacts/{artifact['id']}/transfer-ownership",
            json={"new_owner_user_id": CAROL},
            headers=world.tokens["admin"],
        )

    def write() -> None:
        if operation == "sharing":
            body = {"users": [{"email": EMAILS[BOB], "level": "read", "ends_at": soon}]}
            out["write"] = _put(world, artifact, **body)
        else:
            out["write"] = world.client.put(
                f"/api/artifacts/{artifact['id']}/visibility",
                json={"visibility": "public", "ends_at": soon},
                headers=world.tokens[OWNER],
            )

    first = threading.Thread(target=transfer)
    first.start()
    assert paused.wait(20)
    second = threading.Thread(target=write)
    second.start()
    _wait_for_lock_waiter()
    go.set()
    first.join(30)
    second.join(30)

    assert out["transfer"].status_code == 200, out["transfer"].text
    assert out["write"].status_code in (403, 404), out["write"].text
    assert _stored(artifact) == {}


def test_deleting_a_person_or_a_group_deletes_their_end_dates(world):
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    artifact = _make(world)
    doomed = user_groups_repo().create(name="ends-doomed")["id"]
    user_group_members_repo().add_member(OWNER, doomed, source="test")
    users_repo().create(id="ghost1", email="ghost@test.com", name="Ghost")
    soon = _future(3).isoformat()
    written = _put(
        world,
        artifact,
        group_ids=[doomed],
        users=[{"email": "ghost@test.com", "level": "read", "ends_at": soon}],
        group_ends_at={doomed: soon},
    )
    assert written.status_code == 200, written.text
    assert {("group", doomed), ("user", "ghost1")} <= set(_stored(artifact))
    user_group_members_repo().remove_member(OWNER, doomed)
    _sql("DELETE FROM resource_grants WHERE group_id = :g", g=doomed)
    user_groups_repo().delete(doomed)
    users_repo().delete("ghost1")
    assert _stored(artifact) == {}


def test_a_role_raise_with_a_shortened_end_still_faces_the_audience_rule(world):
    g1, g2 = world.groups["g1"], world.groups["g2"]
    account = _account_covering(world, [g1, g2])
    artifact = _make(world)
    assert _put(world, artifact, group_ids=[g1], group_ends_at={g1: _future(1).isoformat()}).status_code == 200
    live = world.client.put(
        f"/api/artifacts/{artifact['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account},
        headers=world.tokens[OWNER],
    )
    assert live.status_code == 200, live.text
    _set_audience(world, account, [g2])

    soon = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    raised = _put(world, artifact, levels={g1: "manage"}, group_ends_at={g1: soon})
    assert raised.status_code == 409 and _error(raised) == "audience_exceeded", raised.text
    assert _put(world, artifact, group_ends_at={g1: soon}).status_code == 200


def test_the_carrier_group_id_counts_as_the_everyone_key_for_the_person_step_up(world):
    from app.api.sharing import SetSharesRequest, _names_everyone_end
    from src.grant_scopes import carrier_group_id

    for key in ("everyone", carrier_group_id()):
        for value in (None, _future(1).isoformat()):
            assert _names_everyone_end("artifact", SetSharesRequest(group_ends_at={key: value}))
    assert not _names_everyone_end("artifact", SetSharesRequest(group_ends_at={world.groups["g1"]: None}))


@pytest.fixture
def step_up(monkeypatch):
    from fastapi import HTTPException

    state = {"approve": False, "calls": []}

    def gate(request, user, *, what, resource):
        state["calls"].append(what)
        if not state["approve"]:
            raise HTTPException(status_code=403, detail="person_approval_required")

    for target in ("app.auth.critical_actions", "app.api.sharing", "app.api.artifacts"):
        monkeypatch.setattr(f"{target}.require_person_ok", gate)
    return state


def _end_writes(world, artifact: dict, value):
    base = f"/api/artifacts/{artifact['id']}"
    headers = world.tokens[OWNER]
    return {
        "sharing_everyone": lambda: _put(world, artifact, group_ends_at={"everyone": value}),
        "sharing_carrier": lambda: _put(world, artifact, group_ends_at={_carrier(): value}),
        "visibility": lambda: world.client.put(
            f"{base}/visibility", json={"visibility": "public", "ends_at": value}, headers=headers
        ),
        "settings": lambda: world.client.patch(base, json={"everyone_ends_at": value}, headers=headers),
    }


def _carrier() -> str:
    from src.grant_scopes import carrier_group_id

    return carrier_group_id()


@pytest.mark.parametrize("route", ["sharing_everyone", "sharing_carrier", "visibility", "settings"])
def test_any_end_on_everyone_or_the_public_link_needs_the_person_step_up(world, step_up, route):
    step_up["approve"] = True
    artifact = _make(world, visibility="public", instance_audience="everyone")
    _share(world, artifact, group_ids=["everyone"])
    far, near = _future(9).isoformat(), _future(2).isoformat()
    assert _end_writes(world, artifact, far)[route]().status_code == 200
    stored = {k: v["ends_at"] for k, v in _stored(artifact).items()}
    assert stored
    step_up["approve"] = False

    for value in (near, None, _future(20).isoformat()):
        refused = _end_writes(world, artifact, value)[route]()
        assert refused.status_code == 403, (route, value, refused.text)
    assert {k: v["ends_at"] for k, v in _stored(artifact).items()} == stored

    step_up["approve"] = True
    assert _end_writes(world, artifact, near)[route]().status_code == 200
    assert _end_writes(world, artifact, None)[route]().status_code == 200


def test_the_service_backstop_refuses_a_widening_that_the_route_did_not_clear(world):
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import service

    artifact = _make(world, instance_audience="everyone")
    _put(world, artifact, group_ids=["everyone"])
    service().update_settings(
        actor={"id": OWNER}, artifact_id=artifact["id"], everyone_ends_at=_future(2).isoformat(), widening_cleared=True
    )
    with pytest.raises(ArtifactError) as refused:
        service().update_settings(
            actor={"id": OWNER}, artifact_id=artifact["id"], everyone_ends_at=_future(9).isoformat()
        )
    assert refused.value.code == "person_approval_required"
    service().update_settings(actor={"id": OWNER}, artifact_id=artifact["id"], everyone_ends_at=_future(1).isoformat())


def test_a_widening_found_under_the_lock_is_refused_unless_the_person_step_up_cleared_it(world):
    from src.artifacts.access_ends import PUBLIC_LINK
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import service

    artifact = _make(world)
    url = f"/api/artifacts/{artifact['id']}/visibility"
    first = _future(2)
    made = world.client.put(
        url, json={"visibility": "public", "ends_at": first.isoformat()}, headers=world.tokens[OWNER]
    )
    assert made.status_code == 200
    later = _future(8).isoformat()
    actor = {"id": OWNER}
    with pytest.raises(ArtifactError) as refused:
        service().set_visibility(actor=actor, artifact_id=artifact["id"], visibility="public", ends_at=later)
    assert refused.value.code == "person_approval_required"
    assert _stored(artifact)[(PUBLIC_LINK, "")]["ends_at"] == first
    service().set_visibility(
        actor=actor, artifact_id=artifact["id"], visibility="public", ends_at=later, widening_cleared=True
    )
    assert _stored(artifact)[(PUBLIC_LINK, "")]["ends_at"] > first


def test_deleting_a_person_records_their_elapsed_end_once(world):
    from src.repositories import users_repo

    artifact = _make(world)
    users_repo().create(id="ghost2", email="ghost2@test.com", name="Ghost")
    entry = {"email": "ghost2@test.com", "level": "read", "ends_at": _future().isoformat()}
    assert _put(world, artifact, users=[entry]).status_code == 200
    _elapse(artifact, "user", "ghost2")
    users_repo().delete("ghost2")
    assert _stored(artifact) == {}
    assert [e["target_id"] for e in _audits(artifact, "artifact.access.ended")] == ["ghost2"]


def test_a_pure_narrowing_of_the_public_end_is_not_refused_by_the_audience_rule(world):
    from src.artifacts.audience import everyone_group_id

    account = _account_covering(world, [everyone_group_id()])
    artifact = _make(world)
    base = f"/api/artifacts/{artifact['id']}"
    headers = world.tokens[OWNER]
    live = world.client.put(
        f"{base}/data-settings", json={"data_mode": "shared", "data_identity_user_id": account}, headers=headers
    )
    assert live.status_code == 200, live.text
    made = world.client.put(
        f"{base}/visibility", json={"visibility": "public", "ends_at": _future(9).isoformat()}, headers=headers
    )
    assert made.status_code == 200, made.text
    _set_audience(world, account, [world.groups["g2"]])

    nearer = world.client.put(
        f"{base}/visibility", json={"visibility": "public", "ends_at": _future(2).isoformat()}, headers=headers
    )
    assert nearer.status_code == 200, nearer.text
    wider = world.client.put(
        f"{base}/visibility", json={"visibility": "public", "ends_at": _future(20).isoformat()}, headers=headers
    )
    assert wider.status_code == 409 and _error(wider) == "audience_exceeded", wider.text


def _shared_with_ended_broad_access(world, kind: str, **columns) -> tuple[dict, str]:
    from src.artifacts.audience import everyone_group_id

    g1 = world.groups["g1"]
    account = _account_covering(world, [everyone_group_id()])
    artifact = _make(world, **columns)
    live = world.client.put(
        f"/api/artifacts/{artifact['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account},
        headers=world.tokens[OWNER],
    )
    assert live.status_code == 200, live.text
    seeded = _put(world, artifact, group_ids=[g1], group_ends_at={g1: _future(3).isoformat()})
    assert seeded.status_code == 200, seeded.text
    _end(artifact, kind)
    _set_audience(world, account, [g1])
    return artifact, g1


def test_an_ended_public_link_does_not_count_when_a_covered_group_end_is_extended(world):
    artifact, g1 = _shared_with_ended_broad_access(world, "public_link", visibility="public")
    extended = _put(world, artifact, group_ends_at={g1: _future(9).isoformat()})
    assert extended.status_code == 200, extended.text


def test_an_ended_everyone_audience_does_not_count_when_a_covered_group_end_is_extended(world):
    artifact, g1 = _shared_with_ended_broad_access(world, "everyone", instance_audience="everyone")
    extended = _put(world, artifact, group_ends_at={g1: _future(9).isoformat()})
    assert extended.status_code == 200, extended.text
    revived = world.client.patch(
        f"/api/artifacts/{artifact['id']}",
        json={"everyone_ends_at": _future(9).isoformat()},
        headers=world.tokens[OWNER],
    )
    assert revived.status_code == 409 and _error(revived) == "audience_exceeded", revived.text


def test_reviving_an_ended_public_link_still_faces_the_audience_rule(world):
    artifact, _ = _shared_with_ended_broad_access(world, "public_link", visibility="public")
    url = f"/api/artifacts/{artifact['id']}/visibility"
    for value in (_future(9).isoformat(), None):
        revived = world.client.put(url, json={"visibility": "public", "ends_at": value}, headers=world.tokens[OWNER])
        assert revived.status_code == 409 and _error(revived) == "audience_exceeded", (value, revived.text)
    assert _stored(artifact)[("public_link", "")]["ended"]


@pytest.mark.parametrize(
    ("kind", "columns"),
    [("public_link", {"visibility": "public"}), ("everyone", {"instance_audience": "everyone"})],
)
def test_data_accepted_over_an_ended_broad_audience_reads_until_that_audience_is_live_again(world, kind, columns):
    from src.artifacts.errors import ArtifactError
    from src.artifacts.live_data import live_data_service
    from src.repositories import artifact_access_ends_repo, artifacts_repo

    g1 = world.groups["g1"]
    account = _account_covering(world, [g1])
    artifact = _make(world, **columns)
    assert _put(world, artifact, group_ids=[g1]).status_code == 200
    _end(artifact, kind)
    base = f"/api/artifacts/{artifact['id']}"
    headers = world.tokens[OWNER]
    accepted = world.client.put(
        f"{base}/data-settings", json={"data_mode": "shared", "data_identity_user_id": account}, headers=headers
    )
    assert accepted.status_code == 200, accepted.text
    read = world.client.get(f"{base}/data", headers=headers)
    assert read.status_code == 200, read.text
    live_data_service()._require_audience(artifacts_repo().get(artifact["id"]))

    artifact_access_ends_repo().delete(artifact["id"], kind)
    blocked = world.client.get(f"{base}/data", headers=headers)
    assert blocked.status_code == 409 and _error(blocked) == "audience_exceeded", blocked.text
    with pytest.raises(ArtifactError) as refused:
        live_data_service()._require_audience(artifacts_repo().get(artifact["id"]))
    assert refused.value.code == "audience_exceeded"


def test_one_approval_is_enough_for_a_request_that_widens_and_sets_an_end(world, monkeypatch):
    from fastapi import HTTPException

    permits = {"left": 0}

    def gate(request, user, *, what, resource):
        if permits["left"] <= 0:
            raise HTTPException(status_code=403, detail="person_approval_required")
        permits["left"] -= 1

    for target in ("app.auth.critical_actions", "app.api.sharing", "app.api.artifacts"):
        monkeypatch.setattr(f"{target}.require_person_ok", gate)
    headers = world.tokens[OWNER]
    end = _future(3).isoformat()

    permits["left"] = 1
    visibility = _make(world)
    response = world.client.put(
        f"/api/artifacts/{visibility['id']}/visibility",
        json={"visibility": "public", "ends_at": end},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert permits["left"] == 0

    permits["left"] = 1
    settings = _make(world)
    response = world.client.patch(
        f"/api/artifacts/{settings['id']}",
        json={"instance_audience": "everyone", "everyone_ends_at": end},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert permits["left"] == 0

    permits["left"] = 1
    sharing = _make(world)
    response = _put(world, sharing, group_ids=["everyone"], group_ends_at={"everyone": end})
    assert response.status_code == 200, response.text
    assert permits["left"] == 0
