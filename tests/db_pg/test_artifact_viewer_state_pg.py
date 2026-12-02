from __future__ import annotations

import hashlib
import types
import uuid

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
OWNER, BOB, CAROL, STRANGER = "analyst1", "vsbob1", "vscarol1", "vsnone1"
ADMIN = "admin1"
EMAILS = {OWNER: "analyst@test.com", BOB: "vsbob@test.com", CAROL: "vscarol@test.com", STRANGER: "vsnone@test.com"}
NO_STORE = "private, no-store"
RAW_ERROR = "Binder Error: column secret_value = 'ACME-42' not found"
BOB_REFRESHED = "2026-11-13T10:00:00+00:00"
CAROL_REFRESHED = "2026-11-13T11:11:11+00:00"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setattr("app.api.sharing.notify_new_grantees", lambda *a, **k: None)


class FakeLive:
    def __init__(self) -> None:
        self.calls: list[tuple[int | None, str | None]] = []
        self.cached: dict[str, dict] = {
            BOB: {"refreshed_at": BOB_REFRESHED, "last_attempt_at": BOB_REFRESHED, "last_error": RAW_ERROR},
            CAROL: {"refreshed_at": CAROL_REFRESHED, "last_attempt_at": CAROL_REFRESHED},
        }

    def manifest_for(self, artifact: dict, *, viewer: dict | None = None) -> dict:
        who = str(viewer["id"]) if viewer else None
        self.calls.append((artifact.get("head_version"), who))
        first = {"name": "revenue", "refreshed_at": None, "stale_seconds": None, "last_attempt_at": None}
        first.update({"last_error": None, "truncated": False})
        second = {"name": "tickets", "refreshed_at": None, "over": "fetches", "complete": False}
        if who in self.cached:
            first.update(self.cached[who])
            if who == BOB:
                first["missing_columns"] = {"sales": ["amount"], "crm": ["amount"]}
            second["refusal"] = {
                "kind": "needs_connection",
                "source": "Linear",
                "source_id": "bad id!" if who == BOB else "linear",
                "connect_url": "https://elsewhere.example/connect",
            }
        return {
            "mode": artifact.get("data_mode"),
            "queries": [first, second],
            "generation": 0,
            "refresh_min_interval_s": 300,
            "can_refresh": viewer is not None,
            "next_allowed_at": None,
        }

    def manifest(self, artifact: dict):
        return types.SimpleNamespace(fetches=[], queries=[])


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("the artifact viewer state routes read Postgres-only state (A3 ratchet)")
    import app.switches
    from app.api.artifact_viewer_state import _live
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    switches = {"artifact_viewer": True, "artifact_reader_version": True, "artifact_live_cursors": True}
    real = app.switches.switch_value
    monkeypatch.setattr("app.switches.switch_value", lambda name: switches[name] if name in switches else real(name))
    for uid in (BOB, CAROL, STRANGER):
        users_repo().create(id=uid, email=EMAILS[uid], name=uid.title())
    client = seeded_app_both["client"]
    live = FakeLive()
    client.app.dependency_overrides[_live] = lambda: live
    tokens = {uid: {"Authorization": f"Bearer {create_access_token(uid, EMAILS[uid])}"} for uid in EMAILS}
    yield types.SimpleNamespace(client=client, tokens=tokens, switches=switches, live=live)
    client.app.dependency_overrides.pop(_live, None)


def _sql(statement: str, **params) -> None:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def _artifact(world) -> dict:
    from src.artifacts.code_review import POLICY_VERSION, binding_for
    from src.repositories import artifacts_repo

    created = world.client.post("/api/artifacts", json={"markdown": "# One"}, headers=world.tokens[OWNER])
    assert created.status_code == 201, created.text
    artifact = created.json()
    shared = world.client.put(
        f"/api/sharing/artifact/{artifact['id']}",
        json={"users": [{"email": EMAILS[BOB], "level": "read"}, {"email": EMAILS[CAROL], "level": "manage"}]},
        headers=world.tokens[OWNER],
    )
    assert shared.status_code == 200, shared.text
    published = world.client.post(
        f"/api/artifacts/{artifact['id']}/versions",
        json={"markdown": "# Two", "base_version": 1},
        headers=world.tokens[CAROL],
    )
    assert published.status_code == 201, published.text
    _sql(
        "UPDATE artifact_versions SET code_review_state = 'approved', code_review_policy = :p, author_user_id = :a "
        "WHERE artifact_id = :id AND number = 1",
        p=POLICY_VERSION,
        a=ADMIN,
        id=artifact["id"],
    )
    _sql(
        "UPDATE artifact_versions SET author_user_id = :a WHERE artifact_id = :id AND number = 2",
        a=ADMIN,
        id=artifact["id"],
    )
    first = artifacts_repo().get_version(artifact["id"], 1)
    _sql(
        "UPDATE artifact_versions SET code_review_binding = :b WHERE artifact_id = :id AND number = 1",
        b=binding_for(first),
        id=artifact["id"],
    )
    artifacts_repo().set_data_settings(artifact["id"], data_mode="viewer", data_identity_user_id=None)
    return artifact


