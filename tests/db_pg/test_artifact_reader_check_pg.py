from __future__ import annotations

import types
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
import yaml
from starlette.testclient import TestClient

from app.auth.jwt import create_access_token
from app.auth.session_principal import (
    AgentPrincipal,
    ChannelPrincipal,
    DataAppViewerPrincipal,
    MonitoringPrincipal,
)
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
OWNER, BOB, CAROL, DAVE = "analyst1", "bob1", "carol1", "dave1"
TODAY = {
    "error": "audience_exceeded",
    "message": "this artifact is shared beyond what its backing account may serve",
    "hint": "narrow the sharing, or ask an admin to widen the account's artifact audience "
    "(it must also cover the artifact's owner)",
}
QUERIES = [
    {"name": "revenue", "sql": "SELECT 7 AS n"},
    {
        "name": "asked",
        "sql": "SELECT 5 AS n WHERE 5 = $n",
        "parameters": [{"name": "n", "type": "int", "min": 1, "max": 99, "default": 1}],
    },
]


def _switch(on: bool) -> None:
    from app.instance_config import reset_cache
    from app.secrets import _state_dir

    overlay = _state_dir() / "instance.yaml"
    config = (yaml.safe_load(overlay.read_text()) if overlay.exists() else None) or {}
    features = config.setdefault("features", {})
    features["artifact_data_approvals"] = on
    features["artifact_knowledge_spaces"] = True
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text(yaml.safe_dump(config))
    reset_cache()


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from app.instance_config import reset_cache

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    yield
    reset_cache()


def _bearer(uid: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(uid, f'{uid}@example.com')}"}


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Artifact direct grants are Postgres-only")
    from src.artifacts.live_data import live_data_service
    from src.repositories import artifacts_repo, user_group_members_repo, user_groups_repo, users_repo

    for uid in (BOB, CAROL, DAVE):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid.title())
    allowed = user_groups_repo().create(name="allowed-team")["id"]
    second = user_groups_repo().create(name="second-team")["id"]
    for uid in (OWNER, BOB, DAVE):
        user_group_members_repo().add_member(uid, allowed, source="test")
    user_group_members_repo().add_member(OWNER, second, source="test")
    c = seeded_app_both["client"]
    owner = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    admin = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    created = c.post("/api/artifacts", json={"markdown": "# Doc", "title": "Doc", "queries": QUERIES}, headers=owner)
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    account = c.post("/api/admin/service-accounts", json={"name": "svc", "slug": "svc-reader"}, headers=admin).json()
    assert (
        c.put(
            f"/api/admin/service-accounts/{account['id']}/artifact-audience",
            json={"group_ids": [allowed, second]},
            headers=admin,
        ).status_code
        == 200
    )
    mode = c.put(
        f"/api/artifacts/{aid}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account["id"]},
        headers=owner,
    )
    assert mode.status_code == 200, mode.text
    live_data_service().refresh_shared(artifacts_repo().get(aid), actor_user_id=OWNER)
    with artifacts_repo().engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, aid, {BOB: "read", CAROL: "read", DAVE: "read"}, actor_id=OWNER)
    _switch(True)
    return types.SimpleNamespace(
        c=c, owner=owner, admin=admin, id=aid, allowed=allowed, second=second, account=account["id"]
    )


def _artifact(world) -> dict:
    from src.repositories import artifacts_repo

    return artifacts_repo().get(world.id)


def _refusal(world, reader) -> str | None:
    from src.artifacts.audience import require_audience
    from src.artifacts.errors import ArtifactError

    try:
        require_audience(_artifact(world), reader=reader)
    except ArtifactError as exc:
        return exc.extra.get("reason")
    return None


def _data(world, uid: str, path: str = "data/revenue"):
    return world.c.get(f"/api/artifacts/{world.id}/{path}", headers=_bearer(uid))


