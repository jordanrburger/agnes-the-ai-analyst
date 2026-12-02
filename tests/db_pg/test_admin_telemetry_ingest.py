import re
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.auth.jwt import create_access_token
from src.repositories import client_sessions_repo, users_repo
from src.session_telemetry.ingest import ingest
from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.session_telemetry_fixtures import batches

SERVICE = {"id": "svc1", "email": "svc@test.com", "kind": "service"}
PERSON = {"id": "analyst1", "email": "analyst@test.com", "kind": "human"}


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    return client, admin_token


@pytest.fixture
def admin_client(env):
    client, token = env
    client.headers["Authorization"] = f"Bearer {token}"
    return client


@pytest.fixture
def analyst_client(env):
    client, _ = env
    client.headers["Authorization"] = f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"
    return client


@pytest.fixture
def analyst_user(env):
    return {"id": "analyst1", "email": "analyst@test.com"}


def _ingest_all(name, user):
    for signal, body in batches(name):
        ingest(signal, body, token_user=user, token_id="tok")


@pytest.fixture
def stored_unassigned_session(env):
    _ingest_all("codex_basic", SERVICE)


@pytest.fixture
def stored_person_session_with_identity(env):
    _ingest_all("codex_basic", SERVICE)
    repo = client_sessions_repo()
    with repo.engine.begin() as conn:
        conn.execute(sa.text("update client_sessions set owner_user_id = 'analyst1', owner_source = 'token'"))


def test_fixture_session_is_unassigned_with_identity(stored_unassigned_session):
    with client_sessions_repo().engine.connect() as conn:
        row = conn.execute(sa.text("select owner_user_id, identity_id from client_sessions")).one()
    assert row[0] is None and row[1] is not None


def test_status_lists_counts(admin_client, stored_unassigned_session):
    r = admin_client.get("/api/admin/telemetry/ingest")
    assert r.status_code == 200
    body = r.json()
    assert body["unassigned_sessions"] == 1 and body["identities"]["unassigned"] == 1
    assert body["duplicate_summaries"] == 0 and body["batches_last_24h"] >= 1
    assert body["store_first"] is False
    assert body["inbox"] == {
        "pending_rows": 0,
        "pending_bytes": 0,
        "oldest_pending_at": None,
        "oldest_pending_age_seconds": None,
        "newest_pending_at": None,
        "failed": {},
    }


def test_assigning_an_identity_reowns_its_unassigned_sessions(admin_client, stored_unassigned_session, analyst_user):
    identity = admin_client.get("/api/admin/telemetry/identities", params={"unassigned": True}).json()["identities"][0]
    assert identity["sessions"] == 1 and identity["user_email"] is None
    r = admin_client.put(f"/api/admin/telemetry/identities/{identity['id']}", json={"user": analyst_user["email"]})
    assert r.status_code == 200 and r.json()["reowned_sessions"] == 1
    assert r.json()["user_id"] == analyst_user["id"] and r.json()["id"] == identity["id"]
    assert admin_client.get("/api/admin/telemetry/ingest").json()["unassigned_sessions"] == 0
    listed = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    assert listed["user_email"] == analyst_user["email"] and listed["assigned_by"] == "admin1"
    assert admin_client.get("/api/admin/telemetry/identities", params={"unassigned": True}).json()["identities"] == []


def test_unassigning_resets_admin_owned_sessions(admin_client, stored_unassigned_session, analyst_user):
    identity = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    admin_client.put(f"/api/admin/telemetry/identities/{identity['id']}", json={"user": analyst_user["id"]})
    assert admin_client.delete(f"/api/admin/telemetry/identities/{identity['id']}").status_code == 204
    assert admin_client.get("/api/admin/telemetry/ingest").json()["unassigned_sessions"] == 1
    again = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    assert again["user_id"] is None and again["assigned_at"] is None