def _status(world, artifact: dict, who: str | None = None, *, headers: dict | None = None, **params):
    query = {"version": 1, **params}
    return world.client.get(
        f"/api/artifacts/{artifact['id']}/data-status", params=query, headers=headers or world.tokens[who]
    )


def _pat(user_id: str) -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=user_id, email=EMAILS[user_id], token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="viewer-state-pat",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
    )
    return {"Authorization": f"Bearer {token}"}


def _agent(person: str, artifact_id: str):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="s-agent",
        agent_id="agt-reader",
        owner_user_id=person,
        owner_email=EMAILS[person],
        intersection={"artifact": frozenset({artifact_id})},
        caller_user_id=person,
        caller_email=EMAILS[person],
    )


def _as_principal(world, principal):
    from app.auth.dependencies import get_current_user

    world.client.app.dependency_overrides[get_current_user] = lambda: principal


def _view_as(monkeypatch, target: str) -> None:
    ticket = types.SimpleNamespace(viewer_user_id=ADMIN, target_user_id=target)
    monkeypatch.setattr("app.auth.view_as.active_ticket", lambda: ticket)


def _per_reader_absent(body: dict) -> None:
    assert body["refreshed_at"] is None
    assert body["last_error"] is None
    assert body["refusals"] == []
    assert body["missing_columns"] == []
    assert body["can_refresh"] is False
    assert body["next_allowed_at"] is None


def test_a_held_version_shows_no_reader_state_and_the_approved_one_shows_the_readers_own(world, monkeypatch):
    from src.artifacts import code_review

    scheduled: list = []
    real_hold = code_review._version_hold
    monkeypatch.setattr(
        code_review,
        "_version_hold",
        lambda *a, **k: scheduled.append(k.get("schedule")) or real_hold(*a, **k),
    )
    artifact = _artifact(world)

    held = _status(world, artifact, BOB, version=2)
    assert held.status_code == 200, held.text
    body = held.json()
    assert body["reader"] == "self"
    assert body["held"]["state"] == "pending"
    assert body["contact"]["owner_email"] == EMAILS[OWNER]
    assert body["readers_note"] is None
    _per_reader_absent(body)
    assert world.live.calls[-1][1] is None

    shown = _status(world, artifact, BOB, version=1).json()
    assert shown["held"] is None and shown["contact"] is None
    assert shown["refreshed_at"] == BOB_REFRESHED
    assert shown["can_refresh"] is True
    assert world.live.calls[-1] == (1, BOB)
    assert scheduled and not any(scheduled)


def test_two_readers_each_get_only_their_own_state_and_only_a_manager_gets_the_readers_note(world):
    artifact = _artifact(world)

    bob = _status(world, artifact, BOB)
    carol = _status(world, artifact, CAROL)
    assert bob.json()["refreshed_at"] == BOB_REFRESHED
    assert carol.json()["refreshed_at"] == CAROL_REFRESHED
    missing = [{"query": "revenue", "column": column} for column in ("sales.amount", "crm.amount")]
    assert (bob.json()["missing_columns"], carol.json()["missing_columns"]) == (missing, [])
    assert CAROL_REFRESHED not in bob.text and BOB_REFRESHED not in carol.text
    assert _status(world, artifact, CAROL, version=2).json()["readers_note"]
    assert _status(world, artifact, BOB, version=2).json()["readers_note"] is None


def test_query_errors_and_refusals_come_back_only_as_approved_codes_and_valid_ids(world):
    from src.artifacts.reader_data_status import ERROR_MESSAGES

    artifact = _artifact(world)
    bob = _status(world, artifact, BOB)
    body = bob.json()
    expected = {"query": "revenue", "code": "refresh_failed", "message": ERROR_MESSAGES["refresh_failed"]}
    assert body["last_error"] == expected
    assert "ACME-42" not in bob.text and "secret_value" not in bob.text
    assert body["refusals"][0]["source_id"] is None
    assert "connect_url" not in bob.text
    carol = _status(world, artifact, CAROL).json()
    assert carol["refusals"][0]["source_id"] == "linear"
    assert body["incomplete"] is False


