from __future__ import annotations

import re
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from starlette.testclient import TestClient

from tests.db_pg import test_artifact_reader_check_pg as base
from tests.db_pg.test_artifact_reader_check_pg import (
    BOB,
    CAROL,
    DAVE,
    HOST,
    OWNER,
    _agent,
    _agent_row,
    _artifact,
    _bearer,
    _channel,
    _data,
    _monitoring,
    _refusal,
    _session,
    _switch,
)

_artifacts_env = base._artifacts_env
world = base.world
pytestmark = pytest.mark.pg_only

API = "/api/admin/artifact-data-approvals"


@pytest.fixture(autouse=True)
def _named_tables(monkeypatch):
    from src.artifacts.live_data import LiveDataService

    monkeypatch.setattr(
        LiveDataService, "_query_tables", lambda self, sql: sorted(set(re.findall(r"t_\w+", sql))) or ["t_sales"]
    )
    monkeypatch.setattr("app.api.sharing._charge_outcome_call", lambda user_id: None)
    monkeypatch.setattr(LiveDataService, "_can_read", lambda self, viewer, table: True)


def _outcome(world, headers=None) -> dict:
    response = world.c.post(f"/api/sharing/artifact/{world.id}/outcome", json={}, headers=headers or world.admin)
    assert response.status_code == 200, response.text
    return response.json()


def _grant(world, *people: str, headers=None, **body):
    body.setdefault("expected_tables", (_outcome(world)["data_tables"] or {}).get("fingerprint", ""))
    return world.c.post(
        API,
        json={"artifact_id": world.id, "user_ids": list(people or (CAROL,)), **body},
        headers=headers or world.admin,
    )


def _rows(sql: str = "SELECT * FROM artifact_data_approvals ORDER BY created_at, id", **params) -> list[dict]:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.connect() as conn:
        return [dict(r) for r in conn.execute(sa.text(sql), params).mappings()]


def _audit(action: str) -> list[dict]:
    rows = _rows("SELECT * FROM audit_log WHERE action = :a ORDER BY timestamp", a=f"artifact.data_approval.{action}")
    return [row for row in rows if "status" not in str(row["params"])]


def _run(fn) -> None:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        fn(artifacts_repo(), conn)


def _browser(uid: str):
    from src.artifacts.session_readers import BrowserReader

    return BrowserReader({"id": uid})


def _org(**over) -> dict:
    return {"k": "session", "iat": int(time.time()), "exp": int(time.time()) + 900, "person": True, **over}


def _cookie(uid: str, org: dict | None) -> dict:
    return {"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": uid, "rsid": f"rs-{uid}", "org": org}


def _host_call(world, uid: str, binding: dict, path: str = "data/revenue", method: str = "GET", **mint):
    from app.artifacts.reader_auth import mint_data_token
    from src.repositories import artifacts_repo

    pub = _artifact(world)
    head = artifacts_repo().get_version(world.id, int(pub["head_version"]))
    token = mint_data_token(
        pub, user_id=uid, version_number=head["number"], queries_hash=head["queries_hash"], binding=binding, **mint
    )
    host = TestClient(world.c.app, base_url=f"https://{HOST}")
    return host.request(method, f"/p/{pub['share_id']}/{path}", headers={"Authorization": f"Bearer {token}"})


def _chat_bound(uid: str) -> dict:
    from app.auth.jwt import create_access_token

    claims = {"driving_chat_session_id": "s1"}
    token = create_access_token(uid, "admin@example.com", extra_claims=claims)
    return {"Authorization": f"Bearer {token}"}


def _pat(uid: str) -> dict:
    import hashlib

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(uid, f"{uid}@example.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=uid,
        name="pat",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id[:8],
        expires_at=None,
    )
    return {"Authorization": f"Bearer {token}"}