def test_a_verified_session_is_never_reowned(admin_client, stored_person_session_with_identity, analyst_user):
    identity = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    r = admin_client.put(f"/api/admin/telemetry/identities/{identity['id']}", json={"user": analyst_user["id"]})
    assert r.json()["reowned_sessions"] == 0
    with client_sessions_repo().engine.connect() as conn:
        assert conn.execute(sa.text("select owner_source from client_sessions")).scalar() == "token"
    admin_client.delete(f"/api/admin/telemetry/identities/{identity['id']}")
    with client_sessions_repo().engine.connect() as conn:
        assert conn.execute(sa.text("select owner_source from client_sessions")).scalar() == "token"


@pytest.mark.parametrize(
    "method,path", [("get", "/api/admin/telemetry/ingest"), ("get", "/api/admin/telemetry/identities")]
)
def test_non_admins_get_403(analyst_client, method, path):
    assert getattr(analyst_client, method)(path).status_code == 403


def test_unknown_identity_and_unknown_user_are_404(admin_client, stored_unassigned_session):
    assert (
        admin_client.put("/api/admin/telemetry/identities/nope", json={"user": "analyst@test.com"}).status_code == 404
    )
    assert admin_client.delete("/api/admin/telemetry/identities/nope").status_code == 404
    identity = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    assert (
        admin_client.put(
            f"/api/admin/telemetry/identities/{identity['id']}", json={"user": "nobody@example.com"}
        ).status_code
        == 404
    )


def test_limit_is_bounded(admin_client):
    assert admin_client.get("/api/admin/telemetry/identities", params={"limit": 501}).status_code == 422


