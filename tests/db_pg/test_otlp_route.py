import asyncio
import contextlib
import gzip
import threading
import time

import pytest
import sqlalchemy as sa

from app.api.tokens import CreateTokenRequest, mint_pat
from app.auth.pat_resolver import TELEMETRY_SCOPE
from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.session_telemetry_fixtures import batches, claude_prompt_batch


@pytest.fixture
def otlp_client(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, _admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    return client


@pytest.fixture
def telemetry_token(otlp_client):
    return mint_pat(
        "analyst1",
        "analyst@test.com",
        CreateTokenRequest(name="otel", scope=TELEMETRY_SCOPE, expires_in_days=None),
        allowed_scopes={TELEMETRY_SCOPE},
    ).token


@pytest.fixture
def general_token(otlp_client):
    return mint_pat("analyst1", "analyst@test.com", CreateTokenRequest(name="gen", expires_in_days=30)).token


@pytest.fixture(autouse=True)
def _reset_slots():
    from app.api import otlp

    yield
    otlp._slots = asyncio.Semaphore(otlp._MAX_CONCURRENT)


def _post(client, signal, body, token, **headers):
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/x-protobuf", **headers}
    return client.post(f"/api/otlp/v1/{signal}", content=body, headers=h)


def _logs_body():
    return next(b for b in batches("codex_basic") if b[0] == "logs")


def test_a_logs_batch_is_accepted(otlp_client, telemetry_token):
    signal, body = _logs_body()
    r = _post(otlp_client, signal, body, telemetry_token)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-protobuf")


def test_content_type_match_ignores_case_and_parameters(otlp_client, telemetry_token):
    signal, body = _logs_body()
    r = _post(otlp_client, signal, body, telemetry_token, **{"Content-Type": "Application/X-Protobuf; charset=utf-8"})
    assert r.status_code == 200


def test_pool_exhaustion_gets_503(monkeypatch, otlp_client, telemetry_token):
    from sqlalchemy.exc import TimeoutError as PoolTimeoutError

    from app.api import otlp

    def boom(*args, **kwargs):
        raise PoolTimeoutError("pool exhausted")

    monkeypatch.setattr(otlp, "ingest", boom)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "1"


def test_gzip_is_accepted(otlp_client, telemetry_token):
    signal, body = _logs_body()
    r = _post(otlp_client, signal, gzip.compress(body), telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 200


def test_status_codes(otlp_client, telemetry_token):
    assert (
        otlp_client.post(
            "/api/otlp/v1/logs", content=b"", headers={"Content-Type": "application/x-protobuf"}
        ).status_code
        == 401
    )
    assert _post(otlp_client, "logs", b"\xff\x00junk", telemetry_token).status_code == 400
    assert _post(otlp_client, "logs", b"x", telemetry_token, **{"Content-Type": "application/json"}).status_code == 415
    assert _post(otlp_client, "logs", b"\x00" * (8 * 1024 * 1024 + 1), telemetry_token).status_code == 413
    bomb = gzip.compress(b"\x00" * (9 * 1024 * 1024))
    assert _post(otlp_client, "logs", bomb, telemetry_token, **{"Content-Encoding": "gzip"}).status_code == 413
    assert _post(otlp_client, "nope", b"", telemetry_token).status_code == 404
    assert _post(otlp_client, "metrics", b"\x0a\x00", telemetry_token).status_code == 200


def test_a_general_token_is_also_accepted(otlp_client, general_token):
    signal, body = _logs_body()
    assert _post(otlp_client, signal, body, general_token).status_code == 200


def test_requests_beyond_the_slots_get_503(monkeypatch, otlp_client, telemetry_token):
    from app.api import otlp

    monkeypatch.setattr(otlp, "_SLOT_WAIT_SECONDS", 0.05)
    otlp._slots = asyncio.Semaphore(0)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "1"


def test_a_nul_character_in_event_text_is_dropped_not_fatal(otlp_client, telemetry_token):
    from src.repositories import client_sessions_repo
    from tests.session_telemetry_fixtures import claude_prompt_batch

    body = claude_prompt_batch("nul-1", "before\x00after", attrs={"user.id": "inst\x00all"})
    assert _post(otlp_client, "logs", body, telemetry_token).status_code == 200
    repo = client_sessions_repo()
    [event] = repo.events(repo.find("claude_code", "nul-1")["id"])
    assert event["content"] == "beforeafter"


def test_a_database_outage_during_authentication_gets_503(monkeypatch, otlp_client, telemetry_token):
    from sqlalchemy.exc import OperationalError

    from app.api import otlp

    def down(*args, **kwargs):
        raise OperationalError("select", {}, Exception("connection refused"))

    monkeypatch.setattr(otlp, "resolve_token_to_user", down)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "1"


def test_a_session_removed_mid_ingest_gets_503(monkeypatch, otlp_client, telemetry_token):
    from sqlalchemy.exc import NoResultFound

    from app.api import otlp

    def vanished(*args, **kwargs):
        raise NoResultFound("No row was found when one was required")

    monkeypatch.setattr(otlp, "ingest", vanished)
    r = _post(otlp_client, "logs", b"\x0a\x00", telemetry_token)
    assert r.status_code == 503 and r.headers["retry-after"] == "1"


def test_skipped_sessions_are_logged_with_the_token_id(monkeypatch, caplog, otlp_client, telemetry_token):
    import logging

    from app.api import otlp
    from src.session_telemetry.ingest import IngestResult

    monkeypatch.setattr(otlp, "ingest", lambda *a, **k: IngestResult(0, 3, (), 2))
    with caplog.at_level(logging.WARNING, logger="app.api.otlp"):
        assert _post(otlp_client, "logs", b"\x0a\x00", telemetry_token).status_code == 200
    [record] = [r for r in caplog.records if r.name == "app.api.otlp"]
    assert record.args[1] == 2 and record.args[0] and telemetry_token not in record.getMessage()


def _jwt(user_id, email, typ, **claims):
    import uuid

    from app.auth.jwt import create_access_token

    return create_access_token(
        user_id=user_id, email=email, token_id=str(uuid.uuid4()), typ=typ, extra_claims=claims or None
    )


def test_an_interactive_session_token_is_accepted(otlp_client):
    signal, body = _logs_body()
    assert _post(otlp_client, signal, body, _jwt("analyst1", "analyst@test.com", "session")).status_code == 200


def test_a_service_account_pat_is_accepted(otlp_client):
    from src.repositories import users_repo

    users_repo().create_service_account(id="svc-fleet", email="fleet@service.local", name="Fleet")
    token = mint_pat("svc-fleet", "fleet@service.local", CreateTokenRequest(name="fleet", expires_in_days=30)).token
    signal, body = _logs_body()
    assert _post(otlp_client, signal, body, token).status_code == 200


@pytest.mark.parametrize(
    ("typ", "claims"),
    [
        ("session", {"scope": "chat"}),
        ("session", {"scope": "mcp-oauth"}),
        ("session", {"chat_session_id": "s-1"}),
        ("agent_session", {"chat_session_id": "s-1"}),
        ("agent_pat", {"agent_id": "a-1"}),
    ],
)
def test_a_restricted_session_credential_is_refused(otlp_client, typ, claims):
    from tests.helpers.auth import mint_mcp_oauth_token

    if claims.get("scope") == "mcp-oauth":
        token = mint_mcp_oauth_token("analyst1", "analyst@test.com")
    else:
        token = _jwt("analyst1", "analyst@test.com", typ, **claims)
    assert _post(otlp_client, "logs", b"\x0a\x00", token).status_code == 401


@pytest.mark.parametrize("scope", ["chat", "data-app:x", "data-app-git:x", "data-app-preview:x", "data-app-viewer:x"])
def test_a_restricted_pat_is_refused(otlp_client, scope):
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    tid = str(uuid.uuid4())
    token = create_access_token(
        user_id="analyst1", email="analyst@test.com", token_id=tid, typ="pat", extra_claims={"scope": scope}
    )
    access_token_repo().create(
        id=tid, user_id="analyst1", name="r", token_hash=hashlib.sha256(token.encode()).hexdigest(), prefix=tid[:8]
    )
    assert _post(otlp_client, "logs", b"\x0a\x00", token).status_code == 401


def test_a_truncated_gzip_body_is_undecodable(otlp_client, telemetry_token):
    signal, body = _logs_body()
    truncated = gzip.compress(body)[:-6]
    r = _post(otlp_client, signal, truncated, telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "otlp_batch_undecodable"


def test_concatenated_gzip_members_are_one_batch(otlp_client, telemetry_token):
    signal, body = _logs_body()
    half = len(body) // 2
    members = gzip.compress(body[:half]) + gzip.compress(body[half:])
    r = _post(otlp_client, signal, members, telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 200


def test_the_size_cap_counts_every_gzip_member(otlp_client, telemetry_token):
    part = gzip.compress(b"\x00" * (5 * 1024 * 1024))
    r = _post(otlp_client, "logs", part + part, telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 413


def test_trailing_data_after_the_gzip_member_is_undecodable(otlp_client, telemetry_token):
    signal, body = _logs_body()
    r = _post(otlp_client, signal, gzip.compress(body) + b"trailing", telemetry_token, **{"Content-Encoding": "gzip"})
    assert r.status_code == 400 and r.json()["detail"]["code"] == "otlp_batch_undecodable"


def _projection_jobs():
    from src.repositories import client_sessions_repo

    with client_sessions_repo().engine.connect() as conn:
        return conn.execute(sa.text("select count(*) from jobs where kind = 'client-session-projection'")).scalar()


def test_a_batch_that_changes_a_session_queues_one_projection(otlp_client, telemetry_token):
    for signal, body in batches("codex_basic"):
        assert _post(otlp_client, signal, body, telemetry_token).status_code == 200
    assert _projection_jobs() == 1


def test_a_failing_queue_never_fails_the_request(monkeypatch, otlp_client, telemetry_token):
    from app.worker import kinds_client_session_projection as projection

    def boom():
        raise RuntimeError("queue down")

    monkeypatch.setattr(projection, "jobs_repo", boom)
    for signal, body in batches("codex_basic"):
        assert _post(otlp_client, signal, body, telemetry_token).status_code == 200
    assert _projection_jobs() == 0


def test_a_client_that_leaves_mid_body_is_a_400_not_a_traceback(monkeypatch, caplog, otlp_client, telemetry_token):
    from starlette.requests import ClientDisconnect, Request

    async def _gone(self):
        raise ClientDisconnect()
        yield b""

    monkeypatch.setattr(Request, "stream", _gone)
    signal, body = _logs_body()
    with caplog.at_level("WARNING"):
        r = _post(otlp_client, signal, body, telemetry_token)
    assert r.status_code == 400 and r.json()["detail"]["code"] == "otlp_client_disconnected"
    assert [rec.levelname for rec in caplog.records if "otlp ingest" in rec.getMessage()] == ["WARNING"]


@pytest.fixture
def store_first(monkeypatch):
    from app import switches
    from src.session_telemetry import inbox

    real = switches.switch_value
    pinned = {"otlp_store_first": True, "otlp_grouped_drain": False}
    monkeypatch.setattr(switches, "switch_value", lambda name: pinned[name] if name in pinned else real(name))
    monkeypatch.setattr(inbox, "_FULL_CHECK_SECONDS", 0)


def _inbox(engine):
    with engine.connect() as conn:
        return conn.execute(sa.text("select * from otlp_inbox order by id")).mappings().all()


def _count(engine, table):
    with engine.connect() as conn:
        return conn.execute(sa.text(f"select count(*) from {table}")).scalar()


def _analyst():
    from src.repositories import users_repo

    return users_repo().get_by_id("analyst1")


def _shape(session_id):
    from src.repositories import client_sessions_repo

    repo = client_sessions_repo()
    session = repo.find("claude_code", session_id)
    return session["owner_user_id"], [
        (e["kind"], e["content"], e["rank"], e["seq"]) for e in repo.events(session["id"])
    ]


def test_store_first_answers_after_one_insert_and_the_drain_stores_what_the_direct_path_stores(
    otlp_client, telemetry_token, store_first, pg_engine
):
    from app.worker import otlp_inbox_drain
    from src.session_telemetry.ingest import ingest

    gzipped = gzip.compress(claude_prompt_batch("s-stored", "hello"))
    assert _post(otlp_client, "logs", gzipped, telemetry_token, **{"Content-Encoding": "gzip"}).status_code == 200
    assert _post(otlp_client, "metrics", b"\x0a\x00", telemetry_token).status_code == 200
    [row] = _inbox(pg_engine)
    assert (row["signal"], row["encoding"], bytes(row["body"]), row["state"]) == ("logs", "gzip", gzipped, "pending")
    assert _count(pg_engine, "client_sessions") == 0 and _count(pg_engine, "telemetry_batches") == 0
    assert _projection_jobs() == 0

    assert otlp_inbox_drain.drain_once() == 1
    assert _inbox(pg_engine) == [] and _projection_jobs() == 1

    ingest("logs", claude_prompt_batch("s-direct", "hello"), token_user=_analyst(), token_id=None)
    stored, direct = _shape("s-stored"), _shape("s-direct")
    assert stored == direct and stored[0] == "analyst1" and stored[1]
    assert _count(pg_engine, "telemetry_batches") == 2


def test_store_first_refuses_a_gzip_batch_over_the_inflated_size_limit(
    otlp_client, telemetry_token, store_first, pg_engine
):
    bomb = gzip.compress(b"\x00" * (9 * 1024 * 1024))
    response = _post(otlp_client, "logs", bomb, telemetry_token, **{"Content-Encoding": "gzip"})

    assert response.status_code == 413
    assert _inbox(pg_engine) == []


def test_store_first_refuses_with_a_one_second_retry_only_while_the_inbox_is_full(
    monkeypatch, otlp_client, telemetry_token, store_first, pg_engine
):
    from src.session_telemetry import inbox

    signal, body = _logs_body()
    monkeypatch.setattr(inbox, "inbox_limit_bytes", lambda: len(body) + 10)
    assert _post(otlp_client, signal, body, telemetry_token).status_code == 200
    refused = _post(otlp_client, signal, body, telemetry_token)
    assert refused.status_code == 503 and refused.headers["retry-after"] == "1"
    assert len(_inbox(pg_engine)) == 1


def test_the_receiver_refuses_once_pending_bytes_pass_the_configured_inbox_limit(
    monkeypatch, otlp_client, telemetry_token, store_first, pg_engine
):
    from app import instance_config
    from src.session_telemetry import inbox

    config = instance_config.load_instance_config()
    monkeypatch.setattr(
        instance_config, "_instance_config", {**config, "session_telemetry": {"inbox_limit_mib": 64}}
    )
    with pg_engine.begin() as conn:
        row_id = conn.execute(
            sa.text(
                "insert into otlp_inbox (received_at, signal, user_id, body, size_bytes, next_attempt_at) "
                "values (now(), 'logs', 'analyst1', :body, :size, now()) returning id"
            ),
            {"body": b"x", "size": 60 * inbox.MIB},
        ).scalar_one()
    signal, body = _logs_body()
    assert _post(otlp_client, signal, body, telemetry_token).status_code == 200

    with pg_engine.begin() as conn:
        conn.execute(sa.text("update otlp_inbox set size_bytes = :size where id = :id"), {"size": 65 * inbox.MIB, "id": row_id})
    monkeypatch.setattr(inbox, "_pending_checked_at", float("-inf"))
    refused = _post(otlp_client, signal, body, telemetry_token)
    assert refused.status_code == 503 and refused.headers["retry-after"] == "1"


def test_an_undecodable_batch_is_answered_200_kept_as_failed_and_tried_again_after_a_deploy(
    monkeypatch, otlp_client, telemetry_token, store_first, pg_engine
):
    from datetime import UTC, datetime, timedelta

    from app.worker import otlp_inbox_drain
    from src.repositories import otlp_inbox_repo

    monkeypatch.delenv("AGNES_VERSION", raising=False)
    assert _post(otlp_client, "logs", b"\xff\x00junk", telemetry_token).status_code == 200
    assert otlp_inbox_drain.drain_once() == 1
    [row] = _inbox(pg_engine)
    assert (row["state"], row["failed_reason"], row["failed_version"]) == ("failed", "undecodable", "dev")
    assert otlp_inbox_drain.requeue_failed_for_new_version() == 0

    monkeypatch.setenv("AGNES_VERSION", "next")
    assert otlp_inbox_drain.requeue_failed_for_new_version() == 1
    assert otlp_inbox_drain.drain_once() == 1
    assert otlp_inbox_drain.requeue_failed_for_new_version() == 0
    assert otlp_inbox_repo().status()["failed"] == {"undecodable": 1}

    assert otlp_inbox_repo().expire_failed(datetime.now(UTC) - timedelta(days=7)) == 0
    assert otlp_inbox_repo().expire_failed(datetime.now(UTC) + timedelta(days=1)) == 1


def test_the_worker_ingest_lane_empties_the_inbox(monkeypatch, otlp_client, telemetry_token, store_first, pg_engine):
    from app.worker.runtime import worker_loop
    from tests.test_worker_runtime import _run_and_cancel

    monkeypatch.setenv("AGNES_WORKER_LANES", "ingest")
    assert _post(otlp_client, "logs", claude_prompt_batch("s-lane", "hello"), telemetry_token).status_code == 200
    asyncio.run(
        _run_and_cancel(
            worker_loop(worker_id="lane-test", poll_interval_s=0.05), 0.1, until=lambda: not _inbox(pg_engine)
        )
    )
    assert _inbox(pg_engine) == [] and _shape("s-lane")[0] == "analyst1"


def test_a_crash_between_ingest_and_removal_counts_nothing_twice(otlp_client, telemetry_token, store_first, pg_engine):
    from app.worker import otlp_inbox_drain
    from src.repositories import otlp_inbox_repo
    from src.session_telemetry import inbox
    from src.session_telemetry.ingest import ingest

    body = claude_prompt_batch("s-crash", "hello")
    assert _post(otlp_client, "logs", body, telemetry_token).status_code == 200
    repo = otlp_inbox_repo()
    [row] = repo.claim(limit=4, lease_seconds=120)

    def killed(conn):
        raise RuntimeError("worker killed")

    with pytest.raises(RuntimeError):
        ingest("logs", body, token_user=_analyst(), token_id=None, received_at=row.received_at, settle=killed)
    assert [_count(pg_engine, t) for t in ("client_sessions", "client_session_events", "telemetry_batches")] == [0] * 3
    assert [r["state"] for r in _inbox(pg_engine)] == ["pending"]

    with pg_engine.begin() as conn:
        conn.execute(sa.text("update otlp_inbox set claimed_until = now() - interval '1 second'"))
    assert otlp_inbox_drain.drain_once() == 1
    assert _inbox(pg_engine) == [] and _count(pg_engine, "telemetry_batches") == 1
    events = _count(pg_engine, "client_session_events")

    with pytest.raises(inbox.ClaimLost):
        inbox.process(row)
    assert _count(pg_engine, "client_session_events") == events and _count(pg_engine, "telemetry_batches") == 1


def test_a_failing_row_backs_off_then_fails_at_the_attempt_limit(
    monkeypatch, otlp_client, telemetry_token, store_first, pg_engine
):
    from sqlalchemy.exc import OperationalError

    from app.worker import otlp_inbox_drain
    from src.session_telemetry import inbox

    def broken(row):
        raise ValueError("bad row")

    monkeypatch.setattr(inbox, "process", broken)
    assert _post(otlp_client, "logs", claude_prompt_batch("s-bad", "x"), telemetry_token).status_code == 200
    assert otlp_inbox_drain.drain_once() == 1
    [row] = _inbox(pg_engine)
    assert (row["state"], row["attempts"], row["last_error"]) == ("pending", 1, "ValueError: bad row")
    assert otlp_inbox_drain.drain_once() == 0

    def down(row):
        raise OperationalError("select", {}, Exception("connection refused"))

    monkeypatch.setattr(inbox, "process", down)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("update otlp_inbox set next_attempt_at = now(), attempts = :n"),
            {"n": otlp_inbox_drain.MAX_ATTEMPTS - 1},
        )
    assert otlp_inbox_drain.drain_once() == 1
    [row] = _inbox(pg_engine)
    assert (row["state"], row["failed_reason"]) == ("failed", "unavailable")


def test_a_session_marked_private_while_its_batch_waits_is_stored_scrubbed_without_a_raw_copy(
    otlp_client, telemetry_token, store_first, pg_engine
):
    from app.worker import otlp_inbox_drain
    from src.repositories import client_sessions_repo

    assert (
        _post(otlp_client, "logs", claude_prompt_batch("s-secret", "secret text"), telemetry_token).status_code == 200
    )
    assert client_sessions_repo().mark_private("s-secret", "analyst1") is not None
    assert otlp_inbox_drain.drain_once() == 1
    owner, events = _shape("s-secret")
    assert owner == "analyst1" and events and all(content is None for _, content, _, _ in events)
    assert _count(pg_engine, "telemetry_batches") == 0 and _inbox(pg_engine) == []


def test_erasing_an_account_removes_its_waiting_batches(otlp_client, telemetry_token, store_first, pg_engine):
    from src.repositories import client_sessions_repo

    assert _post(otlp_client, "logs", claude_prompt_batch("s-gone", "x"), telemetry_token).status_code == 200
    assert len(_inbox(pg_engine)) == 1
    client_sessions_repo().purge_owner("analyst1", "analyst@test.com")
    assert _inbox(pg_engine) == []


def test_a_full_inbox_reads_the_pending_total_once_per_interval_and_again_after_a_failed_read(
    monkeypatch, otlp_client, pg_engine
):
    from sqlalchemy.exc import OperationalError

    from src.repositories import otlp_inbox_repo
    from src.session_telemetry import inbox

    engine = otlp_inbox_repo().engine
    reads = []
    fail = [True]

    def count_reads(conn, cursor, statement, parameters, context, executemany):
        if "sum(size_bytes)" not in statement:
            return
        reads.append(statement)
        if fail[0]:
            fail[0] = False
            raise OperationalError(statement, {}, Exception("connection lost"))

    sa.event.listen(engine, "before_cursor_execute", count_reads)
    monkeypatch.setattr(inbox, "inbox_limit_bytes", lambda: 1)
    monkeypatch.setattr(inbox, "_NEAR_CAP_CHECK_SECONDS", 3600)
    monkeypatch.setattr(inbox, "_pending", 2)
    monkeypatch.setattr(inbox, "_pending_checked_at", float("-inf"))
    try:
        with pytest.raises(OperationalError):
            inbox.inbox_is_full(1)
        for _ in range(50):
            inbox.inbox_is_full(2)
    finally:
        sa.event.remove(engine, "before_cursor_execute", count_reads)
    assert len(reads) == 2


def test_a_request_waits_for_a_read_in_progress_and_then_gives_up(monkeypatch, otlp_client):
    from src.session_telemetry import inbox

    monkeypatch.setattr(inbox, "_pending", 0)
    monkeypatch.setattr(inbox, "_pending_checked_at", float("-inf"))
    with monkeypatch.context() as waiting:
        waiting.setattr(inbox, "_PENDING_READ_TIMEOUT_MS", 10)
        with inbox._pending_read, pytest.raises(inbox.PendingReadTimeout):
            inbox.inbox_is_full(1)
    assert inbox.inbox_is_full(1) is False


def test_a_shared_token_batch_resolves_its_owner_on_one_connection(otlp_client, pg_engine):
    from src.repositories import client_sessions_repo, users_repo
    from src.session_telemetry.ingest import ingest

    users_repo().create_service_account(id="svc-otlp", email="svc-otlp@test.com", name="Svc")
    pool = client_sessions_repo().engine.pool
    held = [0]
    peak = [0]

    def out(*args):
        held[0] += 1
        peak[0] = max(peak[0], held[0])

    def back(*args):
        held[0] -= 1

    sa.event.listen(pool, "checkout", out)
    sa.event.listen(pool, "checkin", back)
    try:
        result = ingest(
            "logs",
            claude_prompt_batch("s-shared", "hello", attrs={"user.email": "analyst@test.com"}),
            token_user=users_repo().get_by_id("svc-otlp"),
            token_id=None,
        )
    finally:
        sa.event.remove(pool, "checkout", out)
        sa.event.remove(pool, "checkin", back)
    assert result.changed_sessions and peak[0] == 1
    owner = client_sessions_repo().get(result.changed_sessions[0])["owner_user_id"]
    assert owner == users_repo().get_by_email_ci("analyst@test.com")["id"]


def test_the_grouped_drain_stores_what_the_one_by_one_drain_stores(
    monkeypatch, otlp_client, telemetry_token, store_first, pg_engine
):
    from app import switches
    from app.worker import otlp_inbox_drain
    from src.repositories import client_sessions_repo, users_repo

    users_repo().create_service_account(id="svc-group", email="svc-group@test.com", name="Svc")
    shared = mint_pat("svc-group", "svc-group@test.com", CreateTokenRequest(name="svc", expires_in_days=30)).token
    other = mint_pat("admin1", "admin@test.com", CreateTokenRequest(name="other", expires_in_days=30)).token
    grouped = {"on": False}
    real = switches.switch_value

    def switch_value(name):
        return grouped["on"] if name == "otlp_grouped_drain" else real(name)

    monkeypatch.setattr(switches, "switch_value", switch_value)
    repo = client_sessions_repo()

    def send(prefix):
        shared_attrs = {"user.email": "analyst@test.com", "user.account_uuid": f"{prefix}-acct"}
        for token, body in (
            (other, claude_prompt_batch(f"{prefix}-c", "first owner")),
            (telemetry_token, claude_prompt_batch(f"{prefix}-a", "first")),
            (telemetry_token, claude_prompt_batch(f"{prefix}-a", "second", attrs={"prompt.id": f"{prefix}-a-p2"})),
            (other, claude_prompt_batch(f"{prefix}-a", "not theirs", attrs={"prompt.id": f"{prefix}-a-p3"})),
            (telemetry_token, b"\xff\x00junk"),
            (telemetry_token, claude_prompt_batch(f"{prefix}-c", "second", attrs={"prompt.id": f"{prefix}-c-p2"})),
            (telemetry_token, claude_prompt_batch(f"{prefix}-a", "again")),
            (shared, claude_prompt_batch(f"{prefix}-s", "hi", attrs=shared_attrs)),
            (telemetry_token, claude_prompt_batch(f"{prefix}-p", "secret")),
            (shared, claude_prompt_batch(f"{prefix}-t", "later", attrs=shared_attrs)),
        ):
            assert _post(otlp_client, "logs", body, token).status_code == 200
        assert repo.mark_private(f"{prefix}-p", "analyst1") is not None
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "update otlp_inbox set attempts = 1 "
                    "where id = (select min(id) from otlp_inbox where state = 'pending')"
                )
            )
            return conn.execute(
                sa.text(
                    "update otlp_inbox set received_at = received_at + interval '6 minutes' "
                    "where id = (select max(id) from otlp_inbox where state = 'pending') returning received_at"
                )
            ).scalar_one()

    def last_seen(prefix):
        with pg_engine.connect() as conn:
            return conn.execute(
                sa.text("select last_seen_at from client_identities where kind = 'account' and value = :v"),
                {"v": f"{prefix}-acct"},
            ).scalar_one()

    def stored(prefix):
        sessions = {suffix: repo.find("claude_code", f"{prefix}-{suffix}") for suffix in ("a", "c", "s", "p", "t")}
        assert all(session["events"] == len(repo.events(session["id"])) for session in sessions.values())
        return [
            (
                _shape(f"{prefix}-{suffix}"),
                session["events"],
                session["owner_source"],
                session["first_event_at"],
                session["last_event_at"],
            )
            for suffix, session in sessions.items()
        ]

    latest_one = send("one")
    while otlp_inbox_drain.drain_once():
        pass
    batches_one = _count(pg_engine, "telemetry_batches")
    grouped["on"] = True
    latest_group = send("group")
    assert otlp_inbox_drain.drain_once() == 10
    assert (last_seen("one"), last_seen("group")) == (latest_one, latest_group)
    assert [row["failed_reason"] for row in _inbox(pg_engine)] == ["undecodable", "undecodable"]
    assert stored("group") == stored("one")
    assert _shape("group-c")[0] == "admin1"
    assert _count(pg_engine, "telemetry_batches") - batches_one == batches_one


@pytest.fixture
def grouped_drain(monkeypatch, store_first):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "otlp_grouped_drain" or real(name))


def _wait_for(condition):
    deadline = time.monotonic() + 30
    pause = threading.Event()
    while not condition():
        assert time.monotonic() < deadline
        pause.wait(0.02)


def _waiting_on_a_mark(engine):
    with engine.connect() as conn:
        waiting = conn.execute(
            sa.text(
                "select pid from pg_locks where locktype = 'advisory' and not granted "
                "and database = (select oid from pg_database where datname = current_database())"
            )
        )
        return waiting.scalars().all()


@contextlib.contextmanager
def _mark_held(engine, client_session_id):
    from src.repositories import client_sessions_repo

    with engine.connect() as conn, conn.begin():
        client_sessions_repo().lock_private_marks_in(conn, [client_session_id])
        yield


def test_a_group_whose_claim_is_taken_over_stores_nothing_and_its_other_rows_are_stored_once(
    otlp_client, telemetry_token, grouped_drain, pg_engine
):
    from app.worker import otlp_inbox_drain
    from src.repositories import client_sessions_repo, otlp_inbox_repo
    from src.session_telemetry import inbox

    for n in range(3):
        assert _post(otlp_client, "logs", claude_prompt_batch(f"s-lost-{n}", "hi"), telemetry_token).status_code == 200
    lost = _inbox(pg_engine)[1]["id"]
    drain = threading.Thread(target=otlp_inbox_drain.drain_once)
    with _mark_held(pg_engine, "s-lost-1"):
        drain.start()
        _wait_for(lambda: _waiting_on_a_mark(pg_engine))
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text("update otlp_inbox set claimed_until = now() - interval '1 second' where id = :id"),
                {"id": lost},
            )
        [taken] = otlp_inbox_repo().claim(limit=1, lease_seconds=120)
    drain.join(timeout=60)
    repo = client_sessions_repo()
    assert not drain.is_alive() and [row["id"] for row in _inbox(pg_engine)] == [taken.id] == [lost]
    assert repo.find("claude_code", "s-lost-1") is None and _count(pg_engine, "telemetry_batches") == 2

    inbox.process(taken)
    sessions = [repo.find("claude_code", f"s-lost-{n}") for n in range(3)]
    assert [s["events"] for s in sessions] == [len(repo.events(s["id"])) for s in sessions] == [1, 1, 1]
    assert _inbox(pg_engine) == [] and _count(pg_engine, "telemetry_batches") == 3