def test_the_numbers_open_in_the_persons_own_browser_only(world):
    from app.artifacts.reader_auth import bound_reader
    from app.auth.access import mint_session_jwt
    from src.artifacts.session_readers import SessionReaders
    from src.repositories import home_pins_repo

    home_pins_repo().add(CAROL, world.id, "revenue", limit=8)
    assert _data(world, CAROL).status_code == 409
    granted = _grant(world)
    assert granted.status_code == 201, granted.text

    assert _data(world, CAROL).json()["rows"] == [[7]]
    assert _data(world, CAROL, "data").json()["snapshots"]["revenue"]["rows"] == [[7]]
    assert _data(world, CAROL, "data-status?version=1").status_code == 200
    assert _data(world, CAROL, "data/asked/runs/none").json()["detail"]["error"] == "run_not_found"
    pins = world.c.get("/api/me/home/pins?with_values=true", headers=_bearer(CAROL)).json()["pins"]
    assert [p["last_value"]["rows"] for p in pins] == [[[7]]]
    for path, method in (("data/revenue", "GET"), ("data", "GET"), ("data/token", "POST")):
        assert _host_call(world, CAROL, _cookie(CAROL, _org()), path, method).status_code == 200, path

    chat = f"Bearer {mint_session_jwt(f'{CAROL}@example.com', _session(CAROL))}"
    for headers in (_pat(CAROL), {"Authorization": chat}):
        assert _data(world, CAROL).status_code == 200
        refused = world.c.get(f"/api/artifacts/{world.id}/data/revenue", headers=headers)
        assert (refused.status_code, refused.json()["detail"]["reason"]) == (409, "reader")
    for binding, mint in (
        (_cookie(CAROL, None), {}),
        (_cookie(CAROL, _org(person=None)), {}),
        ({**_cookie(CAROL, _org()), "sadm": DAVE}, {}),
        (_cookie(CAROL, _org()), {"read_only": True}),
        ({**_cookie(CAROL, _org()), "sb": "code", "cms": int(time.time() * 1000) - 1, "cadm": DAVE}, {}),
    ):
        for path, method in (("data/revenue", "GET"), ("data/token", "POST")):
            refused = _host_call(world, CAROL, binding, path, method, **mint)
            assert (refused.status_code, refused.json()["reason"]) == (403, "reader"), binding
    agent = _agent_row(CAROL)
    for reader in (
        {"id": CAROL},
        {"id": CAROL, "reader_session_id": _session(CAROL)},
        (_browser(CAROL), SessionReaders(_session(CAROL))),
        (_browser(CAROL),),
        _agent(CAROL, CAROL, _session(CAROL, agent)),
        _channel(CAROL, (CAROL,)),
        _monitoring((CAROL,)),
        bound_reader({"id": CAROL}, {"sb": "pat", "sadm": CAROL, "org": _org()}),
    ):
        assert _refusal(world, reader) == "reader", reader
    assert _refusal(world, _browser(CAROL)) is None
    knowledge = _data(world, CAROL, "knowledge").json()["live_data"]
    assert knowledge["error"] == "audience_exceeded"


def test_a_chat_or_connector_credential_never_yields_a_person_origin(world):
    from starlette.requests import Request

    from app.artifacts.reader_auth import browser_reader, origin_credential, person_origin
    from app.auth.jwt import create_access_token
    from src.artifacts.session_readers import BrowserReader

    def request(**claims) -> Request:
        token = create_access_token(CAROL, f"{CAROL}@example.com", extra_claims=claims)
        headers = [(b"authorization", f"Bearer {token}".encode())]
        return Request({"type": "http", "headers": headers, "state": {}, "method": "GET", "path": "/"})

    for claims, person in (
        ({}, True),
        ({"scope": "chat"}, False),
        ({"scope": "mcp-oauth"}, False),
        ({"chat_session_id": "s1"}, False),
        ({"driving_chat_session_id": "s1"}, False),
    ):
        found = request(**claims)
        assert person_origin(origin_credential(found)) is person, claims
        assert isinstance(browser_reader(found, {"id": CAROL}), BrowserReader) is person, claims
    assert browser_reader(request(), {"id": CAROL, "reader_session_id": "s1"}) == {
        "id": CAROL,
        "reader_session_id": "s1",
    }


def _publish(world, sql: str) -> int:
    body = {
        "markdown": f"# Doc {sql}",
        "queries": [{"name": "revenue", "sql": sql}],
        "base_version": _artifact(world)["head_version"],
    }
    response = world.c.post(f"/api/artifacts/{world.id}/versions", json=body, headers=world.owner)
    assert response.status_code in (200, 201), response.text
    return int(_artifact(world)["head_version"])


def _remove_and_readd(world) -> None:
    for grants in ({BOB: "read", DAVE: "read"}, {BOB: "read", CAROL: "read", DAVE: "read"}):
        _run(lambda repo, conn, g=grants: repo.replace_user_grants(conn, world.id, g, actor_id=OWNER))


def _trash_and_restore(world) -> None:
    from src.artifacts.service import service

    actor = {"id": OWNER, "level": "owner"}
    service().trash(actor=actor, artifact_id=world.id)
    service().restore(actor=actor, artifact_id=world.id)