def test_a_service_account_or_inactive_user_is_not_assignable(admin_client, stored_unassigned_session):
    identity = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    url = f"/api/admin/telemetry/identities/{identity['id']}"
    r = admin_client.put(url, json={"user": "svc@test.com"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "user_not_assignable"
    users_repo().update("analyst1", active=False)
    r = admin_client.put(url, json={"user": "analyst@test.com"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "user_not_assignable"
    assert admin_client.get("/api/admin/telemetry/ingest").json()["unassigned_sessions"] == 1


def test_a_later_session_of_an_assigned_identity_is_owned_by_the_assignee(admin_client, stored_unassigned_session):
    identity = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    admin_client.put(f"/api/admin/telemetry/identities/{identity['id']}", json={"user": "analyst@test.com"})
    _ingest_all("codex_multi", SERVICE)
    with client_sessions_repo().engine.connect() as conn:
        rows = conn.execute(
            sa.text("select owner_user_id, owner_source from client_sessions where identity_id = :i"),
            {"i": identity["id"]},
        ).all()
    assert len(rows) >= 2
    assert all(tuple(r) == ("analyst1", "admin") for r in rows)


def _projection_jobs():
    with client_sessions_repo().engine.connect() as conn:
        return conn.execute(sa.text("select count(*) from jobs where kind = 'client-session-projection'")).scalar()


def test_assigning_and_unassigning_queue_a_projection(admin_client, stored_unassigned_session, analyst_user):
    identity = admin_client.get("/api/admin/telemetry/identities").json()["identities"][0]
    admin_client.put(f"/api/admin/telemetry/identities/{identity['id']}", json={"user": analyst_user["id"]})
    assert _projection_jobs() == 1
    with client_sessions_repo().engine.begin() as conn:
        conn.execute(sa.text("update jobs set status = 'done' where kind = 'client-session-projection'"))
    assert admin_client.delete(f"/api/admin/telemetry/identities/{identity['id']}").status_code == 204
    assert _projection_jobs() == 2


def test_required_overview_marks_members_without_sessions_stale(admin_client, stored_person_session_with_identity):
    r = admin_client.post("/api/admin/groups", json={"name": "Contractors"})
    assert r.status_code == 201, r.text
    group_id = r.json()["id"]
    users_repo().create(id="late1", email="late@test.com", name="Late")
    for email in ("analyst@test.com", "late@test.com"):
        assert admin_client.post(f"/api/admin/groups/{group_id}/members", json={"email": email}).status_code == 201
    from app.api.tokens import CreateTokenRequest, mint_pat
    from app.auth.pat_resolver import TELEMETRY_SCOPE

    mint_pat(
        "analyst1",
        "analyst@test.com",
        CreateTokenRequest(name="otel", scope=TELEMETRY_SCOPE, expires_in_days=None),
        allowed_scopes={TELEMETRY_SCOPE},
    )
    policy = {"sections": {"session_telemetry": {"required_for_groups": ["contractors", "Nobody"]}}}
    assert admin_client.post("/api/admin/server-config", json=policy).status_code == 200
    r = admin_client.get("/api/admin/telemetry/required", params={"stale_after_days": 30})
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(g["name"], g["found"], g["members"]) for g in body["groups"]] == [
        ("Contractors", True, 2),
        ("Nobody", False, 0),
    ]
    by_email = {m["email"]: m for m in body["members"]}
    assert by_email["analyst@test.com"]["stale"] is False and by_email["analyst@test.com"]["last_telemetry_at"]
    assert by_email["analyst@test.com"]["telemetry_token"] is True
    assert by_email["late@test.com"]["stale"] is True and by_email["late@test.com"]["last_telemetry_at"] is None
    assert by_email["late@test.com"]["telemetry_token"] is False
    assert body["stale_members"] == 1 and body["members"][0]["email"] == "late@test.com"


def _telemetry_token_minted_days_ago(days):
    from src.repositories import access_token_repo

    access_token_repo().create(
        id="tel1", user_id="analyst1", name="telemetry laptop", token_hash="h1", prefix="p1", scopes="telemetry"
    )
    with client_sessions_repo().engine.begin() as conn:
        conn.execute(
            sa.text("update personal_access_tokens set created_at = :at where id = 'tel1'"),
            {"at": datetime.now(UTC) - timedelta(days=days)},
        )


def _uploaded(filename, *, ran_hours_ago, uploaded_hours_ago, summary=True):
    from src.repositories import audit_repo, usage_repo

    now = datetime.now(UTC)
    if summary:
        ended = now - timedelta(hours=ran_hours_ago)
        usage_repo().upsert_summary(
            {
                "session_file": f"analyst1/{filename}",
                "session_id": filename,
                "user_id": "analyst1",
                "started_at": ended - timedelta(hours=1),
                "ended_at": ended,
            },
            processor_version=1,
        )
    audit_repo().log(user_id="analyst1", action="session.upload", params={"filename": filename})
    with client_sessions_repo().engine.begin() as conn:
        conn.execute(
            sa.text("update audit_log set timestamp = :at where params ->> 'filename' = :f"),
            {"at": now - timedelta(hours=uploaded_hours_ago), "f": filename},
        )


def _quiet():
    from src.session_telemetry.quiet import reception

    return reception(["analyst1"]).rows[0]["quiet"]


def test_quiet_lists_an_active_person_whose_telemetry_stopped_until_it_arrives(env, monkeypatch):

    from src.repositories import access_token_repo

    client, admin_token = env
    admin = {"Authorization": f"Bearer {admin_token}"}
    person = {"Authorization": f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"}
    _telemetry_token_minted_days_ago(2)
    tokens = access_token_repo()
    tokens.create(id="cli1", user_id="analyst1", name="Agnes CLI", token_hash="h2", prefix="p2")
    tokens.mark_used("cli1")
    assert client.get("/api/me/telemetry", headers=person).json()["quiet"] is False
    body = client.get("/api/admin/telemetry/quiet", headers=admin).json()
    assert body["quiet_after_hours"] == 24 and body["token_holders"] == 1 and body["members"] == []
    _uploaded("s1.jsonl", ran_hours_ago=1, uploaded_hours_ago=0)
    body = client.get("/api/admin/telemetry/quiet", headers=admin).json()
    assert [(m["email"], m["last_received_at"]) for m in body["members"]] == [("analyst@test.com", None)]
    mine = client.get("/api/me/telemetry", headers=person).json()
    assert mine["telemetry_token"] is True and mine["quiet"] is True and mine["last_received_at"] is None
    _ingest_all("codex_basic", PERSON)
    assert client.get("/api/admin/telemetry/quiet", headers=admin).json()["members"] == []
    mine = client.get("/api/me/telemetry", headers=person).json()
    assert mine["quiet"] is False and mine["last_received_at"] is not None


def test_quiet_judges_an_uploaded_session_by_when_it_ran(env):
    _telemetry_token_minted_days_ago(3)
    _uploaded("finished.jsonl", ran_hours_ago=30, uploaded_hours_ago=1)
    _uploaded("unprocessed.jsonl", ran_hours_ago=1, uploaded_hours_ago=1, summary=False)
    assert _quiet() is False
    _uploaded("late.jsonl", ran_hours_ago=20, uploaded_hours_ago=2)
    assert _quiet() is True


def test_quiet_judges_an_uploaded_telemetry_session_by_its_last_event(env):
    _telemetry_token_minted_days_ago(3)
    _ingest_all("codex_basic", PERSON)
    stored = client_sessions_repo()
    with stored.engine.begin() as conn:
        conn.execute(
            sa.text(
                "update client_sessions set legacy_key = 'analyst1/both.jsonl', has_file = true, "
                "last_telemetry_at = now() - interval '30 hours', last_event_at = now() - interval '30 hours'"
            )
        )
    _uploaded("both.jsonl", ran_hours_ago=0, uploaded_hours_ago=1, summary=False)
    assert _quiet() is False
    with stored.engine.begin() as conn:
        conn.execute(sa.text("update client_sessions set last_event_at = now() - interval '2 hours'"))
    assert _quiet() is True


def test_sessions_assigned_from_a_shared_token_are_not_uploads_only(env, monkeypatch, stored_unassigned_session):
    from app import switches
    from src.session_telemetry.upload_only import upload_only

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "telemetry_off_notice" or real(name))
    week = datetime.now(UTC) - timedelta(days=7)
    assert upload_only(["analyst1"], week) == {"analyst1": True}
    with client_sessions_repo().engine.begin() as conn:
        conn.execute(sa.text("update client_sessions set owner_user_id = 'analyst1', owner_source = 'management'"))
    assert upload_only(["analyst1"], week) == {"analyst1": False}
    with client_sessions_repo().engine.begin() as conn:
        conn.execute(sa.text("update client_sessions set last_telemetry_at = now() - interval '10 days'"))
    assert upload_only(["analyst1"], week) == {"analyst1": True}
    assert upload_only(["analyst1"], datetime.now(UTC) - timedelta(days=30)) == {"analyst1": False}


@pytest.fixture
def hints_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "telemetry_identity_hints" or real(name))


def _shared_prompt(session_id, *, account, email=None, agnes_user=None, grouped=False, received_at=None):
    from src.session_telemetry.ingest import ingest_group, prepare_batch
    from tests.session_telemetry_fixtures import claude_prompt_batch

    attrs = {"user.account_uuid": account, **({"user.email": email} if email else {})}
    resource = {"os.type": "darwin", **({"agnes.user": agnes_user} if agnes_user else {})}
    body = claude_prompt_batch(session_id, "hi", attrs=attrs, resource=resource)
    if grouped:
        ingest_group([prepare_batch("logs", body, token_user=SERVICE, token_id="tok")], lambda conn: None)
    else:
        ingest("logs", body, token_user=SERVICE, token_id="tok", received_at=received_at)


def _identities(client):
    return {r["value"]: r for r in client.get("/api/admin/telemetry/identities").json()["identities"]}


def test_an_identity_keeps_the_emails_that_matched_no_account_as_a_hint(admin_client, hints_on):
    _shared_prompt("s1", account="acct-1", email="Someone@Personal.example", agnes_user="ghost@test.com")
    _shared_prompt("s2", account="acct-2", email="analyst@test.com")
    _shared_prompt("s3", account="acct-3", email="other@personal.example", grouped=True)
    rows = _identities(admin_client)
    assert (rows["acct-1"]["hint_user_email"], rows["acct-1"]["hint_agnes_user"]) == (
        "someone@personal.example",
        "ghost@test.com",
    )
    assert rows["acct-1"]["hint_seen_at"] is not None
    assert (rows["acct-2"]["hint_user_email"], rows["acct-2"]["hint_agnes_user"]) == (None, None)
    assert rows["acct-3"]["hint_user_email"] == "other@personal.example"
    with client_sessions_repo().engine.connect() as conn:
        owners = dict(conn.execute(sa.text("select client_session_id, owner_user_id from client_sessions")).all())
    assert owners == {"s1": None, "s2": "analyst1", "s3": None}
    _shared_prompt("s4", account="acct-1", email="newer@personal.example")
    hinted = _identities(admin_client)["acct-1"]
    assert (hinted["hint_user_email"], hinted["hint_agnes_user"]) == ("newer@personal.example", None)
    _shared_prompt("s5", account="acct-1", agnes_user="analyst@test.com", grouped=True)
    cleared = _identities(admin_client)["acct-1"]
    assert (cleared["hint_user_email"], cleared["hint_agnes_user"], cleared["hint_seen_at"]) == (None, None, None)
    _shared_prompt(
        "s6", account="acct-1", email="late@personal.example", received_at=datetime.now(UTC) - timedelta(hours=1)
    )
    assert _identities(admin_client)["acct-1"]["hint_user_email"] is None


def test_no_hint_is_kept_or_shown_while_the_switch_is_off(admin_client, monkeypatch):
    _shared_prompt("s1", account="acct-1", email="someone@personal.example")
    assert _identities(admin_client)["acct-1"]["hint_user_email"] is None
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "telemetry_identity_hints" or real(name))
    _shared_prompt("s2", account="acct-1", email="someone@personal.example")
    identity = _identities(admin_client)["acct-1"]
    assert identity["hint_user_email"] == "someone@personal.example"
    monkeypatch.setattr(switches, "switch_value", real)
    assert _identities(admin_client)["acct-1"]["hint_user_email"] is None
    assert admin_client.get(f"/api/admin/telemetry/identities/{identity['id']}/claims").status_code == 404


def test_claims_decode_the_identitys_latest_stored_batches(admin_client, hints_on):
    _shared_prompt("s1", account="acct-1", email="someone@personal.example", agnes_user="ghost@test.com")
    _shared_prompt("s2", account="acct-1")
    _shared_prompt("s3", account="acct-9", email="elsewhere@personal.example")
    identity = _identities(admin_client)["acct-1"]
    url = f"/api/admin/telemetry/identities/{identity['id']}/claims"
    r = admin_client.get(url)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["id"], body["past_retention"], body["retention_days"]) == (identity["id"], False, 7)
    assert [(b["user_emails"], b["agnes_users"], b["no_email"]) for b in body["batches"]] == [
        ([], [], True),
        (["someone@personal.example"], ["ghost@test.com"], False),
    ]
    assert all(b["service_names"] == ["claude-code"] and b["os_types"] == ["darwin"] for b in body["batches"])
    analyst = {"Authorization": f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"}
    assert admin_client.get(url, headers=analyst).status_code == 403
    assert admin_client.get("/api/admin/telemetry/identities/nope/claims").status_code == 404
    with client_sessions_repo().engine.begin() as conn:
        conn.execute(sa.text("delete from telemetry_batches"))
        conn.execute(sa.text("update client_identities set last_seen_at = now() - interval '10 days'"))
    body = admin_client.get(url).json()
    assert (body["batches"], body["past_retention"]) == ([], True)
    with client_sessions_repo().engine.connect() as conn:
        audited = conn.execute(
            sa.text("select resource from audit_log where action = 'telemetry.identity.claims_read'")
        ).scalars()
        assert set(audited) == {f"telemetry_identity:{identity['id']}"}


_READS_BATCHES = re.compile(r"\bfrom\s+telemetry_batches\b", re.IGNORECASE)
_BY_RECEIVED_ON = re.compile(r"\breceived_on\s*(>?=)\s*%\(day\)s", re.IGNORECASE)


def test_claims_read_day_partitions_newest_first_and_stop_at_the_limit(admin_client, hints_on):
    now = datetime.now(UTC)
    _shared_prompt("s1", account="acct-1", email="oldest@personal.example", received_at=now - timedelta(days=5))
    _shared_prompt("s2", account="acct-1", email="older@personal.example", received_at=now - timedelta(days=2))
    _shared_prompt("s3", account="acct-1", email="newest@personal.example", received_at=now)
    url = f"/api/admin/telemetry/identities/{_identities(admin_client)['acct-1']['id']}/claims"
    emails = [b["user_emails"] for b in admin_client.get(url).json()["batches"]]
    assert emails == [["newest@personal.example"], ["older@personal.example"], ["oldest@personal.example"]]
    days_read: list = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if _READS_BATCHES.search(statement):
            pruned = _BY_RECEIVED_ON.search(statement)
            days_read.append(
                (pruned.group(1), parameters.get("day")) if pruned and isinstance(parameters, dict) else None
            )

    engine = client_sessions_repo().engine
    sa.event.listen(engine, "before_cursor_execute", record)
    try:
        before = datetime.now(UTC).date()
        two = admin_client.get(url, params={"limit": 2}).json()["batches"]
        after = datetime.now(UTC).date()
    finally:
        sa.event.remove(engine, "before_cursor_execute", record)
    assert [b["user_emails"] for b in two] == [["newest@personal.example"], ["older@personal.example"]]
    assert None not in days_read
    operators, days = [op for op, _ in days_read], [day for _, day in days_read]
    assert operators == [">="] + ["="] * (len(days) - 1)
    assert before <= days[0] <= after
    assert days == [days[0] - timedelta(days=back) for back in range(len(days))]
    assert days[-1] == (now - timedelta(days=2)).date()


def test_a_claims_read_past_its_statement_limit_answers_503(admin_client, hints_on):
    _shared_prompt("s1", account="acct-1", email="someone@personal.example")
    url = f"/api/admin/telemetry/identities/{_identities(admin_client)['acct-1']['id']}/claims"
    limits = {"claims_statement_timeout_s": 1, "claims_read_timeout_s": 25}
    saved = admin_client.post("/api/admin/server-config", json={"sections": {"session_telemetry": limits}})
    assert saved.status_code == 200, saved.text
    budgets: list = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if _READS_BATCHES.search(statement):
            with cursor.connection.cursor() as probe:
                probe.execute("select current_setting('statement_timeout'), current_setting('lock_timeout')")
                timeouts = probe.fetchone()
            budgets.append(timeouts)
            assert timeouts == ("1s", "1s"), timeouts

    engine = client_sessions_repo().engine
    sa.event.listen(engine, "before_cursor_execute", record)
    try:
        with engine.connect() as holder:
            holder.execute(sa.text("lock table telemetry_batches in access exclusive mode"))
            r = admin_client.get(url)
            holder.rollback()
    finally:
        sa.event.remove(engine, "before_cursor_execute", record)
    assert r.status_code == 503, r.text
    assert r.json()["detail"]["code"] == "identity_claims_timeout"
    assert budgets and all(timeouts == ("1s", "1s") for timeouts in budgets)


@pytest.fixture
def paging_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "telemetry_identity_paging" or real(name))


