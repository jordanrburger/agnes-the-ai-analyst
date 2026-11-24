from __future__ import annotations

import types
import uuid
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
    for name in (
        "artifact_knowledge_spaces",
        "artifact_viewer",
        "monitored_indicators",
        "report_actions_enabled",
        "home_dashboard_enabled",
    ):
        features[name] = True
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
    from src.artifacts import certification_prefill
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
    result_id = world.c.get(f"{url}/{key}", headers=_bearer(BOB)).json()["result_id"]
    found = {
        uid: certification_prefill.resolve(
            _artifact(world), {"id": uid}, version=None, query_name="asked", result_id=result_id
        )["result_id"]
        for uid in (BOB, CAROL)
    }
    assert found == {BOB: result_id, CAROL: None}
    _switch(False)
    for path in (f"{url}/{key}", f"/api/artifacts/{world.id}/data"):
        assert world.c.get(path, headers=_bearer(BOB)).json()["detail"] == TODAY


def _agent_row(owner: str, slug: str | None = None) -> str:
    from src.repositories import agents_repo

    agent_id = slug or f"agent-{uuid.uuid4().hex[:8]}"
    agents_repo().create(
        id=agent_id, owner_user_id=owner, name=agent_id, slug=agent_id, system_prompt="x", status="ready"
    )
    return agent_id


def _session(person: str, agent_id: str | None = None, parent: str | None = None) -> str:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    email = f"{person}@example.com"
    return (
        chat_session_repo()
        .create_session(user_email=email, surface=Surface.API, agent_id=agent_id, delegated_from=parent)
        .id
    )


def _agent(caller: str | None, owner: str, session_id: str | None = None, **scope) -> AgentPrincipal:
    agent_id = _agent_row(owner)
    return AgentPrincipal(
        session_id=_session(caller or owner, agent_id) if session_id is None else session_id,
        agent_id=agent_id,
        owner_user_id=owner,
        owner_email="",
        intersection=scope,
        caller_user_id=caller,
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


def _bind_task(session_id: str, agent_id: str, person: str, subject: str, task_id: str) -> None:
    from src.repositories import agent_handoffs_repo

    ids = {"t": task_id, "r": f"r-{task_id}", "a": agent_id, "o": person, "c": session_id, "s": subject}
    with agent_handoffs_repo()._engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_tasks (id, agent_id, owner_user_id, subject_id, subject_label, topic_session_id, "
                "origin_prompt) VALUES (:t, :a, :o, :s, 'l', :c, 'p')"
            ),
            ids,
        )
        conn.execute(
            sa.text(
                "INSERT INTO agent_runs (id, agent_id, owner_user_id, trigger_kind, prompt, session_id, status, "
                "started_at) VALUES (:r, :a, :o, 'task', 'p', :c, 'running', now())"
            ),
            ids,
        )
        conn.execute(sa.text("INSERT INTO agent_task_runs (run_id, task_id, generation) VALUES (:r, :t, 1)"), ids)


def _handed_off(person: str, from_agent: str, parent: str) -> str:
    from src.repositories import agent_handoffs_repo

    to_agent = _agent_row(person)
    child = _session(person, to_agent)
    with agent_handoffs_repo()._engine.begin() as conn:
        row = agent_handoffs_repo().insert_on(
            conn,
            owner_user_id=person,
            from_agent_id=from_agent,
            to_agent_id=to_agent,
            origin="chat",
            goal="g",
            parent_session_id=parent,
            topic_session_id=parent,
            chain_agent_ids=[from_agent, to_agent],
        )
    _bind_task(child, to_agent, person, f"handoff:{row['id']}", f"t-{row['id']}")
    return child


def _answering(person: str, agent_id: str, asker: str) -> str:
    from src.repositories import agent_exchanges_repo, chat_channel_repo

    session_id = _session(person, agent_id)
    channel = chat_channel_repo().create_channel(
        name=session_id, description="", agent_id=agent_id, created_by_user_id=person, scope_items=[]
    )
    thread = chat_channel_repo().create_thread(channel["id"], title="t", started_by_user_id=person, max_open=9)
    repo = agent_exchanges_repo()
    exchange = repo.insert_exchange(
        channel_id=channel["id"],
        thread_id=thread["id"],
        asker_agent_id=_agent_row(asker),
        asker_user_id=asker,
        answerer_agent_id=agent_id,
        answerer_user_id=person,
        question="q",
    )
    _bind_task(session_id, agent_id, person, f"agent-thread:{thread['id']}", f"t-{exchange['id']}")
    repo.update(exchange["id"], answer_task_id=f"t-{exchange['id']}")
    return session_id