def _account_there_and_back(world) -> None:
    from src.repositories import artifacts_repo

    for identity in ("admin1", world.account):
        artifacts_repo().set_data_settings(world.id, data_identity_user_id=identity)


def _mode_there_and_back(world) -> None:
    from src.repositories import artifacts_repo

    for mode in ("none", "shared"):
        artifacts_repo().set_data_settings(world.id, data_mode=mode)


def _tables_there_and_back(world) -> None:
    _publish(world, "SELECT 7 AS n -- t_sales t_payroll")
    _publish(world, "SELECT 7 AS n")


def _ended_share_reopened(world) -> None:
    from src.repositories import artifact_access_ends_repo

    _end_share(world)
    artifact_access_ends_repo().delete(world.id, "user", CAROL)


def _ended_share_extended(world) -> None:
    from src.repositories import artifact_access_ends_repo

    _end_share(world)
    artifact_access_ends_repo().set(world.id, "user", CAROL, datetime.now(UTC) + timedelta(days=3), set_by=OWNER)


def _end_share(world) -> None:
    from src.repositories import artifact_access_ends_repo

    artifact_access_ends_repo().set(world.id, "user", CAROL, datetime.now(UTC) - timedelta(minutes=1), set_by=OWNER)


def _transfer(world) -> None:
    for owner in (BOB, OWNER):
        _run(lambda repo, conn, o=owner: repo.update_settings_in(conn, world.id, owner_user_id=o))


@pytest.mark.parametrize(
    "change,reason",
    [
        (_remove_and_readd, "access_removed"),
        (_trash_and_restore, "trashed"),
        (_account_there_and_back, "account_changed"),
        (_mode_there_and_back, "account_changed"),
        (_tables_there_and_back, "tables_changed"),
        (_ended_share_reopened, "share_ended"),
        (_ended_share_extended, "share_ended"),
        (_transfer, "owner_changed"),
    ],
)
def test_undoing_a_change_never_revives_an_approval(world, change, reason):
    assert _grant(world).status_code == 201
    assert _refusal(world, _browser(CAROL)) is None
    change(world)
    assert _refusal(world, _browser(CAROL)) == "reader"
    assert [(r["status"], r["lapse_reason"]) for r in _rows()] == [("lapsed", reason)]
    assert [a["resource"] for a in _audit("lapsed")] == [f"artifact:{world.id}"]
    assert _grant(world).status_code == 201
    assert _refusal(world, _browser(CAROL)) is None


def test_fewer_tables_and_an_unrelated_save_keep_the_approval(world):
    _publish(world, "SELECT 7 AS n -- t_sales t_payroll")
    assert _grant(world).status_code == 201
    _publish(world, "SELECT 7 AS n")
    people = [{"email": f"{uid}@example.com", "level": "read"} for uid in (BOB, DAVE)]
    raised = {"email": f"{CAROL}@example.com", "level": "contribute"}
    saved = world.c.put(f"/api/sharing/artifact/{world.id}", json={"users": [*people, raised]}, headers=world.owner)
    assert saved.status_code == 200, saved.text
    settings = world.c.put(
        f"/api/artifacts/{world.id}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": world.account},
        headers=world.owner,
    )
    assert settings.status_code == 200, settings.text
    assert _refusal(world, _browser(CAROL)) is None
    offer = world.c.post(f"/api/artifacts/{world.id}/ownership-transfer", json={"to_user_id": BOB}, headers=world.owner)
    assert (offer.status_code, offer.json()["detail"]["error"]) == (409, "audience_exceeded")


def test_the_predicate_needs_no_stored_lapse(world, monkeypatch):
    from src.artifacts import data_approvals
    from src.repositories import artifacts_repo, users_repo

    assert _grant(world, ends_at=(datetime.now(UTC) + timedelta(days=1)).isoformat()).status_code == 201
    engine = artifacts_repo().engine
    for table, column, key, value, back in (
        ("artifact_data_approvals", "ends_at", "user_id", "2020-01-01", None),
        ("artifacts", "status", "id", "trashed", "draft"),
        ("users", "active", "id", False, True),
    ):
        target = {"user_id": CAROL, "id": CAROL if table == "users" else world.id}[key]
        statement = sa.text(f"UPDATE {table} SET {column} = :v WHERE {key} = :k")
        with engine.begin() as conn:
            conn.execute(statement, {"v": value, "k": target})
        assert _refusal(world, _browser(CAROL)) == "reader", column
        with engine.begin() as conn:
            conn.execute(statement, {"v": back, "k": target})
        assert _refusal(world, _browser(CAROL)) is None, column
    monkeypatch.setattr(data_approvals, "tables_read", lambda artifact: None)
    assert _refusal(world, _browser(CAROL)) == "reader"
    assert [r["status"] for r in _rows()] == ["approved"]
    assert users_repo().get_by_id(CAROL) is not None