def _seed_identities(seen: dict[str, datetime], sessions: dict[str, list[str | None]]) -> None:
    with client_sessions_repo().engine.begin() as conn:
        for identity_id, at in seen.items():
            conn.execute(
                sa.text(
                    "insert into client_identities (id, kind, value, first_seen_at, last_seen_at) "
                    "values (:id, 'install', :id, :at, :at)"
                ),
                {"id": identity_id, "at": at},
            )
        for identity_id, owners in sessions.items():
            for n, owner in enumerate(owners):
                conn.execute(
                    sa.text(
                        "insert into client_sessions (id, client, client_session_id, part, owner_user_id, "
                        "identity_id, first_received_at, last_received_at) "
                        "values (:id, 'codex', :id, current_date, :owner, :identity, now(), now())"
                    ),
                    {"id": f"{identity_id}-{n}", "owner": owner, "identity": identity_id},
                )


def _walk(client, **params):
    pages, cursor = [], None
    while True:
        body = client.get("/api/admin/telemetry/identities", params={**params, "cursor": cursor} if cursor else params)
        assert body.status_code == 200, body.text
        pages.append(body.json())
        cursor = pages[-1]["next_cursor"]
        if not cursor:
            return pages


def test_identities_page_with_a_cursor_that_holds_on_equal_last_seen(admin_client, paging_on):
    tie = datetime(2026, 11, 1, tzinfo=UTC)
    _seed_identities(
        {"e": tie - timedelta(days=1), "a": tie, "c": tie, "b": tie, "d": tie + timedelta(days=1)},
        {"a": ["analyst1"]},
    )
    first = admin_client.get("/api/admin/telemetry/identities", params={"limit": 500}).json()
    assert [r["id"] for r in first["identities"]] == ["d", "a", "b", "c", "e"] and first["next_cursor"] is None
    pages = _walk(admin_client, limit=2)
    assert [[r["id"] for r in p["identities"]] for p in pages] == [["d", "a"], ["b", "c"], ["e"]]
    assert {p["total"] for p in pages} == {5}
    admin_client.put("/api/admin/telemetry/identities/c", json={"user": "analyst1"})
    unassigned = _walk(admin_client, limit=2, unassigned=True)
    assert [r["id"] for p in unassigned for r in p["identities"]] == ["d", "a", "b", "e"]
    assert {p["total"] for p in unassigned} == {4}