def test_everyone_behind_the_conversation_must_be_covered(world):
    carols, daves, bobs = _agent_row(CAROL), _agent_row(DAVE), _agent_row(BOB)
    via_carol = _session(BOB, daves, _session(BOB, carols))
    via_dave = _session(BOB, bobs, _session(BOB, daves))
    long_chain = _session(BOB)
    for _ in range(13):
        long_chain = _session(BOB, None, long_chain)

    def chat(session_id: str) -> dict:
        return {"id": BOB, "reader_session_id": session_id}

    expected = [
        (_agent(BOB, DAVE, via_dave), None),
        (_agent(BOB, DAVE, via_carol), "reader"),
        (_agent(BOB, DAVE, "gone"), "reader"),
        (_agent(BOB, DAVE, ""), "reader"),
        (chat(via_dave), None),
        (chat(_session(BOB)), None),
        (chat(via_carol), "reader"),
        (chat(_session(BOB, carols)), "reader"),
        (chat(_session(CAROL)), "reader"),
        (chat(_session(BOB, "no-such-agent")), "reader"),
        (chat(_session(BOB, daves, "no-such-parent")), "reader"),
        (chat("gone"), "reader"),
        (chat(long_chain), "reader"),
        (chat(_answering(BOB, bobs, DAVE)), None),
        (chat(_answering(BOB, bobs, CAROL)), "reader"),
        (chat(_handed_off(BOB, daves, _session(BOB, daves))), None),
        (chat(_handed_off(BOB, carols, _session(BOB, carols))), "reader"),
        (chat(_handed_off(BOB, daves, _session(BOB, daves, _session(BOB, carols)))), "reader"),
    ]
    assert [_refusal(world, reader) for reader, _ in expected] == [reason for _, reason in expected]
    _switch(False)
    assert {_refusal(world, reader) for reader, _ in expected} == {None}
    from src.artifacts.audience import readers_of

    assert readers_of(chat(via_dave)) == {BOB, DAVE}


def test_a_chat_credential_carries_its_conversation_to_the_data_routes(world):
    from app.auth.access import mint_session_jwt

    daves, carols = _agent_row(DAVE), _agent_row(CAROL)
    for session_id, status in (
        (_session(BOB, daves), 200),
        (_session(BOB, carols), 409),
        (_session(BOB, daves, _session(BOB, carols)), 409),
    ):
        headers = {"Authorization": f"Bearer {mint_session_jwt(f'{BOB}@example.com', session_id)}"}
        response = world.c.get(f"/api/artifacts/{world.id}/data/revenue", headers=headers)
        assert response.status_code == status, response.text


def test_a_delegated_child_agent_is_refused_over_its_own_token(world):
    from app.auth.access import mint_agent_session_jwt
    from src.repositories import agents_repo, resource_grants_repo

    resource_grants_repo().ensure_grant(world.allowed, "artifact", world.id)
    daves, carols = _agent_row(DAVE), _agent_row(CAROL)
    agents_repo().set_scope(daves, [("artifact", world.id)], granted_by="admin1")
    for session_id, status in ((_session(BOB, daves), 200), (_session(BOB, daves, _session(BOB, carols)), 409)):
        headers = {"Authorization": f"Bearer {mint_agent_session_jwt(session_id)}"}
        response = world.c.get(f"/api/artifacts/{world.id}/data/revenue", headers=headers)
        assert response.status_code == status, response.text