def test_only_the_uncovered_person_loses_the_numbers(world):
    assert _data(world, BOB).json()["rows"] == [[7]]
    assert _data(world, OWNER, "data").json()["snapshots"]["revenue"]["rows"] == [[7]]
    for path in ("data/revenue", "data", "data/asked/runs/none"):
        refused = _data(world, CAROL, path)
        detail = refused.json()["detail"]
        assert (refused.status_code, detail["error"], detail["reason"]) == (409, "audience_exceeded", "reader"), path
        assert set(detail) == {"error", "message", "hint", "reason"}
        assert not any(name in refused.text for name in ("Carol", "Bob", "allowed-team"))
    live = {uid: _data(world, uid, "knowledge").json()["live_data"] for uid in (BOB, CAROL)}
    assert live[CAROL] == {"mode": "shared", "error": "audience_exceeded", "queries": []}
    assert {q["name"] for q in live[BOB]["queries"]} == {"revenue", "asked"}

    _switch(False)
    for uid in (BOB, CAROL, OWNER):
        refused = _data(world, uid)
        assert refused.status_code == 409 and refused.json()["detail"] == TODAY


def test_the_reader_host_decides_per_person_and_renewal_too(world):
    import time

    from app.artifacts.reader_auth import mint_data_token
    from src.repositories import artifacts_repo

    pub = _artifact(world)
    head = artifacts_repo().get_version(world.id, int(pub["head_version"]))
    host = TestClient(world.c.app, base_url=f"https://{HOST}")

    def call(uid: str, path: str = "data/revenue", method: str = "GET"):
        token = mint_data_token(
            pub,
            user_id=uid,
            version_number=head["number"],
            queries_hash=head["queries_hash"],
            binding={"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": uid, "rsid": f"rs-{uid}"},
        )
        url = f"/p/{pub['share_id']}/{path}"
        return host.request(method, url, headers={"Authorization": f"Bearer {token}"})

    assert call(BOB).json()["rows"] == [[7]]
    for path, method in (
        ("data", "GET"),
        ("data/revenue", "GET"),
        ("data/jobs/j1", "GET"),
        ("data/refresh", "POST"),
        ("data/token", "POST"),
        ("data/asked/runs/none", "GET"),
    ):
        refused = call(CAROL, path, method)
        assert (refused.status_code, refused.json()["reason"]) == (403, "reader"), path
    assert call(BOB, "data/token", "POST").status_code == 200

    _switch(False)
    assert call(BOB).status_code == 403 and call(BOB).json() == TODAY


def test_a_cached_filtered_run_is_refused_to_the_uncovered_person(world):
    from src.artifacts.filtered_runs import JOB_KIND, filtered_runs
    from src.repositories import jobs_repo

    def queued() -> list[dict]:
        return [row["payload_json"] for row in jobs_repo().list_by_idempotency_prefix(f"{JOB_KIND}:")]

    url = f"/api/artifacts/{world.id}/data/asked/runs"
    started = world.c.post(url, json={"params": {"n": 5}}, headers=_bearer(BOB))
    assert started.status_code == 202, started.text
    refused_first = world.c.post(url, json={"params": {"n": 6}}, headers=_bearer(CAROL))
    assert (refused_first.status_code, len(queued())) == (409, 1)
    assert filtered_runs().run_job(queued()[0]) == {"status": "ready"}

    key = started.json()["run_key"]
    assert world.c.get(f"{url}/{key}", headers=_bearer(BOB)).json()["rows"] == [[5]]
    assert world.c.post(url, json={"params": {"n": 5}}, headers=_bearer(BOB)).status_code == 200
    for refused in (
        world.c.get(f"{url}/{key}", headers=_bearer(CAROL)),
        world.c.post(url, json={"params": {"n": 5}}, headers=_bearer(CAROL)),
    ):
        assert refused.status_code == 409 and refused.json()["detail"]["reason"] == "reader"


def _agent(caller: str | None, owner: str) -> AgentPrincipal:
    return AgentPrincipal(
        session_id="s", agent_id="a", owner_user_id=owner, owner_email="", intersection={}, caller_user_id=caller
    )


def _app(viewer: str, owner: str) -> DataAppViewerPrincipal:
    return DataAppViewerPrincipal(
        slug="s",
        app_id="a",
        owner_user_id=owner,
        owner_email="",
        viewer_user_id=viewer,
        viewer_email="",
        intersection={},
    )


