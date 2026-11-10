import asyncio
import base64

import pytest
import sqlalchemy as sa

from app.api.tokens import CreateTokenRequest, mint_pat
from app.auth.pat_resolver import TELEMETRY_SCOPE
from src.session_telemetry import ledger
from tests._wait import wait_until
from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.session_telemetry_fixtures import batches


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    monkeypatch.delenv("LOCAL_DEV_MODE", raising=False)
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    ledger.reset()
    yield client, admin_token, pg_engine
    ledger.reset()
    from app.api import otlp

    otlp._slots = asyncio.Semaphore(otlp._MAX_CONCURRENT)


@pytest.fixture
def telemetry_token(env):
    return mint_pat(
        "analyst1", "analyst@test.com", CreateTokenRequest(name="otel", scope=TELEMETRY_SCOPE, expires_in_days=None)
    ).token


def _post(client, signal, body, token, **headers):
    h = {"Content-Type": "application/x-protobuf", **headers}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return client.post(f"/api/otlp/v1/{signal}", content=body, headers=h)


def _rows(engine):
    with engine.connect() as conn:
        return {
            (row.signal, row.outcome): row.requests
            for row in conn.execute(
                sa.text(
                    "select signal, outcome, sum(requests)::int as requests from otlp_outcome_minutes group by 1, 2"
                )
            )
        }


def test_every_answer_is_counted_and_the_report_agrees(env, telemetry_token, monkeypatch):
    from sqlalchemy.exc import OperationalError

    from app import switches
    from app.api import otlp
    from cli.commands.admin_usage import _health_lines
    from src.session_telemetry.health import UNAUTHORIZED_PHRASES

    client, admin_token, engine = env
    signal, body = next(b for b in batches("codex_basic") if b[0] == "logs")
    assert _post(client, signal, body, telemetry_token).status_code == 200
    lowercase = {"Content-Type": "application/x-protobuf", "Authorization": f"bearer {telemetry_token}"}
    assert client.post("/api/otlp/v1/logs", content=body, headers=lowercase).status_code == 200
    assert (
        _post(client, "logs", body, None, **{"User-Agent": "OTel-OTLP-Exporter-JavaScript/0.208.0"}).status_code == 401
    )
    credential = base64.b64encode(b"user:secret").decode()
    basic = {"Authorization": "Basic " + credential, "User-Agent": "OTel-OTLP-Exporter-Rust/0.31.1\x1b[2J"}
    assert _post(client, "logs", body, None, **basic).status_code == 401
    assert _post(client, "logs", body, None, Authorization=credential).status_code == 401
    assert _post(client, "logs", body, "not-a-token").status_code == 401
    assert _post(client, "logs", b"x", telemetry_token, **{"Content-Type": "application/json"}).status_code == 415
    assert _post(client, "logs", b"\x00" * (8 * 1024 * 1024 + 1), telemetry_token).status_code == 413
    assert _post(client, "logs", b"\xff\x00junk", telemetry_token).status_code == 400
    assert _post(client, "nope", b"", telemetry_token).status_code == 404

    monkeypatch.setattr(otlp, "_SLOT_WAIT_SECONDS", 0.05)
    otlp._slots = asyncio.Semaphore(0)
    assert _post(client, "logs", b"\x0a\x00", telemetry_token).status_code == 503
    otlp._slots = asyncio.Semaphore(otlp._MAX_CONCURRENT)

    def down(*args, **kwargs):
        raise OperationalError("select", {}, Exception("connection refused"))

    monkeypatch.setattr(otlp, "ingest", down)
    assert _post(client, "logs", b"\x0a\x00", telemetry_token).status_code == 503

    assert ledger.flush() is True
    counted = _rows(engine)
    assert counted == {
        ("logs", "accepted"): 2,
        ("logs", "unauthorized"): 4,
        ("logs", "unsupported_media_type"): 1,
        ("logs", "too_large"): 1,
        ("logs", "undecodable"): 1,
        ("other", "unknown_signal"): 1,
        ("logs", "busy"): 1,
        ("logs", "db_unavailable"): 1,
    }

    admin = {"Authorization": f"Bearer {admin_token}"}
    assert client.get("/api/admin/telemetry/health", headers=admin).status_code == 404
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "telemetry_health" or real(name))
    report = client.get("/api/admin/telemetry/health?window=1h", headers=admin).json()
    assert {o["outcome"]: o["requests"] for o in report["requests"]["by_outcome"]} == {
        "accepted": 2,
        "busy": 1,
        "db_unavailable": 1,
        "too_large": 1,
        "undecodable": 1,
        "unauthorized": 4,
        "unknown_signal": 1,
        "unsupported_media_type": 1,
    }
    assert report["requests"]["total"] == 12 and report["requests"]["refused"] == 4
    assert report["verdict"]["state"] == "refusing" and report["verdict"]["loss_measured"] is False
    assert sum(sum(point["outcomes"].values()) for point in report["series"]) == 12
    rejected = report["coverage"]["rejected"]
    senders = {(t["reason"], t["scheme"], t["user_agent"]): t["requests"] for t in rejected["tokens"]}
    assert senders == {
        ("no_header", None, "OTel-OTLP-Exporter-JavaScript/0.208.0"): 1,
        ("malformed_header", "Basic", "OTel-OTLP-Exporter-Rust/0.31.1?[2J"): 1,
        ("malformed_header", "", "testclient"): 1,
        ("invalid_token", None, "testclient"): 1,
    }
    assert {r["reason"]: r["requests"] for r in rejected["by_reason"]} == {
        "no_header": 1,
        "malformed_header": 2,
        "invalid_token": 1,
    }
    assert any(e["code"] == "unauthorized" and e["count"] == 4 for e in report["verdict"]["evidence"])
    headline = report["verdict"]["headline"]
    assert f"2 {UNAUTHORIZED_PHRASES['malformed_header']}" in headline
    assert f"1 {UNAUTHORIZED_PHRASES['no_header']}" in headline
    with engine.connect() as conn:
        stored = conn.execute(sa.text("select * from otlp_rejected_token_minutes")).all()
    assert not [row for row in stored if any(credential.rstrip("=") in str(value) for value in row)]
    text = "\n".join(_health_lines(report))
    assert "verdict: refusing" in text and "requests: 12" in text and "busy 1" in text
    assert "client OTel-OTLP-Exporter-JavaScript/0.208.0" in text