def test_a_version_published_before_the_decision_lands_refuses_it(world, monkeypatch):
    from src.artifacts import data_approvals
    from src.artifacts.errors import ArtifactError

    shown = _outcome(world)["data_tables"]
    assert shown["tables"] == [{"id": "t_sales", "name": "t_sales"}]
    before = _artifact(world)
    found = data_approvals.data_tables(before)
    _publish(world, "SELECT 7 AS n -- t_sales t_payroll")
    late = _grant(world, expected_tables=shown["fingerprint"])
    assert (late.status_code, late.json()["detail"]["error"]) == (409, "data_tables_changed")
    with pytest.raises(ArtifactError) as refused:
        _run(lambda repo, conn: data_approvals.grant_in(conn, before, {CAROL: None}, found, decided_by="admin1"))
    assert refused.value.code == "data_tables_changed"
    assert _rows() == []


def test_the_unresolvable_head_lapses_everything(world, monkeypatch):
    from src.artifacts.live_data import LiveDataService

    assert _grant(world).status_code == 201

    def broken(self, sql):
        raise ValueError("no such table")

    monkeypatch.setattr(LiveDataService, "_query_tables", broken)
    _run(lambda repo, conn: repo.recompute_head(conn, world.id))
    assert [(r["status"], r["lapse_reason"]) for r in _rows()] == [("lapsed", "tables_unknown")]


def test_repeats_expired_rows_and_duplicates(world):
    soon = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    first, again = _grant(world, ends_at=soon).json(), _grant(world, ends_at=soon).json()
    assert [a["created"] for a in (first["approvals"][0], again["approvals"][0])] == [True, False]
    assert first["approvals"][0]["id"] == again["approvals"][0]["id"]
    assert (len(_audit("granted")), len(_audit("repeat"))) == (1, 1)
    _run(lambda repo, conn: conn.execute(sa.text("UPDATE artifact_data_approvals SET ends_at = '2020-01-01'")))
    assert _refusal(world, _browser(CAROL)) == "reader"
    assert _grant(world).json()["approvals"][0]["created"] is True
    assert _refusal(world, _browser(CAROL)) is None
    for response, code in (
        (_grant(world, CAROL, CAROL), "duplicate_person"),
        (_grant(world, "admin1"), "approval_not_needed"),
        (_grant(world, BOB), "approval_not_needed"),
    ):
        assert response.status_code in (409, 422) and response.json()["detail"]["error"] == code
    from src.repositories import users_repo

    users_repo().create(id="erin1", email="erin1@example.com", name="Erin")
    assert _grant(world, "erin1").json()["detail"]["error"] == "approval_without_access"


def _people(*uids: str) -> list[dict]:
    return [{"email": f"{uid}@example.com", "level": "read"} for uid in uids]


def _put(world, headers, **body):
    return world.c.put(f"/api/sharing/artifact/{world.id}", json=body, headers=headers)