def _channel(actor: str, members: tuple[str, ...]) -> ChannelPrincipal:
    return ChannelPrincipal(
        session_id="s",
        channel_id="c",
        thread_id="t",
        agent_id="a",
        member_user_ids=members,
        turn_id="u",
        attempt=1,
        actor_user_id=actor,
        intersection={},
    )


def _monitoring(members: tuple[str, ...], intersection: dict | None = None) -> MonitoringPrincipal:
    return MonitoringPrincipal(
        evaluation_id="e",
        set_id="s",
        attempt_token="t",
        agent_id="a",
        member_user_ids=members,
        intersection=intersection or {},
    )


def test_every_person_behind_a_principal_must_be_covered(world):
    from src.artifacts.audience import ANYONE, COMPUTE

    expected = [
        ({"id": BOB}, None),
        ({"id": "admin1"}, None),
        ({"id": CAROL}, "reader"),
        ({"id": world.account}, "reader"),
        ({}, "reader"),
        (None, "reader"),
        ("bob1", "reader"),
        (_agent(BOB, DAVE), None),
        (_agent(None, DAVE), None),
        (_agent(CAROL, BOB), "reader"),
        (_agent(BOB, CAROL), "reader"),
        (({"id": BOB}, {"id": DAVE}), None),
        (({"id": BOB}, {"id": CAROL}), "reader"),
        (({"id": BOB}, {"id": None}), "reader"),
        (_app(BOB, DAVE), None),
        (_app(BOB, CAROL), "reader"),
        (_app(CAROL, BOB), "reader"),
        (_channel(BOB, (BOB, DAVE)), None),
        (_channel(BOB, (BOB, CAROL)), "reader"),
        (_channel("", (BOB,)), "reader"),
        (_monitoring((BOB, DAVE)), None),
        (_monitoring((BOB, CAROL)), "reader"),
        (_monitoring(()), "reader"),
        (COMPUTE, None),
        (ANYONE, "artifact"),
    ]
    assert [(reader, _refusal(world, reader)) for reader, _ in expected] == expected


def test_a_deactivated_reader_and_a_lost_membership_are_refused(world):
    from src.repositories import artifacts_repo, user_group_members_repo

    assert _refusal(world, {"id": BOB}) is None and _refusal(world, {"id": DAVE}) is None
    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = :u"), {"u": BOB})
    user_group_members_repo().remove_member(DAVE, world.allowed)
    assert _refusal(world, {"id": BOB}) == "reader" and _refusal(world, {"id": DAVE}) == "reader"


def test_the_owner_losing_coverage_stops_everybody(world):
    from src.repositories import user_group_members_repo

    for group in (world.allowed, world.second):
        user_group_members_repo().remove_member(OWNER, group)
    assert _refusal(world, {"id": BOB}) == "artifact"


def test_a_monitored_number_needs_every_member_covered(world):
    from src.artifacts.errors import ArtifactError
    from src.monitoring.sources import _artifact_descriptor

    scope = {"artifact": frozenset({world.id})}
    assert _artifact_descriptor(world.id, _monitoring((BOB, DAVE), scope), "revenue")["kind"] == "artifact"
    with pytest.raises(ArtifactError) as refused:
        _artifact_descriptor(world.id, _monitoring((BOB, CAROL), scope), "revenue")
    assert refused.value.extra["reason"] == "reader"


def test_a_refresh_runs_while_one_person_is_uncovered(world):
    from src.artifacts.errors import ArtifactError
    from src.artifacts.live_data import live_data_service

    live = live_data_service()
    before = live.data_repo.latest_generation(world.id)
    with live.data_repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_data_snapshots SET refreshed_at = now() - interval '3 days', "
                "last_attempt_at = now() - interval '3 days' WHERE artifact_id = :id"
            ),
            {"id": world.id},
        )
    _switch(False)
    with pytest.raises(ArtifactError):
        live.refresh_shared(_artifact(world), actor_user_id=OWNER)
    _switch(True)
    assert live.refresh_shared(_artifact(world), actor_user_id=OWNER)["refreshed"] is True
    assert live.data_repo.latest_generation(world.id) > before