def test_a_client_rotating_its_user_agent_folds_into_one_row(env, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from src.repositories import telemetry_health_repo

    engine = env[2]
    monkeypatch.setattr(ledger.time, "time", lambda: 1_800_000_000.0)
    for n in range(ledger.MAX_USER_AGENTS_PER_MINUTE + 15):
        ledger.record_rejected_token(None, None, "no_header", user_agent=f"agent/{n}")
    ledger.record_rejected_token(None, None, "no_header", user_agent="agent/0")
    ledger.record_rejected_token("t1", "u1", "pat_expired", user_agent="agent/0")
    ledger.record_rejected_token("t1", "u1", "pat_expired", user_agent="agent/1")
    monkeypatch.setattr(ledger, "MAX_REJECTED_CELLS", len(ledger._rejected))
    ledger.record_rejected_token("t1", "u1", "pat_expired")
    monkeypatch.setattr(ledger, "MAX_OVERFLOW_CELLS", 1)
    ledger.record_rejected_token("t1", "u1", "deactivated")
    assert ledger.flush() is True
    with engine.connect() as conn:
        rows = dict(
            conn.execute(sa.text("select user_agent || '/' || reason, requests from otlp_rejected_token_minutes")).all()
        )
    assert len(rows) == ledger.MAX_USER_AGENTS_PER_MINUTE + 4
    assert rows[f"{ledger.OTHER_USER_AGENTS}/no_header"] == 15 and rows["agent/0/no_header"] == 2
    assert rows[f"{ledger.OTHER_USER_AGENTS}/pat_expired"] == 1
    assert f"{ledger.OTHER_USER_AGENTS}/deactivated" not in rows
    at = datetime.fromtimestamp(1_800_000_000, UTC)
    listed = telemetry_health_repo().rejected_tokens(at - timedelta(minutes=1), at + timedelta(minutes=1), 30)
    assert [(r["requests"], r["user_agents"]) for r in listed["tokens"] if r["token_id"] == "t1"] == [(2, 2)]


def test_a_stored_batch_counts_as_one_request_and_a_failed_one_as_missing_events(env, telemetry_token, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app import switches
    from app.worker import otlp_inbox_drain
    from src.repositories import otlp_inbox_repo
    from src.session_telemetry import inbox

    client, admin_token, engine = env
    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: name in ("otlp_store_first", "telemetry_health") or real(name)
    )
    monkeypatch.setattr(inbox, "_FULL_CHECK_SECONDS", 0)
    signal, body = next(b for b in batches("codex_basic") if b[0] == "logs")
    assert _post(client, signal, body, telemetry_token).status_code == 200
    assert _post(client, "logs", b"\xff\x00junk", telemetry_token).status_code == 200
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "update otlp_inbox set received_at = received_at - interval '10 minutes' "
                "where id = (select max(id) from otlp_inbox)"
            )
        )
    assert ledger.flush() is True
    admin = {"Authorization": f"Bearer {admin_token}"}
    waiting = client.get("/api/admin/telemetry/health?window=1h", headers=admin).json()["verdict"]
    assert waiting["state"] == "near_limit"
    assert [(e["code"], e["count"]) for e in waiting["evidence"]] == [("inbox_backlog", 2)]
    assert otlp_inbox_drain.drain_once() == 2

    assert ledger.flush() is True
    assert _rows(engine) == {
        ("logs", "accepted"): 2,
        ("logs", "processed"): 1,
        ("logs", "processing_undecodable"): 1,
    }
    report = client.get("/api/admin/telemetry/health?window=1h", headers=admin).json()
    assert report["requests"]["total"] == 2 and report["requests"]["refused"] == 0
    assert {o["outcome"]: o["requests"] for o in report["requests"]["by_outcome"]} == {"accepted": 2}
    assert sum(sum(point["outcomes"].values()) for point in report["series"]) == 2
    assert report["headroom"]["requests_per_minute"]["peak"] <= 2
    assert report["verdict"]["state"] == "missing_events"
    assert [(e["code"], e["count"]) for e in report["verdict"]["evidence"]] == [("processing_undecodable", 1)]

    assert otlp_inbox_repo().expire_failed(datetime.now(UTC) + timedelta(days=1)) == 1
    report = client.get("/api/admin/telemetry/health?window=1h", headers=admin).json()
    assert report["verdict"]["state"] == "ok"
    assert [e["code"] for e in report["verdict"]["evidence"]] == []
    assert _rows(engine)[("logs", "processing_undecodable")] == 1