def test_stored_monitoring_numbers_are_withheld_from_an_agent_of_an_uncovered_owner(world):
    from fastapi import HTTPException

    from app.services import monitoring
    from src.monitoring.authority import provision_default_evaluator, resolve_authority
    from src.repositories import monitoring_repo, resource_grants_repo

    resource_grants_repo().ensure_grant(world.allowed, "artifact", world.id)
    provision_default_evaluator(BOB)
    repo = monitoring_repo()
    row = repo.save_set(BOB, {"name": "Numbers", "scope": "shared", "group_ids": [world.allowed]})
    indicator = repo.save_indicator(
        row["id"], {"name": "Revenue", "source": {"kind": "artifact", "artifact_id": world.id, "query_name": "revenue"}}
    )
    repo.select(BOB, set_id=row["id"])
    row = repo.get_set(row["id"])
    _principal, proof, _profile = resolve_authority(row)
    run = repo.begin_evaluation(row["id"], row["config_revision"])
    repo.claim_evaluation(run["id"], "lease")
    repo.update_evaluation_context(run["id"], "lease", proof)
    now = datetime.now(UTC).isoformat()
    observation = {"indicator_id": indicator["id"], "status": "ready", "value": 7, "refreshed_at": now, "source": {}}
    finding = {"indicator_id": indicator["id"], "status": "open", "headline": "Seven", "explanation": "e"}
    assert repo.publish_evaluation(
        run["id"],
        "lease",
        row["config_revision"],
        proof,
        {"summary": "s", "observations": [observation], "assessments": [], "evidence": [], "evaluated_at": now},
        [finding],
    )
    scope = {"artifact": frozenset({world.id})}
    allowed, refused = _agent(BOB, DAVE, **scope), _agent(BOB, CAROL, **scope)
    behind = _agent(BOB, DAVE, _session(BOB, _agent_row(DAVE), _session(BOB, _agent_row(CAROL))), **scope)
    chat = {"id": BOB, "email": f"{BOB}@example.com", "reader_session_id": _session(BOB, _agent_row(CAROL))}

    assert monitoring.get_evaluation(run["id"], {"id": BOB})["result"]["observations"][0]["value"] == 7
    assert monitoring.get_evaluation(run["id"], allowed)["result"]["observations"][0]["value"] == 7
    assert [f["headline"] for f in monitoring.brief(allowed)["findings"]] == ["Seven"]
    for principal in (refused, behind, chat):
        for read in (
            lambda p: monitoring.get_evaluation(run["id"], p),
            lambda p: monitoring.get_set(row["id"], p),
            lambda p: monitoring.list_findings(p, set_id=row["id"]),
        ):
            with pytest.raises(HTTPException) as gone:
                read(principal)
            assert gone.value.status_code == 404
        assert monitoring.brief(principal)["data"] == [] and monitoring.list_sets(principal)["data"] == []
        assert monitoring.list_findings(principal)["data"] == []