def test_an_admin_shares_and_allows_the_data_in_one_save(world):
    from src.repositories import users_repo

    users_repo().create(id="erin1", email="erin1@example.com", name="Erin")
    owner_view = _outcome(world, world.owner)
    assert owner_view["data_tables"] is None
    fingerprint = _outcome(world)["data_tables"]["fingerprint"]
    people = _people(BOB, CAROL, "erin1")
    assert _put(world, world.admin, users=people).status_code == 409
    body = {"users": people, "approve_data": [{"email": "erin1@example.com"}], "expected_tables": fingerprint}
    for headers, status in (
        (world.owner, 403),
        (_pat("admin1"), 403),
        (_chat_bound("admin1"), 403),
        ({**world.admin, "Cookie": "agnes_elevation=paused"}, 403),
    ):
        assert _put(world, headers, **body).status_code == status, headers
    for wrong, code in (
        ({"expected_tables": None}, "expected_tables_required"),
        ({"expected_tables": "other"}, "data_tables_changed"),
        ({"approve_data": [{"email": f"{DAVE}@example.com"}]}, "approval_without_access"),
        ({"approve_data": [{"email": "nobody@example.com"}]}, "approval_without_access"),
        ({"approve_data": [{"user_id": "erin1"}, {"email": "erin1@example.com"}]}, "duplicate_person"),
        ({"approve_data": [{"user_id": BOB}]}, "approval_not_needed"),
        ({"approve_data": [{"user_id": "erin1", "ends_at": "2020-01-01T00:00:00Z"}]}, "access_end_in_past"),
    ):
        refused = _put(world, world.admin, **{**body, **wrong})
        assert refused.json()["detail"]["error"] == code, refused.text
    assert _rows() == [] and "erin1" not in [u["user_id"] for u in _state(world)["users"]]

    saved = _put(world, world.admin, **body, skip_uncovered=True)
    assert saved.status_code == 200, saved.text
    assert saved.json()["approved_data"] == ["erin1"]
    erin = next(p for p in saved.json()["outcomes"] if p["user_id"] == "erin1")
    assert (erin["disposition"], erin["data"]) == ("apply", "will_see_data")
    assert _refusal(world, _browser("erin1")) is None
    shown = {u["user_id"]: u["data_approval"] for u in _state(world)["users"]}
    assert (shown["erin1"]["state"], shown[CAROL]) == ("valid", None) and DAVE not in shown
    notices = _rows("SELECT user_id FROM notifications WHERE kind = 'artifact_data_approval'")
    assert [n["user_id"] for n in notices] == ["erin1"]
    assert _put(world, _pat(OWNER), users=people).status_code == 200
    assert _refusal(world, _browser("erin1")) is None


def _state(world) -> dict:
    return world.c.get(f"/api/sharing/artifact/{world.id}", headers=world.admin).json()


def test_a_stored_result_with_other_tables_stays_closed(world, monkeypatch):
    from src.artifacts.filtered_runs import JOB_KIND, FilteredRuns, filtered_runs
    from src.repositories import jobs_repo

    url = f"/api/artifacts/{world.id}/data/asked/runs"
    started = world.c.post(url, json={"params": {"n": 5}}, headers=_bearer(BOB)).json()
    job = jobs_repo().list_by_idempotency_prefix(f"{JOB_KIND}:")[0]["payload_json"]
    assert filtered_runs().run_job(job) == {"status": "ready"}
    assert _grant(world).status_code == 201
    run = f"{url}/{started['run_key']}"
    assert world.c.get(run, headers=_bearer(CAROL)).json()["rows"] == [[5]]
    load = FilteredRuns._load
    monkeypatch.setattr(
        FilteredRuns, "_load", lambda self, key: {**load(self, key), "tables": ["t_sales", "t_payroll"]}
    )
    monkeypatch.setattr(FilteredRuns, "_serve_denial", lambda self, *a, **k: None)
    refused = world.c.get(run, headers=_bearer(CAROL)).json()
    assert refused["status"] == "failed" and "rows" not in refused
    assert world.c.get(run, headers=_bearer(BOB)).json()["rows"] == [[5]]


def test_the_list_and_revoking(world):
    from src.repositories import users_repo

    users_repo().create(id="erin1", email="erin1@example.com", name="Erin")
    _run(
        lambda repo, conn: repo.replace_user_grants(
            conn, world.id, {uid: "read" for uid in (BOB, CAROL, DAVE, "erin1")}, actor_id=OWNER
        )
    )
    assert _grant(world, CAROL, "erin1").status_code == 201

    def listed(headers=None, **params):
        response = world.c.get(API, params=params, headers=headers or world.admin)
        assert response.status_code == 200, response.text
        return response.json()

    first = listed(limit=1)
    second = listed(limit=1, cursor=first["next_cursor"])
    assert (first["has_more"], second["has_more"]) == (True, False)
    assert {r["person"]["user_id"] for r in (*first["data"], *second["data"])} == {CAROL, "erin1"}
    row = listed(user_id=CAROL, artifact_id=world.id, state="valid")["data"][0]
    assert (row["state"], row["tables"], row["account"]["user_id"]) == (
        "valid",
        [{"id": "t_sales", "name": "t_sales"}],
        world.account,
    )
    assert world.c.get(API, headers=world.owner).status_code == 403
    url = f"{API}/{row['id']}/revoke"
    for headers in (world.owner, _pat("admin1")):
        assert world.c.post(url, json={}, headers=headers).status_code == 403
    assert _data(world, CAROL).status_code == 200
    revoked = [world.c.post(url, json={"reason": "left"}, headers=world.admin).json()["changed"] for _ in range(2)]
    assert revoked == [True, False]
    assert (_data(world, CAROL).status_code, len(_audit("revoked"))) == (409, 1)
    assert world.c.get(f"/api/artifacts/{world.id}", headers=_bearer(CAROL)).status_code == 200
    gone = listed(user_id=CAROL, state="not_valid")["data"][0]
    assert (gone["reason"], gone["can_revoke"], gone["note"]) == ("revoked", False, "left")
    assert listed(user_id=CAROL, state="valid")["data"] == []
    owner_notice = _rows("SELECT user_id FROM notifications WHERE kind = 'artifact_data_approval_revoked'")
    assert [n["user_id"] for n in owner_notice] == [OWNER]