def test_a_personal_access_token_gets_no_per_reader_state(world):
    artifact = _artifact(world)
    response = _status(world, artifact, headers=_pat(BOB))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["reader"] == "non_interactive"
    _per_reader_absent(body)
    assert body["frame"]["state"] == "unknown"
    assert world.live.calls[-1][1] is None


def test_an_agent_principal_gets_no_per_reader_state(world):
    artifact = _artifact(world)
    _as_principal(world, _agent(BOB, artifact["id"]))
    try:
        response = world.client.get(f"/api/artifacts/{artifact['id']}/data-status", params={"version": 1})
    finally:
        from app.auth.dependencies import get_current_user

        world.client.app.dependency_overrides.pop(get_current_user, None)
    assert response.status_code == 200, response.text
    assert response.json()["reader"] == "non_interactive"
    _per_reader_absent(response.json())


def test_a_view_as_session_gets_no_per_reader_state_and_no_chat(world, monkeypatch):
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    artifact = _artifact(world)
    own = world.client.get(f"/api/artifacts/{artifact['id']}?include=viewer", headers=world.tokens[BOB])
    assert own.json()["viewer"]["may_start_chat"] is True
    _view_as(monkeypatch, BOB)
    body = _status(world, artifact, BOB).json()
    assert body["reader"] == "view_as"
    _per_reader_absent(body)
    seen = world.client.get(f"/api/artifacts/{artifact['id']}?include=viewer", headers=world.tokens[BOB])
    assert seen.json()["viewer"]["may_start_chat"] is False


def test_the_frame_ticket_tells_whether_the_frame_still_has_live_data(world):
    artifact = _artifact(world)
    minted = world.client.post(
        f"/api/artifacts/{artifact['id']}/embed-codes",
        json={"versions": [1], "purpose": "view"},
        headers=world.tokens[BOB],
    )
    assert minted.status_code == 200, minted.text
    ticket = minted.json()["frames"]["1"]
    plain = world.client.post(
        f"/api/artifacts/{artifact['id']}/embed-codes", json={"versions": [1]}, headers=world.tokens[BOB]
    )
    assert "frames" not in plain.json()

    assert _status(world, artifact, BOB, frame=ticket).json()["frame"] == {"state": "connected", "reason": None}
    assert _status(world, artifact, BOB).json()["frame"]["state"] == "unknown"
    assert _status(world, artifact, CAROL, frame=ticket).json()["frame"]["state"] == "unknown"
    assert _status(world, artifact, BOB, version=2, frame=ticket).json()["frame"]["state"] == "unknown"
    _sql("UPDATE artifacts SET share_generation = share_generation + 1 WHERE id = :id", id=artifact["id"])
    moved = _status(world, artifact, BOB, frame=ticket).json()["frame"]
    assert moved == {"state": "disconnected", "reason": "sharing_changed"}


def test_every_answer_is_private_and_the_routes_are_gone_with_the_switch_off(world):
    artifact = _artifact(world)
    base = f"/api/artifacts/{artifact['id']}"
    ok = _status(world, artifact, BOB)
    assert ok.headers["cache-control"] == NO_STORE
    progress = world.client.get(f"{base}/data-progress", params={"version": 1}, headers=world.tokens[BOB])
    assert progress.json() == {"state": "idle"} and progress.headers["cache-control"] == NO_STORE
    invalid = world.client.get(f"{base}/data-status", headers=world.tokens[BOB])
    assert invalid.status_code == 422 and invalid.headers["cache-control"] == NO_STORE
    hidden = _status(world, artifact, STRANGER)
    assert hidden.status_code == 404 and hidden.headers["cache-control"] == NO_STORE
    gone = world.client.get(f"{base}/data-status", params={"version": 9}, headers=world.tokens[BOB])
    assert gone.status_code == 404 and gone.json()["detail"]["error"] == "version_not_found"

    world.switches["artifact_viewer"] = False
    for method, path, kwargs in (
        ("get", f"{base}/data-status", {"params": {"version": 1}}),
        ("get", f"{base}/data-progress", {"params": {"version": 1}}),
        ("get", f"{base}/presence", {"params": {"version": 1}}),
        ("put", "/api/me/artifact-live-cursors", {"json": {"visibility": "hidden"}}),
    ):
        response = getattr(world.client, method)(path, headers=world.tokens[BOB], **kwargs)
        assert response.status_code == 404, (path, response.text)
        assert response.json()["detail"]["error"] == "artifact_viewer_disabled"
        assert response.headers["cache-control"] == NO_STORE