def test_identities_count_unassigned_sessions_and_list_the_busiest(admin_client, paging_on):
    at = datetime(2026, 11, 1, tzinfo=UTC)
    _seed_identities(
        {"few": at + timedelta(days=2), "many": at, "none": at + timedelta(days=3), "tied": at + timedelta(days=1)},
        {"few": [None, "analyst1"], "many": [None, None, None, "analyst1"], "none": ["analyst1"], "tied": [None]},
    )
    rows = _identities(admin_client)
    assert {i: (r["sessions"], r["unassigned_sessions"]) for i, r in rows.items()} == {
        "few": (2, 1),
        "many": (4, 3),
        "none": (1, 0),
        "tied": (1, 1),
    }
    pages = _walk(admin_client, with_unassigned_sessions=True, limit=1)
    assert [(r["id"], r["unassigned_sessions"]) for p in pages for r in p["identities"]] == [
        ("many", 3),
        ("few", 1),
        ("tied", 1),
    ]
    assert {p["total"] for p in pages} == {3}


def test_a_cursor_from_another_listing_or_junk_is_refused(admin_client, paging_on):
    at = datetime(2026, 11, 1, tzinfo=UTC)
    _seed_identities({"a": at, "b": at}, {"a": [None], "b": [None]})
    cursor = admin_client.get("/api/admin/telemetry/identities", params={"limit": 1}).json()["next_cursor"]
    url = "/api/admin/telemetry/identities"
    for params in (
        {"cursor": cursor, "with_unassigned_sessions": True},
        {"cursor": cursor, "unassigned": True},
        {"cursor": "junk"},
    ):
        r = admin_client.get(url, params=params)
        assert r.status_code == 400 and r.json()["detail"]["error"] == "invalid_cursor"