def test_a_group_whose_connection_drops_is_stored_by_one_more_try_as_a_group(
    otlp_client, telemetry_token, grouped_drain, pg_engine
):
    from app.worker import otlp_inbox_drain
    from src.repositories import client_sessions_repo

    for prompt in ("first", "second"):
        body = claude_prompt_batch("s-drop", prompt, attrs={"prompt.id": f"s-drop-{prompt}"})
        assert _post(otlp_client, "logs", body, telemetry_token).status_code == 200
    drain = threading.Thread(target=otlp_inbox_drain.drain_once)
    with _mark_held(pg_engine, "s-drop"):
        drain.start()
        _wait_for(lambda: _waiting_on_a_mark(pg_engine))
        [dropped] = _waiting_on_a_mark(pg_engine)
        with pg_engine.connect() as conn:
            assert conn.execute(sa.text("select pg_terminate_backend(:pid)"), {"pid": dropped}).scalar()
        _wait_for(lambda: (waiting := _waiting_on_a_mark(pg_engine)) and dropped not in waiting)
    drain.join(timeout=60)
    session = client_sessions_repo().find("claude_code", "s-drop")
    assert not drain.is_alive() and _inbox(pg_engine) == []
    assert (session["revision"], session["events"], _count(pg_engine, "telemetry_batches")) == (1, 2, 2)