def test_preview_pictures_stay_withheld_while_one_person_is_uncovered(world):
    from src.artifacts import previews
    from src.repositories import artifacts_repo

    captured = {**previews.authority_of(_artifact(world)), "data_tables": {}}
    assert previews.rendered_visible(_artifact(world), audience=previews.MEMBER, captured=captured) is False
    with artifacts_repo().engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, world.id, {BOB: "read"}, actor_id=OWNER)
    assert previews.rendered_visible(_artifact(world), audience=previews.MEMBER, captured=captured) is True


def _share(world, path: str = "", **body):
    method = "POST" if path else "PUT"
    return world.c.request(method, f"/api/sharing/artifact/{world.id}{path}", json=body, headers=world.owner)


def test_a_covered_group_is_added_and_only_group_reach_blocks_everyone(world):
    from app.artifacts.reach_summary import reach_summary_for
    from src.artifacts.service import service

    _switch(False)
    off = _share(world, "/outcome", group_ids=[world.second]).json()
    assert [b["kind"] for b in off["blockers"]] == ["person"] and off["refused"] == "audience_exceeded"
    assert _share(world, group_ids=[world.second]).status_code == 409

    _switch(True)
    on = _share(world, "/outcome", group_ids=[world.second]).json()
    assert on["blockers"] == [] and on["refused"] is None
    data = {p["user_id"]: p["data"] for p in on["people"]}
    assert (data[BOB], data[CAROL]) == ("will_see_data", "needs_data_approval")
    assert _share(world, group_ids=[world.second]).status_code == 200
    checks = reach_summary_for(
        _artifact(world),
        svc=service(),
        viewer_id=OWNER,
        level="owner",
        owner_label="Owner",
        shared_with=[],
        data_settings=None,
        people=[{"user_id": CAROL, "name": "Carol"}],
    )["checks"]
    assert [c["tone"] for c in checks] == ["warn"] and "for every reader" not in checks[0]["text"]


def test_people_are_judged_separately_from_a_widened_group(world):
    from src.repositories import artifact_access_ends_repo, user_group_members_repo, user_groups_repo

    assert _share(world, group_ids=[world.second]).status_code == 200
    past = datetime.now(UTC) - timedelta(minutes=5)
    artifact_access_ends_repo().set(world.id, "user", CAROL, past, set_by=OWNER)
    artifact_access_ends_repo().set(world.id, "group", world.second, past, set_by=OWNER)
    later = (datetime.now(UTC) + timedelta(days=5)).isoformat()
    people = [{"email": f"{uid}@example.com", "level": "read"} for uid in (BOB, DAVE)]
    carol = {"email": f"{CAROL}@example.com", "level": "read", "ends_at": later}
    mixed = _share(world, group_ids=[world.second], users=[*people, carol], group_ends_at={world.second: later})
    assert mixed.status_code == 409, mixed.text
    assert [p["user_id"] for p in mixed.json()["detail"]["uncovered_people"]] == [CAROL]
    ended = {(r["target_kind"], r["target_id"]) for r in artifact_access_ends_repo().list_for(world.id) if r["ended"]}
    assert ended == {("user", CAROL), ("group", world.second)}

    raised = [*people, {"email": f"{CAROL}@example.com", "level": "manage"}]
    assert _share(world, group_ids=[world.second, world.allowed], users=raised).status_code == 409
    uncovered = user_groups_repo().create(name="uncovered-team")["id"]
    user_group_members_repo().add_member(OWNER, uncovered, source="test")
    assert _share(world, group_ids=[world.second, uncovered]).status_code == 409


def test_data_settings_and_offers_stay_strict(world):
    settings = world.c.put(
        f"/api/artifacts/{world.id}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": world.account},
        headers=world.owner,
    )
    assert settings.status_code == 409 and settings.json()["detail"]["error"] == "audience_exceeded"
    offer = world.c.post(f"/api/artifacts/{world.id}/ownership-transfer", json={"to_user_id": BOB}, headers=world.owner)
    assert offer.status_code == 409 and offer.json()["detail"]["error"] == "audience_exceeded"