def test_identities_page_as_before_while_paging_is_off(admin_client):
    at = datetime(2026, 11, 1, tzinfo=UTC)
    _seed_identities({"a": at, "b": at}, {"a": [None]})
    body = admin_client.get("/api/admin/telemetry/identities", params={"limit": 1}).json()
    assert [r["id"] for r in body["identities"]] == ["a"]
    assert (body["total"], body["next_cursor"], body["identities"][0]["unassigned_sessions"]) == (None, None, None)
    for params in ({"cursor": "junk"}, {"with_unassigned_sessions": True}):
        r = admin_client.get("/api/admin/telemetry/identities", params=params)
        assert r.status_code == 404 and r.json()["detail"]["code"] == "identity_paging_disabled"


@pytest.fixture
def assign_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    on = {"telemetry_identity_hints", "telemetry_identity_assign", "telemetry_health"}
    monkeypatch.setattr(switches, "switch_value", lambda name: name in on or real(name))
    return on


def _without_account(client):
    body = client.get("/api/admin/telemetry/health").json()["coverage"]["sessions_without_account"]
    return body["assign"], {row["value"]: row["suggestion"] for row in body["identities"]}


def test_health_suggests_one_account_per_identity_from_its_hint(admin_client, assign_on):
    hints = {
        "exact": "late@test.com",
        "contractor": "c_jdoe@test.com",
        "name": "jane.roe77@personal.example",
        "two-names": "sam.lee@personal.example",
        "folded-twins": "mai.tran@personal.example",
        "inactive": "gone@test.com",
        "nobody": "nobody@personal.example",
    }
    for account, email in hints.items():
        _shared_prompt(f"s-{account}", account=account, email=email)
    users = users_repo()
    for user_id, email, name in (
        ("u-late", "late@test.com", "Late Comer"),
        ("u-jdoe", "jdoe@test.com", "John Doe"),
        ("u-jane", "jr@test.com", "Jane Roé"),
        ("u-sam1", "sam1@test.com", "Sam Lee"),
        ("u-sam2", "sam2@test.com", "Lee Sam"),
        ("u-mai1", "mai1@test.com", "Mai Tran"),
        ("u-mai2", "mai2@test.com", "Mai Trần"),
        ("u-gone", "gone@test.com", "Gone Person"),
    ):
        users.create(id=user_id, email=email, name=name)
    users.update("u-gone", active=False)
    assign, suggestions = _without_account(admin_client)
    assert assign == "allowed"
    picked = {k: (v["user_id"], v["reason"], v["confidence"]) if v else None for k, v in suggestions.items()}
    assert picked == {
        "exact": ("u-late", "email", "high"),
        "contractor": ("u-jdoe", "contractor", "high"),
        "name": ("u-jane", "name", "low"),
        "two-names": None,
        "folded-twins": None,
        "inactive": None,
        "nobody": None,
    }
    assign_on.discard("telemetry_identity_hints")
    assert set(_without_account(admin_client)[1].values()) == {None}
    assign_on.add("telemetry_identity_hints")
    assign_on.discard("telemetry_identity_assign")
    assert _without_account(admin_client) == (None, dict.fromkeys(hints))