class _Room:
    def __init__(self, peers: list) -> None:
        self.local = {str(n): peer for n, peer in enumerate(peers)}

    def count(self) -> int:
        return len({peer.user_key for peer in self.local.values() if peer.visible})


def _peer(key: str, name: str, visible: bool = True):
    return types.SimpleNamespace(user_key=key, name=name, colour="#123456", visible=visible)


def test_the_roster_lists_only_shown_readers_to_a_person_in_their_own_session(world, monkeypatch):
    from app.api import artifact_viewer_state
    from app.artifacts import presence
    from src.repositories import audit_repo

    artifact = _artifact(world)
    _sql("UPDATE artifacts SET reader_menu = TRUE WHERE id = :id", id=artifact["id"])
    room = _Room([_peer("k1", "Carol"), _peer("k1", "Carol"), _peer("k2", "Hidden Harry", visible=False)])
    rooms = {presence.room_key(artifact["id"], 1, None): room}
    monkeypatch.setattr("app.artifacts.presence_hub.hub", lambda: types.SimpleNamespace(rooms=rooms))
    artifact_viewer_state._ROSTER_AUDIT.reset()
    url = f"/api/artifacts/{artifact['id']}/presence"
    seen = world.client.get(f"/api/artifacts/{artifact['id']}", headers=world.tokens[BOB]).json()["head_version"]

    first = world.client.get(url, params={"version": 1}, headers=world.tokens[BOB])
    assert first.status_code == 200, first.text
    assert first.json() == {
        "enabled": True,
        "visibility": "unset",
        "count": 1,
        "people": [{"u": "k1", "name": "Carol", "colour": "#123456"}],
        "head_version": seen,
    }
    assert first.headers["cache-control"] == NO_STORE
    world.client.get(url, params={"version": 1}, headers=world.tokens[BOB])
    rows, _ = audit_repo().query(action="artifact.presence.read", limit=10)
    assert len([r for r in rows if r.get("user_id") == BOB]) == 1

    pat = world.client.get(url, params={"version": 1}, headers=_pat(BOB)).json()
    assert pat == {"enabled": False, "visibility": "unset", "count": 0, "people": [], "head_version": seen}
    assert world.client.get(url, params={"version": 1}, headers=world.tokens[STRANGER]).status_code == 404
    world.switches["artifact_live_cursors"] = False
    assert world.client.get(url, params={"version": 1}, headers=world.tokens[BOB]).json()["enabled"] is False


def test_only_a_person_in_their_own_session_can_choose_to_be_shown(world, monkeypatch):
    from src.repositories import user_preferences_repo

    refreshed: list[str] = []
    monkeypatch.setattr("app.artifacts.presence_hub.refresh_visibility", lambda uid: refreshed.append(uid))
    artifact = _artifact(world)
    url = "/api/me/artifact-live-cursors"

    refused = world.client.put(url, json={"visibility": "visible"}, headers=_pat(BOB))
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "interactive_session_required"
    _as_principal(world, _agent(BOB, artifact["id"]))
    try:
        assert world.client.put(url, json={"visibility": "visible"}).status_code == 403
    finally:
        from app.auth.dependencies import get_current_user

        world.client.app.dependency_overrides.pop(get_current_user, None)
    assert user_preferences_repo().get_artifact_live_cursors(BOB) == "unset"

    shown = world.client.put(url, json={"visibility": "visible"}, headers=world.tokens[BOB])
    assert shown.status_code == 200 and shown.json() == {"visibility": "visible"}
    assert shown.headers["cache-control"] == NO_STORE
    assert user_preferences_repo().get_artifact_live_cursors(BOB) == "visible"
    assert refreshed == [BOB]

    _view_as(monkeypatch, BOB)
    assert world.client.put(url, json={"visibility": "hidden"}, headers=world.tokens[BOB]).status_code == 403
    assert user_preferences_repo().get_artifact_live_cursors(BOB) == "visible"


def test_the_viewer_payload_carries_the_status_bar_settings_as_currently_configured(world, monkeypatch):
    from app import instance_config

    artifact = _artifact(world)
    real = instance_config.artifacts_config
    settings = {"status_bars_draft_mode": "full", "status_bars_expiry_warning_days": 3}
    monkeypatch.setattr(instance_config, "artifacts_config", lambda: {**real(), **settings})
    url = f"/api/artifacts/{artifact['id']}?include=viewer"
    first = world.client.get(url, headers=world.tokens[BOB]).json()["viewer"]["status_bars"]
    assert first == {"draft_mode": "full", "expiry_warning_days": 3, "status_enabled": True}
    settings.update(status_bars_draft_mode="badge", status_bars_expiry_warning_days=21)
    second = world.client.get(url, headers=world.tokens[BOB]).json()["viewer"]["status_bars"]
    assert second == {"draft_mode": "badge", "expiry_warning_days": 21, "status_enabled": True}
    comments = world.client.get(f"/api/artifacts/{artifact['id']}/comments", headers=world.tokens[BOB]).json()
    assert isinstance(comments["page_passages"], bool)