def test_a_report_action_counts_the_owner_of_its_agent(world):
    from src.artifacts import action_runs
    from src.artifacts.errors import ArtifactError
    from src.artifacts.live_data import live_data_service
    from src.artifacts.service import service
    from src.repositories import resource_grants_repo

    actions = []
    for owner in (DAVE, CAROL):
        agent_id = _agent_row(owner, f"agent-{owner}")
        resource_grants_repo().ensure_grant(world.allowed, "agent", agent_id)
        actions.append(
            {
                "id": f"ask-{owner}",
                "label": "Ask",
                "agent_id": agent_id,
                "task": "Look at {revenue}",
                "inputs": {"revenue": "revenue"},
            }
        )
    service().submit_version(
        actor={"id": OWNER},
        artifact_id=world.id,
        content={"markdown": "# v2"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
        actions=actions,
    )
    live_data_service().refresh_shared(_artifact(world), actor_user_id=OWNER)
    assert "7" in action_runs.prepare(_artifact(world), {"id": BOB}, f"ask-{DAVE}", {})["task"]
    with pytest.raises(ArtifactError) as refused:
        action_runs.prepare(_artifact(world), {"id": BOB}, f"ask-{CAROL}", {})
    assert refused.value.code == "action_input_unavailable"


def test_a_grounded_selection_counts_the_chats_agent_owner(world):
    from app.chat.artifact_selection import SelectionTarget
    from app.chat.artifact_selection_rich import ground_rich, parse_rich_selection
    from src.repositories import users_repo

    target = SelectionTarget(artifact=_artifact(world), ref=world.id, version=1)
    pick = parse_rich_selection({"kind": "pick", "text": "Revenue", "query": "revenue"})
    user = users_repo().get_by_id(BOB)

    def names(owner: str) -> list[str]:
        grounded = ground_rich(user, target, pick, session_id=_session(BOB, _agent_row(owner)))
        return [d.name for d in grounded.data] + [d["reason"] for d in grounded.dropped]

    assert (names(DAVE), names(CAROL)) == (["revenue"], ["audience_exceeded"])


def test_pins_status_presence_and_engagement_follow_the_reader(world):
    import time

    from app.artifacts.presence import access_holds
    from src.artifacts.engagement import _named_reader_holds
    from src.repositories import artifact_visits_repo, home_pins_repo

    seen: dict[str, tuple] = {}
    for uid in (BOB, CAROL):
        home_pins_repo().add(uid, world.id, "revenue", limit=8)
        pins = world.c.get("/api/me/home/pins?with_values=true", headers=_bearer(uid)).json()["pins"]
        status = _data(world, uid, "data-status?version=1")
        binding = {"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": uid, "rsid": f"rs-{uid}"}
        grant = {"usr": uid, "gen": _artifact(world)["share_generation"], "bnd": binding}
        visit = str(uuid.uuid4())
        artifact_visits_repo().admit_named(
            visit_id=visit,
            artifact_id=world.id,
            user_id=uid,
            reader_binding=binding,
            page_id=None,
            version_number=1,
            utm={},
        )
        seen[uid] = (
            [(p.get("last_value") or {}).get("rows") for p in pins],
            (status.status_code, status.json().get("detail")),
            access_holds(_artifact(world), grant) is not None,
            _named_reader_holds(visit, _artifact(world)),
        )
    assert seen[BOB] == ([[[7]]], (200, None), True, True)
    assert seen[CAROL] == ([None], (409, {"error": "audience_exceeded", "reason": "reader"}), False, False)
    _switch(False)
    assert _data(world, BOB, "data-status?version=1").json() == {"detail": {"error": "audience_exceeded"}}


def test_the_numbers_page_is_refused_to_the_uncovered_person(world, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: True)
    host = TestClient(world.c.app, base_url=f"https://{HOST}")
    navigate = {"sec-fetch-mode": "navigate", "sec-fetch-dest": "document", "accept": "text/html"}
    url = f"/p/{_artifact(world)['share_id']}/numbers"

    def status(uid: str) -> int:
        minted = world.c.post("/auth/tokens", json={"name": f"pat-{uid}"}, headers=_bearer(uid))
        token = minted.json()["token"]
        return host.get(url, headers={**navigate, "Authorization": f"Bearer {token}"}).status_code

    assert (status(BOB), status(CAROL)) == (200, 409)


def test_the_preview_renderer_and_the_anonymous_snapshot_stay_strict(world):
    from app.artifacts.reader_auth import mint_data_token
    from src.artifacts import previews
    from src.artifacts.audience import everyone_group_id
    from src.repositories import artifact_previews_repo, artifacts_repo, users_repo

    artifact_previews_repo().enqueue(world.id, 1, "new_version")
    lease = artifact_previews_repo().claim(lease_s=60, max_attempts=3)["lease_token"]
    host = TestClient(world.c.app, base_url=f"https://{HOST}")

    def preview():
        pub = _artifact(world)
        head = artifacts_repo().get_version(world.id, int(pub["head_version"]))
        token = mint_data_token(
            pub,
            user_id=None,
            version_number=1,
            queries_hash=head["queries_hash"],
            read_only=True,
            binding={
                "sb": "preview",
                "art": world.id,
                "ver": 1,
                "lease": lease,
                "auth": previews.authority_of(pub),
            },
        )
        return host.get(f"/p/{pub['share_id']}/data/revenue", headers={"Authorization": f"Bearer {token}"})

    refused = preview()
    assert (refused.status_code, refused.json().get("reason")) == (403, "artifact")
    with artifacts_repo().engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, world.id, {BOB: "read"}, actor_id=OWNER)
    assert preview().json()["rows"] == [[7]]

    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET visibility = 'public', public_snapshot_allowed = TRUE WHERE id = :i"),
            {"i": world.id},
        )
    url = f"/p/{_artifact(world)['share_id']}/data/revenue"
    refused = host.get(url)
    assert (refused.status_code, refused.json().get("reason")) == (403, "artifact")
    users_repo().set_artifact_audience(world.account, [everyone_group_id()])
    assert host.get(url).json()["rows"] == [[7]]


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


def test_data_settings_count_the_artifact_part_and_offers_stay_strict(world):
    for on, status in ((True, 200), (False, 409)):
        _switch(on)
        settings = world.c.put(
            f"/api/artifacts/{world.id}/data-settings",
            json={"data_mode": "shared", "data_identity_user_id": world.account},
            headers=world.owner,
        )
        assert settings.status_code == status, settings.text
    assert settings.json()["detail"]["error"] == "audience_exceeded"
    _switch(True)
    offer = world.c.post(f"/api/artifacts/{world.id}/ownership-transfer", json={"to_user_id": BOB}, headers=world.owner)
    assert offer.status_code == 409 and offer.json()["detail"]["error"] == "audience_exceeded"