def test_the_recorder_stamps_what_ended(world):
    from app.worker.kinds_artifact_access_ends import run_access_ends

    assert _grant(world).status_code == 201
    _end_share(world)
    assert run_access_ends({})["data_approvals_lapsed"] == 1
    assert [(r["status"], r["lapse_reason"]) for r in _rows()] == [("lapsed", "share_ended")]
    assert run_access_ends({})["data_approvals_lapsed"] == 0


def test_switched_off_nothing_of_it_is_there(world):
    assert _grant(world).status_code == 201
    approval = _rows()[0]["id"]
    fingerprint = _outcome(world)["data_tables"]["fingerprint"]
    _switch(False)
    body = {"artifact_id": world.id, "user_ids": [CAROL], "expected_tables": fingerprint}
    approve = {"users": _people(BOB, CAROL, DAVE), "approve_data": [{"user_id": CAROL}]}
    for response in (
        world.c.get(API, headers=world.admin),
        world.c.post(API, json=body, headers=world.admin),
        world.c.post(f"{API}/{approval}/revoke", json={}, headers=world.admin),
        _put(world, world.admin, **approve, expected_tables=fingerprint),
    ):
        assert (response.status_code, response.json()["detail"]["error"]) == (404, "feature_disabled")
    assert _data(world, CAROL).status_code == 409 and _data(world, BOB).status_code == 409
    assert _outcome(world)["data_tables"] is None
    assert [u["data_approval"] for u in _state(world)["users"]] == [None] * 3
    assert [r["status"] for r in _rows()] == ["approved"]


def test_one_read_asks_for_the_approvals_once(world, monkeypatch):
    from src.repositories.artifact_data_approvals_pg import ArtifactDataApprovalsPgRepository as Repo

    assert _grant(world).status_code == 201
    calls: list[str] = []
    stored = Repo.approved_for

    def counted(self, artifact_id, **kw):
        calls.append(artifact_id)
        return stored(self, artifact_id, **kw)

    monkeypatch.setattr(Repo, "approved_for", counted)
    assert _data(world, CAROL, "data").status_code == 200
    assert calls == [world.id]
    calls.clear()
    assert _data(world, BOB, "data").status_code == 200
    assert calls == []


def test_the_cli_lists_approvals(world, cli_client_both):
    assert _grant(world).status_code == 201
    result = cli_client_both["invoke"](["admin", "artifacts", "data-approvals", "--state", "valid"])
    assert result.exit_code == 0, result.output
    assert f"{CAROL}@example.com" in result.output and "source: server" in result.output


def test_publishing_and_deciding_at_once_neither_deadlock_nor_block(world, monkeypatch):
    import threading

    from app.api import sharing
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    fingerprint = _outcome(world)["data_tables"]["fingerprint"]
    assert _grant(world).status_code == 201
    holding, deciding = threading.Event(), threading.Event()
    grant_in = sharing.grant_in

    def decide(*args, **kwargs):
        deciding.set()
        return grant_in(*args, **kwargs)

    monkeypatch.setattr(sharing, "grant_in", decide)

    def publish() -> None:
        with repo.engine.begin() as conn:
            repo.get_in(conn, world.id, for_update=True)
            holding.set()
            deciding.wait(3)
            repo.recompute_head(conn, world.id)

    publisher = threading.Thread(target=publish)
    publisher.start()
    assert holding.wait(5)
    soon = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    body = {"users": _people(CAROL), "approve_data": [{"user_id": CAROL, "ends_at": soon}]}
    saved = _put(world, world.admin, **body, expected_tables=fingerprint)
    publisher.join(10)
    assert saved.status_code == 200 and not publisher.is_alive(), saved.text
    assert _refusal(world, _browser(CAROL)) is None