def _live_status(world, artifact: dict, who: str | None = None, *, headers: dict | None = None, **params):
    return world.client.get(
        f"/api/artifacts/{artifact['id']}/live-data-status",
        params=params or None,
        headers=headers if headers is not None else world.tokens[who],
    )


def _scope(body: dict) -> tuple:
    return body["scope"], body["reason"]


def test_r9_agent_data_status_needs_only_artifacts_and_says_whose_numbers_it_reports(world):
    artifact = _artifact(world)
    world.switches["artifact_viewer"] = False
    world.live.cached[BOB].update(
        row_count=3, result_duration_ms=2000, last_attempt_duration_ms=60000, last_attempt_status="failed"
    )

    own = _live_status(world, artifact, BOB, version=1)
    assert own.status_code == 200, own.text
    assert own.headers["cache-control"] == NO_STORE
    body = own.json()
    assert _scope(body) == ("personal", None)
    revenue, tickets = body["queries"]
    assert (revenue["name"], revenue["state"], revenue["row_count"]) == ("revenue", "ready", 3)
    assert tickets["state"] == "refused" and tickets["refusal_kind"] == "needs_connection"
    timing = (revenue["result_duration_ms"], revenue["last_attempt_duration_ms"], revenue["last_attempt_status"])
    assert timing == (2000, 60000, "failed")
    assert revenue["error"]["code"] == "refresh_failed"
    assert "ACME-42" not in own.text and "secret_value" not in own.text

    pat = _live_status(world, artifact, headers=_pat(BOB), version=1).json()
    assert _scope(pat) == ("none", "not_observable_to_this_credential") and pat["queries"] == []
    _as_principal(world, _agent(BOB, artifact["id"]))
    try:
        agent = world.client.get(f"/api/artifacts/{artifact['id']}/live-data-status", params={"version": 1})
    finally:
        from app.auth.dependencies import get_current_user

        world.client.app.dependency_overrides.pop(get_current_user, None)
    assert agent.status_code == 200, agent.text
    assert _scope(agent.json()) == ("none", "not_observable_to_this_credential")

    assert _scope(_live_status(world, artifact, OWNER, version=1).json()) == ("personal", "no_kept_result")
    assert _scope(_live_status(world, artifact, BOB, version=2).json()) == ("none", "held")
    assert _live_status(world, artifact, BOB).status_code == 200
    assert _live_status(world, artifact, STRANGER, version=1).status_code == 404


def test_r9_a_token_reads_the_shared_state_and_never_run_differs_from_not_observable(world, monkeypatch):
    artifact = _artifact(world)
    _sql("UPDATE artifacts SET data_mode = 'shared' WHERE id = :id", id=artifact["id"])
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda *a, **k: None)

    response = _live_status(world, artifact, headers=_pat(BOB), version=2)
    assert response.status_code == 200, response.text
    body = response.json()
    assert _scope(body) == ("shared", "never_run")
    assert [q["state"] for q in body["queries"]] == ["not_run", "not_run"]
    assert world.live.calls[-1][1] is None


def test_a_version_whose_data_is_not_served_is_never_labelled_with_the_served_numbers(world, monkeypatch):
    artifact = _artifact(world)
    _sql("UPDATE artifacts SET data_mode = 'shared' WHERE id = :id", id=artifact["id"])
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda *a, **k: None)
    pat = _pat(BOB)
    calls = len(world.live.calls)

    old = _live_status(world, artifact, headers=pat, version=1)
    assert old.status_code == 200, old.text
    body = old.json()
    assert _scope(body) == ("none", "version_not_current")
    assert (body["version"], body["served_version"], body["queries"]) == (1, 2, [])
    assert len(world.live.calls) == calls

    current = _live_status(world, artifact, headers=pat).json()
    assert (current["version"], current["served_version"], current["scope"]) == (2, 2, "shared")


def test_r13_agent_data_status_is_gone_with_artifacts_off(world, monkeypatch):
    artifact = _artifact(world)
    monkeypatch.setattr("app.artifacts.access.artifacts_enabled", lambda: False)
    response = _live_status(world, artifact, BOB, version=1)
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "artifacts_disabled"
    assert response.headers["cache-control"] == NO_STORE
