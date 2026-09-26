"""Workspace usage telemetry — emission, flush and daily summary (spec
2026-09-26 §2 "Records" + "Pipeline", Task 5).

PG-side by necessity: the outbox is Postgres-only (A3). ``emit``/``flush``/
``run_daily`` run against the real repository; the config, the backend check,
the user lookup and the HTTP send are swapped for fakes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifact_reminders_telemetry_pg import _upgrade

UT = "src.artifacts.usage_telemetry"
USERS = {
    "u1": {"id": "u1", "email": "ann@example.com", "name": "Ann Example"},
    "u2": {"id": "u2", "email": "bob@example.com", "name": "Bob Example"},
}


@pytest.fixture
def repo(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for u in USERS.values():
            conn.execute(
                sa.text("INSERT INTO users (id, email, name, created_at) VALUES (:id, :email, :name, now())"), u
            )
        for pid, mode in (("static1", "none"), ("live1", "shared")):
            conn.execute(
                sa.text(
                    "INSERT INTO artifacts (id, share_id, owner_user_id, title, data_mode, created_at, updated_at) "
                    "VALUES (:id, :id, 'u1', 'Secret title', :mode, now(), now())"
                ),
                {"id": pid, "mode": mode},
            )
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    return ArtifactsPgRepository(pg_engine)


@pytest.fixture
def cfg(monkeypatch, repo):
    config = {
        "enabled": True,
        "endpoint": "https://collector.example.com/v1/logs",
        "scope": "all",
        "include_identity": False,
        "events": True,
    }
    monkeypatch.setattr(f"{UT}._telemetry_config", lambda: dict(config))
    monkeypatch.setattr(f"{UT}._repo", lambda: repo)
    monkeypatch.setattr(f"{UT}._use_pg", lambda: True)
    monkeypatch.setattr(f"{UT}._lookup_user", lambda uid: USERS.get(uid))
    monkeypatch.setattr(
        f"{UT}.resource_attributes",
        lambda: {"service.name": "agnes", "service.version": "1.2.3", "agnes.instance": "Test"},
    )
    return config


def _events(repo) -> list[dict]:
    with repo.engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT * FROM artifact_usage_events ORDER BY occurred_at, id")).mappings().all()
    return [dict(r) for r in rows]


def _art(repo, pid="static1"):
    return repo.get(pid)


# -- emit: switches, scope, identity ------------------------------------


def test_emit_is_a_noop_while_disabled(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["enabled"] = False
    assert ut.emit(ut.EVENT_COMMENT, _art(repo), actor={"id": "u1"}) is None
    assert _events(repo) == []


def test_emit_is_a_noop_on_duckdb(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    monkeypatch.setattr(f"{UT}._use_pg", lambda: False)
    assert ut.emit(ut.EVENT_COMMENT, _art(repo)) is None
    assert _events(repo) == []


@pytest.mark.parametrize(
    ("scope", "expected"),
    [("all", {"static1", "live1"}), ("live", {"live1"}), ("static", {"static1"})],
)
def test_scope_filter_by_data_mode(repo, cfg, scope, expected):
    from src.artifacts import usage_telemetry as ut

    cfg["scope"] = scope
    for pid in ("static1", "live1"):
        ut.emit(ut.EVENT_VERSION, pid, actor={"id": "u1"}, attributes={"agnes.version.action": "publish"})
    assert {e["artifact_id"] for e in _events(repo)} == expected


def test_base_attributes_and_no_identity_by_default(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    ut.emit(ut.EVENT_COMMENT, _art(repo, "live1"), actor={"id": "u1"}, attributes={"agnes.comment.action": "create"})
    (event,) = _events(repo)
    attrs = event["attributes"]
    assert attrs["event.name"] == "agnes.artifact.comment"
    assert attrs["agnes.artifact.id"] == "live1"
    assert attrs["agnes.artifact.data_mode"] == "shared"
    assert attrs["agnes.artifact.live_data"] is True
    assert attrs["agnes.artifact.status"] == "draft"
    assert attrs["agnes.comment.action"] == "create"
    assert len(attrs["agnes.event.id"]) == 36
    assert not any(k.startswith("user.") for k in attrs)
    # Never content: not even the title leaves.
    assert "Secret title" not in str(attrs)


def test_identity_on_for_a_signed_in_person(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["include_identity"] = True
    ut.emit(ut.EVENT_COMMENT, _art(repo), actor={"id": "u1"}, attributes={"agnes.comment.action": "reply"})
    attrs = _events(repo)[0]["attributes"]
    assert (attrs["user.id"], attrs["user.email"], attrs["user.full_name"]) == (
        "u1",
        "ann@example.com",
        "Ann Example",
    )


def test_identity_never_for_an_agent_principal(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["include_identity"] = True
    ut.emit(ut.EVENT_VERSION, _art(repo), actor={"id": "u1", "principal": "agent", "agent_id": "a1"})
    assert not any(k.startswith("user.") for k in _events(repo)[0]["attributes"])


def test_anonymous_read_never_carries_identity(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["include_identity"] = True
    ut.emit(ut.EVENT_READ, _art(repo), actor=None, attributes={"agnes.read.route": "page"})
    attrs = _events(repo)[0]["attributes"]
    assert attrs["agnes.read.kind"] == "anonymous"
    assert not any(k.startswith("user.") for k in attrs)
    assert "_user" not in attrs


def test_signed_in_read_kind_user(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    ut.emit(ut.EVENT_READ, _art(repo), actor={"id": "u2"}, attributes={"agnes.read.route": "raw"})
    attrs = _events(repo)[0]["attributes"]
    assert attrs["agnes.read.kind"] == "user" and attrs["agnes.read.route"] == "raw"
    assert attrs["_user"] == "u2"  # internal, stripped on send
    assert "user.id" not in attrs  # identity is off


# -- read dedupe ----------------------------------------------------------


def test_read_dedupe_per_artifact_and_reader(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    assert ut.emit(ut.EVENT_READ, _art(repo), actor={"id": "u1"}) is not None
    assert ut.emit(ut.EVENT_READ, _art(repo), actor={"id": "u1"}) is None  # same reader, same window
    assert ut.emit(ut.EVENT_READ, _art(repo), actor={"id": "u2"}) is not None
    assert ut.emit(ut.EVENT_READ, _art(repo), actor=None) is not None
    assert ut.emit(ut.EVENT_READ, _art(repo), actor=None) is None  # anonymous collapse onto one key
    assert ut.emit(ut.EVENT_READ, _art(repo, "live1"), actor={"id": "u1"}) is not None  # other artifact
    assert len(_events(repo)) == 4


def test_read_dedupe_ignores_readership_setting(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    art = {**_art(repo), "readership_enabled": False}
    assert ut.emit(ut.EVENT_READ, art, actor={"id": "u1"}) is not None


# -- the events toggle ------------------------------------------------------


def test_events_off_records_reads_for_the_daily_summary_but_sends_nothing(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["events"] = False
    assert ut.emit(ut.EVENT_READ, _art(repo), actor={"id": "u1"}) is not None
    assert ut.emit(ut.EVENT_DATA_REFRESH, _art(repo, "live1"), attributes={"agnes.data.ok": True}) is not None
    assert ut.emit(ut.EVENT_COMMENT, _art(repo), actor={"id": "u1"}) is None
    assert len(_events(repo)) == 2
    assert repo.due_usage_events(limit=10, now=datetime.now(UTC) + timedelta(minutes=1)) == []


# -- in the caller's transaction ------------------------------------------


def test_emit_with_conn_commits_with_the_write_and_never_aborts_it(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET title = 'Renamed' WHERE id = 'static1'"))
        ut.emit(ut.EVENT_LIFECYCLE, _art(repo), attributes={"agnes.lifecycle.action": "status.final"}, conn=conn)
    assert len(_events(repo)) == 1

    def boom(*_a, **_k):
        raise RuntimeError("outbox down")

    monkeypatch.setattr(repo, "append_usage_event", boom)
    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET title = 'Again' WHERE id = 'static1'"))
        assert ut.emit(ut.EVENT_LIFECYCLE, _art(repo), conn=conn) is None
    assert _art(repo)["title"] == "Again"


def test_emit_never_raises(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    monkeypatch.setattr(f"{UT}._telemetry_config", lambda: 1 / 0)
    assert ut.emit(ut.EVENT_COMMENT, "static1") is None


# -- golden payload ---------------------------------------------------------


def test_golden_payload_for_an_outbox_event(cfg):
    from src.artifacts import usage_telemetry as ut

    at = datetime(2026, 9, 26, 12, 0, 0, tzinfo=UTC)
    event = {
        "id": "aue_1",
        "event_name": "agnes.artifact.read",
        "occurred_at": at,
        "attributes": {
            "agnes.read.route": "page",
            "_reader": "u:u1",
            "_user": "u1",
            "agnes.artifact.status": "final",
            "event.name": "agnes.artifact.read",
            "agnes.event.id": "11111111-1111-4111-8111-111111111111",
            "agnes.artifact.id": "p1",
            "agnes.artifact.live_data": False,
            "agnes.artifact.data_mode": "none",
            "agnes.read.kind": "user",
        },
    }
    payload = ut.build_otlp_payload([ut.record_from_event(event, observed=at)], ut.resource_attributes())
    assert payload == {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "agnes"}},
                        {"key": "service.version", "value": {"stringValue": "1.2.3"}},
                        {"key": "agnes.instance", "value": {"stringValue": "Test"}},
                    ]
                },
                "scopeLogs": [
                    {
                        "scope": {"name": "agnes.artifacts.usage_telemetry"},
                        "logRecords": [
                            {
                                "timeUnixNano": "1790424000000000000",
                                "observedTimeUnixNano": "1790424000000000000",
                                "severityText": "INFO",
                                "severityNumber": 9,
                                "body": {"stringValue": "artifact opened"},
                                "attributes": [
                                    {"key": "event.name", "value": {"stringValue": "agnes.artifact.read"}},
                                    {"key": "agnes.artifact.data_mode", "value": {"stringValue": "none"}},
                                    {"key": "agnes.artifact.id", "value": {"stringValue": "p1"}},
                                    {"key": "agnes.artifact.live_data", "value": {"boolValue": False}},
                                    {"key": "agnes.artifact.status", "value": {"stringValue": "final"}},
                                    {
                                        "key": "agnes.event.id",
                                        "value": {"stringValue": "11111111-1111-4111-8111-111111111111"},
                                    },
                                    {"key": "agnes.read.kind", "value": {"stringValue": "user"}},
                                    {"key": "agnes.read.route", "value": {"stringValue": "page"}},
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }


# -- flush --------------------------------------------------------------------


class _Sink:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.payloads: list[dict] = []

    def __call__(self, payload: dict) -> dict:
        self.payloads.append(payload)
        if self.ok:
            return {"status_code": 200, "ok": True, "error": None, "duration_ms": 1}
        return {"status_code": 503, "ok": False, "error": "the receiver answered HTTP 503", "duration_ms": 1}


def _queue(repo, n: int, *, at: datetime) -> list[str]:
    return [
        repo.append_usage_event(
            None,
            event_name="agnes.artifact.comment",
            artifact_id="static1",
            data_mode="none",
            occurred_at=at,
            attributes={"event.name": "agnes.artifact.comment", "_reader": "x"},
        )
        for _ in range(n)
    ]


def test_flush_sends_in_batches_of_100_and_strips_internal_keys(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    sink = _Sink()
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    now = datetime.now(UTC)
    _queue(repo, 150, at=now - timedelta(minutes=1))
    assert ut.flush(now=now) == {"status": "ok", "sent": 100}
    assert ut.flush(now=now) == {"status": "ok", "sent": 50}
    assert ut.flush(now=now) == {"status": "ok", "sent": 0}
    records = sink.payloads[0]["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
    assert len(records) == 100
    assert not any(a["key"].startswith("_") for r in records for a in r["attributes"])
    state = repo.usage_telemetry_state()
    assert state["last_success_at"] is not None and state["last_error"] is None


def test_flush_skips_while_disabled_on_duckdb_or_without_endpoint(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    sink = _Sink()
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    _queue(repo, 1, at=datetime.now(UTC))
    cfg["endpoint"] = ""
    assert ut.flush()["reason"] == "endpoint_not_configured"
    cfg["enabled"] = False
    assert ut.flush()["reason"] == "disabled"
    cfg["enabled"] = True
    monkeypatch.setattr(f"{UT}._use_pg", lambda: False)
    assert ut.flush()["reason"] == "requires_postgres_backend"
    assert sink.payloads == []


def test_flush_failure_defers_with_backoff_and_jitter(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    monkeypatch.setattr(f"{UT}.send_batch", _Sink(ok=False))
    now = datetime.now(UTC)
    (eid,) = _queue(repo, 1, at=now - timedelta(minutes=1))
    out = ut.flush(now=now, rand=lambda: 0.0)
    assert out == {"status": "failed", "deferred": 1, "dropped": 0, "paused": False}
    (event,) = _events(repo)
    assert event["attempts"] == 1 and event["sent_at"] is None
    assert event["next_attempt_at"] - now == timedelta(seconds=30)  # 60 s * 2**0 * 0.5
    assert repo.usage_telemetry_state()["last_error"] == "the receiver answered HTTP 503"
    # Not due before the backoff elapses.
    assert ut.flush(now=now + timedelta(seconds=10)) == {"status": "ok", "sent": 0}
    # Second failure doubles the base, capped at an hour.
    ut.flush(now=now + timedelta(seconds=31), rand=lambda: 1.0)
    event = _events(repo)[0]
    assert event["next_attempt_at"] - (now + timedelta(seconds=31)) == timedelta(seconds=120)
    assert ut._backoff_seconds(20, 0.999) <= ut.BACKOFF_MAX_S
    assert eid


def test_flush_drops_after_24h_and_pauses_after_five_exhausted_batches(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    sink = _Sink(ok=False)
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    now = datetime.now(UTC)
    for i in range(5):
        _queue(repo, 1, at=now - timedelta(hours=25))
        out = ut.flush(now=now + timedelta(seconds=i))
        assert out["dropped"] == 1
        assert out["paused"] is (i == 4)
    state = repo.usage_telemetry_state()
    assert state["paused"] is True and state["consecutive_exhausted_batches"] == 5
    dropped = _events(repo)
    assert all(e["sent_at"] is not None and e["last_error"] == ut.DROPPED for e in dropped)

    # Paused: nothing is sent.
    _queue(repo, 1, at=now)
    sent_before = len(sink.payloads)
    assert ut.flush(now=now + timedelta(minutes=5))["reason"] == "paused"
    assert len(sink.payloads) == sent_before

    # A config save / passing test resumes and resets the count.
    ut.resume()
    state = repo.usage_telemetry_state()
    assert state["paused"] is False and state["consecutive_exhausted_batches"] == 0
    sink.ok = True
    assert ut.flush(now=now + timedelta(minutes=5)) == {"status": "ok", "sent": 1}


def test_a_successful_batch_resets_the_exhausted_count(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    sink = _Sink(ok=False)
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    now = datetime.now(UTC)
    _queue(repo, 1, at=now - timedelta(hours=25))
    ut.flush(now=now)
    assert repo.usage_telemetry_state()["consecutive_exhausted_batches"] == 1
    sink.ok = True
    _queue(repo, 1, at=now)
    ut.flush(now=now)
    assert repo.usage_telemetry_state()["consecutive_exhausted_batches"] == 0


# -- daily summary --------------------------------------------------------------


def _fixture_day(repo):
    """Activity on 2026-09-25 UTC for static1 and live1, noise either side."""
    day = datetime(2026, 9, 25, tzinfo=UTC)

    def read(pid, at, user):
        repo.append_usage_event(
            None,
            event_name="agnes.artifact.read",
            artifact_id=pid,
            data_mode="none" if pid == "static1" else "shared",
            occurred_at=at,
            attributes={"_user": user} if user else {},
        )

    read("static1", day + timedelta(hours=1), "u1")
    read("static1", day + timedelta(hours=2), "u1")
    read("static1", day + timedelta(hours=3), "u2")
    read("static1", day + timedelta(hours=4), None)
    read("static1", day - timedelta(minutes=1), "u1")  # previous day
    read("live1", day + timedelta(hours=5), None)
    repo.append_usage_event(
        None,
        event_name="agnes.artifact.data_refresh",
        artifact_id="live1",
        data_mode="shared",
        occurred_at=day + timedelta(hours=6),
        attributes={},
    )
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_comment_threads (id, artifact_id, version_number, body, created_at) "
                "VALUES ('t1', 'static1', 1, 'x', :at)"
            ),
            {"at": day + timedelta(hours=7)},
        )
    return day


def _daily(repo) -> dict[str, dict]:
    return {e["artifact_id"]: e["attributes"] for e in _events(repo) if e["event_name"] == "agnes.artifact.usage.daily"}


def test_daily_aggregate_over_fixture_events(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    day = _fixture_day(repo)
    out = ut.run_daily(now=day + timedelta(days=1, minutes=15))
    assert out["status"] == "ok" and out["day"] == "2026-09-25" and out["queued"] == 2
    daily = _daily(repo)
    s = daily["static1"]
    assert (s["agnes.usage.day"], s["agnes.usage.opens"], s["agnes.usage.unique_users"]) == ("2026-09-25", 4, 2)
    assert (s["agnes.usage.anonymous_opens"], s["agnes.usage.comments"], s["agnes.usage.versions"]) == (1, 1, 0)
    assert s["agnes.usage.data_refreshes"] == 0
    assert "agnes.usage.users" not in s  # identity off
    lv = daily["live1"]
    assert (lv["agnes.usage.opens"], lv["agnes.usage.anonymous_opens"], lv["agnes.usage.data_refreshes"]) == (1, 1, 1)
    assert s["agnes.event.id"] == ut.daily_event_id("static1", day.date())


def test_daily_with_identity_lists_user_emails_and_honours_scope(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["include_identity"] = True
    cfg["scope"] = "static"
    day = _fixture_day(repo)
    ut.run_daily(now=day + timedelta(days=1, minutes=15))
    daily = _daily(repo)
    assert set(daily) == {"static1"}
    assert daily["static1"]["agnes.usage.users"] == ["ann@example.com", "bob@example.com"]


def test_daily_is_sent_even_with_the_event_stream_off(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["events"] = False
    day = _fixture_day(repo)
    ut.run_daily(now=day + timedelta(days=1, minutes=15))
    due = repo.due_usage_events(limit=200, now=datetime.now(UTC) + timedelta(days=400))
    assert {e["event_name"] for e in due} >= {"agnes.artifact.usage.daily"}


def test_daily_prunes_sent_events_older_than_30_days(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    now = datetime(2026, 9, 26, 0, 15, tzinfo=UTC)
    (old,) = _queue(repo, 1, at=now - timedelta(days=40))
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_usage_events SET sent_at = :at WHERE id = :id"),
            {"at": now - timedelta(days=31), "id": old},
        )
    (recent,) = _queue(repo, 1, at=now - timedelta(days=40))  # unsent: kept
    out = ut.run_daily(now=now)
    assert out["pruned"] == 1
    assert {e["id"] for e in _events(repo)} >= {recent}
    assert old not in {e["id"] for e in _events(repo)}


def test_daily_skips_while_disabled(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["enabled"] = False
    assert ut.run_daily() == {"status": "skipped", "reason": "disabled"}