def test_a_failed_flush_keeps_the_counts_and_never_reaches_the_request(env, telemetry_token, monkeypatch):
    from src import repositories

    client, _admin_token, engine = env
    signal, body = next(b for b in batches("codex_basic") if b[0] == "logs")
    real = repositories.telemetry_health_repo

    def broken():
        raise OSError("database is down")

    monkeypatch.setattr(repositories, "telemetry_health_repo", broken)
    assert _post(client, signal, body, telemetry_token).status_code == 200
    assert ledger.flush() is False
    assert ledger.pending()["cells"] == 1
    monkeypatch.setattr(repositories, "telemetry_health_repo", real)
    assert _post(client, signal, body, telemetry_token).status_code == 200
    assert ledger.flush() is True
    assert _rows(engine) == {("logs", "accepted"): 2}

    class CommittedThenFailed:
        def add(self, *args, **kwargs):
            real().add(*args, **kwargs)
            raise OSError("connection dropped after COMMIT")

    monkeypatch.setattr(repositories, "telemetry_health_repo", CommittedThenFailed)
    assert ledger.flush() is False
    monkeypatch.setattr(repositories, "telemetry_health_repo", real)
    assert ledger.flush() is True
    assert _rows(engine) == {("logs", "accepted"): 2}


def test_backends_waiting_on_a_lock_are_sampled_by_the_flush(env, monkeypatch):
    import threading

    from app import switches
    from src.session_telemetry.health import build_report

    _client, _admin_token, engine = env
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "telemetry_health" or real(name))
    holder = engine.connect()
    holder.execute(sa.text("select pg_advisory_lock(4242)"))

    def wait_for_it():
        with engine.connect() as conn:
            conn.execute(sa.text("select pg_advisory_lock(4242)"))

    def sampled():
        ledger.sample_lock_waits()
        return ledger.pending()["locks"]

    waiter = threading.Thread(target=wait_for_it)
    waiter.start()
    try:
        wait_until(sampled, timeout=5.0, interval=0.1)
    finally:
        holder.execute(sa.text("select pg_advisory_unlock(4242)"))
        holder.close()
        waiter.join(timeout=10)
    assert ledger.flush() is True
    locks = build_report("1h")["headroom"]["lock_waits"]
    assert locks["peak_waiters"] >= 1 and locks["minutes"] == 1


def test_a_full_inbox_is_counted_as_its_own_refusal_and_named_in_the_verdict(env, telemetry_token, monkeypatch):
    from src.session_telemetry import inbox

    client, admin_token, engine = env
    admin = {"Authorization": f"Bearer {admin_token}"}
    features = {"sections": {"features": {"otlp_store_first": True, "telemetry_health": True}}}
    assert client.post("/api/admin/server-config", json=features, headers=admin).status_code == 200
    monkeypatch.setattr(inbox, "_FULL_CHECK_SECONDS", 0)
    monkeypatch.setattr(inbox, "inbox_limit_bytes", lambda: 1)
    signal, body = next(b for b in batches("codex_basic") if b[0] == "logs")
    assert _post(client, signal, body, telemetry_token).status_code == 503

    assert ledger.flush() is True
    assert _rows(engine) == {("logs", "inbox_full"): 1}
    report = client.get("/api/admin/telemetry/health?window=1h", headers=admin).json()
    assert report["requests"]["refused"] == 1
    assert "inbox_full" in {item["code"] for item in report["verdict"]["evidence"]}


def test_refusals_without_a_usable_token_alone_make_the_verdict_refusing():
    from datetime import UTC, datetime

    from src.session_telemetry.health import UNAUTHORIZED_PHRASES, period_for, verdict

    rejected = {
        "identified_requests": 0,
        "by_reason": [{"reason": "no_header", "requests": 2729}, {"reason": "malformed_header", "requests": 1020}],
    }
    found = verdict(
        period_for("24h", datetime.now(UTC)),
        {"accepted": 10, "unauthorized": 3749},
        {"hot_minutes": 0},
        {"behind": False},
        rejected,
        {"failed": {}},
        False,
    )
    assert found["state"] == "refusing"
    assert {"code": "unauthorized", "count": 3749} == {k: found["evidence"][0][k] for k in ("code", "count")}
    assert f"2,729 {UNAUTHORIZED_PHRASES['no_header']}" in found["headline"]
    assert f"1,020 {UNAUTHORIZED_PHRASES['malformed_header']}" in found["headline"]