def test_admins_hear_once_about_identities_that_need_an_account(admin_client, assign_on):
    from app.services.telemetry_identity_watch import OWNERLESS_SESSIONS, run_telemetry_identity_watch

    _shared_prompt("s-hint", account="acct-hint", email="someone@personal.example")
    for n in range(OWNERLESS_SESSIONS - 1):
        _shared_prompt(f"s-busy-{n}", account="acct-busy")
    assert run_telemetry_identity_watch() == {"status": "ok", "announced": 1}
    assert run_telemetry_identity_watch() == {"status": "ok", "announced": 0}
    _shared_prompt("s-busy-last", account="acct-busy")
    assert run_telemetry_identity_watch() == {"status": "ok", "announced": 1}
    assert run_telemetry_identity_watch() == {"status": "ok", "announced": 0}

    def inbox():
        with client_sessions_repo().engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "select url, resolved_at is not null from notifications where kind = 'telemetry_identities_unowned'"
                )
            ).all()

    assert inbox() == [("/admin/telemetry/health", False)]
    assign_on.discard("telemetry_identity_assign")
    _shared_prompt("s-new", account="acct-new", email="new@personal.example")
    assert run_telemetry_identity_watch() == {"status": "skipped", "reason": "switch_off"}
    assert [resolved for _, resolved in inbox()] == [True]