def test_concurrent_grouped_drains_store_every_event_once(otlp_client, telemetry_token, grouped_drain, pg_engine):
    from app.worker import otlp_inbox_drain
    from src.repositories import client_sessions_repo

    for n in range(96):
        session = f"s-busy-{n % 4}"
        body = claude_prompt_batch(session, f"prompt {n}", attrs={"prompt.id": f"{session}-p{n // 4 % 12}"})
        assert _post(otlp_client, "logs", body, telemetry_token).status_code == 200
    drains = [threading.Thread(target=otlp_inbox_drain.drain_once) for _ in range(3)]
    for drain in drains:
        drain.start()
    for drain in drains:
        drain.join(timeout=120)
    while otlp_inbox_drain.drain_once():
        pass
    repo = client_sessions_repo()
    sessions = [repo.find("claude_code", f"s-busy-{n}") for n in range(4)]
    assert [s["events"] for s in sessions] == [len(repo.events(s["id"])) for s in sessions] == [12] * 4
    assert _inbox(pg_engine) == [] and _count(pg_engine, "telemetry_batches") == 96


def test_a_grouped_claim_stops_at_the_byte_cap_but_always_takes_one_row(
    otlp_client, telemetry_token, store_first, pg_engine
):
    from src.repositories import otlp_inbox_repo

    for n in range(3):
        assert _post(otlp_client, "logs", claude_prompt_batch(f"s-cap-{n}", "hi"), telemetry_token).status_code == 200
    rows = _inbox(pg_engine)
    capped = otlp_inbox_repo().claim(limit=32, lease_seconds=120, max_bytes=rows[0]["size_bytes"] + 1)
    assert [row.id for row in capped] == [row["id"] for row in rows[:2]]
    assert [row.id for row in otlp_inbox_repo().claim(limit=32, lease_seconds=120, max_bytes=1)] == [rows[2]["id"]]
