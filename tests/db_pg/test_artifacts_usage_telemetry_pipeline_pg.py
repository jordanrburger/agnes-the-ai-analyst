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


def test_read_dedupe_is_per_data_mode(repo, cfg):
    """Devin 4113178567: a data-mode change inside the window must not
    swallow the first open under the new mode — the daily rollup counts
    reads per event-time mode."""
    from src.artifacts import usage_telemetry as ut

    art = _art(repo)
    assert ut.emit(ut.EVENT_READ, art, actor={"id": "u1"}) is not None
    assert ut.emit(ut.EVENT_READ, {**art, "data_mode": "shared"}, actor={"id": "u1"}) is not None
    assert ut.emit(ut.EVENT_READ, {**art, "data_mode": "shared"}, actor={"id": "u1"}) is None
    assert sorted(e["data_mode"] for e in _events(repo)) == ["none", "shared"]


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


def test_flush_partial_success_marks_sent_and_records_rejections(repo, cfg, monkeypatch):
    """OTLP partialSuccess: rejected records must not be retried (spec), so
    the batch is marked sent, but the count accumulates and the collector's
    message is kept as ``last_error`` for /status and the admin card."""
    from src.artifacts import usage_telemetry as ut

    def _partial(payload: dict) -> dict:
        return {
            "status_code": 200,
            "ok": True,
            "error": None,
            "duration_ms": 1,
            "rejected_records": 2,
            "rejection_error": "the collector rejected 2 record(s): bad attr",
        }

    monkeypatch.setattr(f"{UT}.send_batch", _partial)
    now = datetime.now(UTC)
    _queue(repo, 3, at=now - timedelta(minutes=1))
    assert ut.flush(now=now) == {"status": "ok", "sent": 3, "rejected": 2}
    assert all(e["sent_at"] is not None for e in _events(repo))
    _queue(repo, 1, at=now - timedelta(minutes=1))
    ut.flush(now=now)
    state = repo.usage_telemetry_state()
    assert state["rejected_records"] == 4
    assert state["last_error"] == "the collector rejected 2 record(s): bad attr"
    assert state["last_success_at"] is not None and state["paused"] is False
    # A clean batch afterwards clears the error but keeps the cumulative count.
    monkeypatch.setattr(f"{UT}.send_batch", _Sink())
    _queue(repo, 1, at=now - timedelta(minutes=1))
    ut.flush(now=now)
    state = repo.usage_telemetry_state()
    assert state["last_error"] is None and state["rejected_records"] == 4


def test_flush_with_events_off_withholds_queued_live_events_but_sends_daily(repo, cfg, monkeypatch):
    """Turning ``events`` off stops what is ALREADY queued too: a live event
    queued while it was on is taken out of the queue unsent (it stays in the
    outbox, so the daily summary still counts it), while a daily summary
    record is still delivered."""
    from src.artifacts import usage_telemetry as ut

    sink = _Sink()
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    now = datetime.now(UTC)
    yesterday = now - timedelta(days=1)
    live = repo.append_usage_event(
        None,
        event_name=ut.EVENT_READ,
        artifact_id="static1",
        data_mode="none",
        occurred_at=yesterday,
        attributes={"event.name": ut.EVENT_READ, "agnes.read.kind": "anonymous"},
    )
    daily = repo.append_usage_event(
        None,
        event_name=ut.EVENT_DAILY,
        artifact_id="static1",
        data_mode="none",
        occurred_at=now - timedelta(minutes=1),
        attributes={"event.name": ut.EVENT_DAILY},
    )
    cfg["events"] = False
    out = ut.flush(now=now)
    assert out["sent"] == 1 and out["withheld"] == 1
    (payload,) = sink.payloads
    names = [
        a["value"]["stringValue"]
        for r in payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        for a in r["attributes"]
        if a["key"] == "event.name"
    ]
    assert names == [ut.EVENT_DAILY]
    rows = {e["id"]: e for e in _events(repo)}
    assert rows[live]["sent_at"] is not None and rows[live]["last_error"] == ut.WITHHELD
    assert rows[daily]["sent_at"] is not None and rows[daily]["last_error"] is None
    # Still in the outbox, so the daily aggregation counts it.
    (counts,) = [c for c in repo.usage_counts_for_day(yesterday.date()) if c["artifact_id"] == "static1"]
    assert counts["opens"] == 1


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
        # Each tick: one event past the retry window (dropped) plus a fresh
        # one whose send fails -> an exhausted batch.
        _queue(repo, 1, at=now - timedelta(hours=25))
        _queue(repo, 1, at=now + timedelta(seconds=i))
        out = ut.flush(now=now + timedelta(seconds=i))
        assert out["dropped"] == 1 and out["deferred"] == 1
        assert out["paused"] is (i == 4)
    state = repo.usage_telemetry_state()
    assert state["paused"] is True and state["consecutive_exhausted_batches"] == 5
    dropped = [e for e in _events(repo) if e["last_error"] == ut.DROPPED]
    assert len(dropped) == 5 and all(e["sent_at"] is not None for e in dropped)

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
    out = ut.flush(now=now + timedelta(minutes=5))
    assert out["status"] == "ok" and out["sent"] >= 1


def test_a_successful_batch_resets_the_exhausted_count(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    sink = _Sink(ok=False)
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    now = datetime.now(UTC)
    _queue(repo, 1, at=now - timedelta(hours=25))
    _queue(repo, 1, at=now)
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
            attributes={"_user": user, "agnes.read.kind": "user"} if user else {"agnes.read.kind": "anonymous"},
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
    repo.append_usage_event(
        None,
        event_name="agnes.artifact.comment",
        artifact_id="static1",
        data_mode="none",
        occurred_at=day + timedelta(hours=7),
        attributes={"agnes.comment.action": "create"},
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
    assert s["agnes.event.id"] == ut.daily_event_id("static1", day.date(), "none")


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


def test_daily_skips_while_disabled(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["enabled"] = False
    assert ut.run_daily() == {"status": "skipped", "reason": "disabled", "pruned": 0}


def test_daily_still_prunes_while_disabled(repo, cfg):
    """Devin 4113178631: turning telemetry off must not stop the 30-day
    retention prune — it is the only thing that bounds the outbox. Nothing
    else runs: no daily record is queued."""
    from src.artifacts import usage_telemetry as ut

    now = datetime(2026, 9, 26, 0, 15, tzinfo=UTC)
    (old,) = _queue(repo, 1, at=now - timedelta(days=31))
    (young,) = _queue(repo, 1, at=now - timedelta(days=1, hours=1))
    cfg["enabled"] = False
    assert ut.run_daily(now=now) == {"status": "skipped", "reason": "disabled", "pruned": 1}
    events = _events(repo)
    assert {e["id"] for e in events} == {young}
    assert not [e for e in events if e["event_name"] == "agnes.artifact.usage.daily"]


# -- fix round 1 --------------------------------------------------------------


def test_daily_records_do_not_keep_an_idle_artifact_active(repo, cfg):
    """CRITICAL 1: the previous run's daily rows (written "now", i.e. on day
    D+1) must not make an artifact that was idle on D+1 active again."""
    from src.artifacts import usage_telemetry as ut

    day = _fixture_day(repo)
    ut.run_daily(now=day + timedelta(days=1, minutes=15))
    assert set(_daily(repo)) == {"static1", "live1"}
    out = ut.run_daily(now=day + timedelta(days=2, minutes=15))
    assert out["queued"] == 0
    days = [e["attributes"]["agnes.usage.day"] for e in _events(repo) if e["event_name"] == ut.EVENT_DAILY]
    assert sorted(days) == ["2026-09-25", "2026-09-25"]


def test_sharing_or_lifecycle_activity_alone_makes_an_artifact_active(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    day = datetime(2026, 9, 25, tzinfo=UTC)
    repo.append_usage_event(
        None,
        event_name=ut.EVENT_SHARING,
        artifact_id="static1",
        data_mode="none",
        occurred_at=day + timedelta(hours=1),
        attributes={},
    )
    ut.run_daily(now=day + timedelta(days=1, minutes=15))
    assert set(_daily(repo)) == {"static1"}


def test_a_principal_read_is_an_agent_read_with_no_identity(repo, cfg):
    """IMPORTANT 2: an agent/co-session/data-app principal resolves to a
    person, but its read is neither that person nor a unique user."""
    from src.artifacts import usage_telemetry as ut

    cfg["include_identity"] = True
    agent = {"id": "u1", "principal": "agent", "agent_id": "a1"}
    assert ut.emit(ut.EVENT_READ, _art(repo), actor=agent) is not None
    assert ut.emit(ut.EVENT_READ, _art(repo), actor=agent) is None  # still deduped
    (ev,) = _events(repo)
    attrs = ev["attributes"]
    assert attrs["agnes.read.kind"] == "agent"
    assert "_user" not in attrs and not any(k.startswith("user.") for k in attrs)
    (row,) = repo.usage_counts_for_day(ev["occurred_at"].astimezone(UTC).date())
    assert row["unique_users"] == 0 and row["user_emails"] == [] and row["opens"] == 1


def test_is_human():
    from src.artifacts import usage_telemetry as ut

    assert not ut.is_human({"id": "u1", "principal": "agent"})
    assert ut.is_human({"id": "u1"})
    assert not ut.is_human(None)


def test_a_duplicate_read_skips_the_identity_lookup(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    cfg["include_identity"] = True
    lookups: list[str] = []
    monkeypatch.setattr(f"{UT}._lookup_user", lambda uid: lookups.append(uid) or USERS.get(uid))
    ut.emit(ut.EVENT_READ, _art(repo), actor={"id": "u1"})
    ut.emit(ut.EVENT_READ, _art(repo), actor={"id": "u1"})
    ut.emit(ut.EVENT_READ, _art(repo), actor={"id": "u1"})
    assert lookups == ["u1"]
    assert _events(repo)[0]["attributes"]["user.email"] == "ann@example.com"


def test_prune_removes_unsent_rows_older_than_30_days(repo, cfg):
    """IMPORTANT 3: a paused flush must not let the outbox grow forever."""
    from src.artifacts import usage_telemetry as ut

    now = datetime(2026, 9, 26, 0, 15, tzinfo=UTC)
    (old,) = _queue(repo, 1, at=now - timedelta(days=31))
    (young,) = _queue(repo, 1, at=now - timedelta(days=29))
    assert ut.run_daily(now=now)["pruned"] == 1
    ids = {e["id"] for e in _events(repo)}
    assert old not in ids and young in ids


def test_events_past_the_retry_window_are_dropped_before_sending(repo, cfg, monkeypatch):
    """IMPORTANT 3: after a resume, week-old events are not delivered."""
    from src.artifacts import usage_telemetry as ut

    sink = _Sink()
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    now = datetime.now(UTC)
    (stale,) = _queue(repo, 1, at=now - timedelta(days=7))
    (fresh,) = _queue(repo, 1, at=now - timedelta(minutes=5))
    out = ut.flush(now=now)
    assert out == {"status": "ok", "sent": 1, "dropped": 1}
    records = sink.payloads[0]["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
    assert len(records) == 1
    by_id = {e["id"]: e for e in _events(repo)}
    assert by_id[stale]["last_error"] == ut.DROPPED and by_id[stale]["sent_at"] is not None
    assert by_id[fresh]["last_error"] is None and by_id[fresh]["sent_at"] is not None
    assert repo.usage_telemetry_state()["consecutive_exhausted_batches"] == 0


def test_only_stale_events_due_sends_nothing(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    sink = _Sink()
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    now = datetime.now(UTC)
    _queue(repo, 2, at=now - timedelta(days=2))
    assert ut.flush(now=now) == {"status": "ok", "sent": 0, "dropped": 2}
    assert sink.payloads == []


def test_claimed_rows_are_not_handed_to_a_concurrent_flush(repo, cfg):
    """MINOR: a claim pushes next_attempt_at forward, so a second flush
    running meanwhile cannot pick up (and double-send) the same rows."""
    now = datetime.now(UTC)
    _queue(repo, 3, at=now - timedelta(minutes=1))
    first = repo.claim_usage_events(limit=2, now=now, lease_s=300)
    second = repo.claim_usage_events(limit=10, now=now, lease_s=300)
    assert len(first) == 2 and len(second) == 1
    assert not {e["id"] for e in first} & {e["id"] for e in second}
    assert repo.claim_usage_events(limit=10, now=now, lease_s=300) == []
    # The lease lapses: an unfinished claim becomes due again.
    assert len(repo.claim_usage_events(limit=10, now=now + timedelta(seconds=301), lease_s=300)) == 3


# -- review round 1 (PR #2972) --------------------------------------------------


def _sent_keys(sink) -> set[str]:
    return {
        a["key"]
        for p in sink.payloads
        for r in p["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        for a in r["attributes"]
    }


def test_daily_rerun_for_the_same_day_queues_nothing_new(repo, cfg):
    """Devin 4112546188: a re-run for the same day must not append a second
    summary — one record per (artifact, day)."""
    from src.artifacts import usage_telemetry as ut

    day = _fixture_day(repo)
    first = ut.run_daily(now=day + timedelta(days=1, minutes=15))
    again = ut.run_daily(now=day + timedelta(days=1, hours=3))
    assert first["queued"] == 2 and again["queued"] == 0
    daily = [e for e in _events(repo) if e["event_name"] == ut.EVENT_DAILY]
    assert sorted(e["artifact_id"] for e in daily) == ["live1", "static1"]


def test_daily_counts_agent_reads_apart_from_anonymous_ones(repo, cfg):
    """Devin 4112546223: an agent read carries no ``_user`` but is not
    anonymous."""
    from src.artifacts import usage_telemetry as ut

    day = _fixture_day(repo)
    repo.append_usage_event(
        None,
        event_name=ut.EVENT_READ,
        artifact_id="static1",
        data_mode="none",
        occurred_at=day + timedelta(hours=8),
        attributes={"agnes.read.kind": "agent"},
    )
    ut.run_daily(now=day + timedelta(days=1, minutes=15))
    s = _daily(repo)["static1"]
    assert s["agnes.usage.opens"] == 5
    assert s["agnes.usage.anonymous_opens"] == 1
    assert s["agnes.usage.agent_opens"] == 1
    assert _daily(repo)["live1"]["agnes.usage.agent_opens"] == 0


def test_every_failed_tick_counts_toward_the_pause(repo, cfg, monkeypatch):
    """Devin 4112546347: fresh failures (nothing past the retry window) must
    advance the counter too, or a dead receiver is retried forever."""
    from src.artifacts import usage_telemetry as ut

    monkeypatch.setattr(f"{UT}.send_batch", _Sink(ok=False))
    now = datetime.now(UTC)
    for i in range(ut.PAUSE_AFTER_EXHAUSTED):
        _queue(repo, 1, at=now + timedelta(hours=2 * i))
        out = ut.flush(now=now + timedelta(hours=2 * i))
        assert out["status"] == "failed" and out["dropped"] == 0
        assert out["paused"] is (i == ut.PAUSE_AFTER_EXHAUSTED - 1)
    state = repo.usage_telemetry_state()
    assert state["paused"] is True and state["consecutive_exhausted_batches"] == ut.PAUSE_AFTER_EXHAUSTED


def test_a_paused_flush_probes_one_batch_an_hour_and_resumes_on_success(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    sink = _Sink(ok=False)
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    now = datetime.now(UTC)
    repo.set_usage_telemetry_state(paused=True, consecutive_exhausted_batches=ut.PAUSE_AFTER_EXHAUSTED)
    _queue(repo, 1, at=now)
    # Within the hour: nothing is tried.
    assert ut.flush(now=now + timedelta(minutes=30))["reason"] == "paused"
    assert sink.payloads == []
    # An hour on: one probe, which fails and keeps the flush paused.
    out = ut.flush(now=now + timedelta(minutes=61))
    assert out["status"] == "failed" and out["paused"] is True
    assert len(sink.payloads) == 1
    # A second tick right after is not another probe.
    assert ut.flush(now=now + timedelta(minutes=62))["reason"] == "paused"
    assert len(sink.payloads) == 1
    # The next hour's probe succeeds and resumes delivery.
    sink.ok = True
    out = ut.flush(now=now + timedelta(minutes=125))
    assert out["status"] == "ok" and out["sent"] == 1
    state = repo.usage_telemetry_state()
    assert state["paused"] is False and state["consecutive_exhausted_batches"] == 0


def test_a_paused_flush_with_nothing_due_keeps_the_probe(repo, cfg, monkeypatch):
    """Devin 4113178486: an idle paused tick must not burn the hourly probe,
    or the first event queued after it waits up to another hour."""
    from src.artifacts import usage_telemetry as ut

    sink = _Sink(ok=True)
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    now = datetime.now(UTC)
    repo.set_usage_telemetry_state(paused=True, consecutive_exhausted_batches=ut.PAUSE_AFTER_EXHAUSTED)
    # An hour on, nothing is due: skipped, and the probe slot is untouched.
    assert ut.flush(now=now + timedelta(minutes=61))["reason"] == "paused"
    _queue(repo, 1, at=now + timedelta(minutes=61))
    # The next tick still has its probe: the event goes out and delivery resumes.
    out = ut.flush(now=now + timedelta(minutes=62))
    assert out["status"] == "ok" and out["sent"] == 1
    assert repo.usage_telemetry_state()["paused"] is False


def test_identity_turned_off_is_stripped_from_queued_records(repo, cfg, monkeypatch):
    """Devin 4112546563: records queued while identity was on must not leave
    with it once an admin turns it off."""
    from src.artifacts import usage_telemetry as ut

    sink = _Sink()
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    cfg["include_identity"] = True
    ut.emit(ut.EVENT_COMMENT, _art(repo), actor={"id": "u1"}, attributes={"agnes.comment.action": "create"})
    ut.emit(
        ut.EVENT_SHARING,
        _art(repo),
        actor={"id": "u1"},
        attributes={"agnes.sharing.added_user_emails": ["bob@example.com"]},
    )
    day = _fixture_day(repo)
    ut.run_daily(now=day + timedelta(days=1, minutes=15))
    assert any("user.email" in e["attributes"] for e in _events(repo))
    cfg["include_identity"] = False
    while ut.flush(now=datetime.now(UTC)).get("sent"):
        pass
    keys = _sent_keys(sink)
    assert "agnes.artifact.id" in keys
    assert not {k for k in keys if k.startswith("user.")}
    assert "agnes.usage.users" not in keys and "agnes.sharing.added_user_emails" not in keys


def test_identity_still_on_is_kept_at_flush(repo, cfg, monkeypatch):
    from src.artifacts import usage_telemetry as ut

    sink = _Sink()
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    cfg["include_identity"] = True
    ut.emit(ut.EVENT_COMMENT, _art(repo), actor={"id": "u1"})
    ut.flush(now=datetime.now(UTC))
    assert "user.email" in _sent_keys(sink)


# -- Devin review round 2 -----------------------------------------------------


def _outbox(repo, name, pid, mode, at, attrs):
    return repo.append_usage_event(
        None, event_name=name, artifact_id=pid, data_mode=mode, occurred_at=at, attributes=attrs
    )


def test_daily_counts_a_publication_whose_version_was_deleted_since(repo, cfg):
    """Devin 4113011359: versions are counted from the publish events, so a
    version deleted before the daily job still counts for the day it was
    published. Deletes and head moves are not publications."""
    from src.artifacts import usage_telemetry as ut

    day = datetime(2026, 9, 25, tzinfo=UTC)
    at = day + timedelta(hours=10)
    _outbox(repo, ut.EVENT_VERSION, "static1", "none", at, {"agnes.version.action": "publish"})
    _outbox(repo, ut.EVENT_VERSION, "static1", "none", at, {"agnes.version.action": "delete"})
    _outbox(repo, ut.EVENT_VERSION, "static1", "none", at, {"agnes.version.action": "head.pin"})
    _outbox(repo, ut.EVENT_COMMENT, "static1", "none", at, {"agnes.comment.action": "reply"})
    _outbox(repo, ut.EVENT_COMMENT, "static1", "none", at, {"agnes.comment.action": "status.addressed"})
    (row,) = repo.usage_counts_for_day(day.date())
    assert (row["versions"], row["comments"]) == (1, 1)


def test_events_off_still_records_publications_and_new_comments(repo, cfg):
    from src.artifacts import usage_telemetry as ut

    cfg["events"] = False
    assert ut.emit(ut.EVENT_VERSION, _art(repo), attributes={"agnes.version.action": "publish"}) is not None
    assert ut.emit(ut.EVENT_COMMENT, _art(repo), attributes={"agnes.comment.action": "create"}) is not None
    assert ut.emit(ut.EVENT_COMMENT, _art(repo), attributes={"agnes.comment.action": "reply"}) is not None
    assert ut.emit(ut.EVENT_VERSION, _art(repo), attributes={"agnes.version.action": "delete"}) is None
    assert ut.emit(ut.EVENT_COMMENT, _art(repo), attributes={"agnes.comment.action": "status.open"}) is None
    assert repo.due_usage_events(limit=10, now=datetime.now(UTC) + timedelta(minutes=1)) == []


def test_daily_is_one_record_per_event_time_data_mode(repo, cfg):
    """Devin 4113011417: activity is aggregated by the data mode it happened
    under, not the artifact's current one; scope applies per record and the
    event id is per (artifact, day, mode)."""
    from src.artifacts import usage_telemetry as ut

    day = datetime(2026, 9, 25, tzinfo=UTC)
    # static1 is "none" now, but was live ("shared") for part of the day.
    _outbox(repo, ut.EVENT_READ, "static1", "shared", day + timedelta(hours=1), {"agnes.read.kind": "anonymous"})
    _outbox(repo, ut.EVENT_READ, "static1", "shared", day + timedelta(hours=2), {"agnes.read.kind": "anonymous"})
    _outbox(repo, ut.EVENT_READ, "static1", "none", day + timedelta(hours=3), {"agnes.read.kind": "anonymous"})
    cfg["scope"] = "live"
    ut.run_daily(now=day + timedelta(days=1, minutes=15))
    daily = [e["attributes"] for e in _events(repo) if e["event_name"] == ut.EVENT_DAILY]
    assert [(d["agnes.artifact.data_mode"], d["agnes.usage.opens"]) for d in daily] == [("shared", 2)]
    assert daily[0]["agnes.artifact.live_data"] is True
    assert daily[0]["agnes.event.id"] == ut.daily_event_id("static1", day.date(), "shared")
    cfg["scope"] = "all"
    out = ut.run_daily(now=day + timedelta(days=1, minutes=20))
    assert out["queued"] == 1  # the "shared" record is not queued twice
    daily = [e["attributes"] for e in _events(repo) if e["event_name"] == ut.EVENT_DAILY]
    assert sorted((d["agnes.artifact.data_mode"], d["agnes.usage.opens"]) for d in daily) == [
        ("none", 1),
        ("shared", 2),
    ]
    assert ut.daily_event_id("static1", day.date(), "none") != ut.daily_event_id("static1", day.date(), "shared")


def test_a_failed_send_increments_the_counter_atomically(repo, cfg, monkeypatch):
    """Devin 4113011505: two flushes that read the same count must both
    advance it. A stale snapshot of the state (another flush failed after we
    read it) must not overwrite the stored count — the increment happens in
    SQL and the pause decision uses the value it returns."""
    from src.artifacts import usage_telemetry as ut

    monkeypatch.setattr(f"{UT}.send_batch", _Sink(ok=False))
    stale = repo.usage_telemetry_state()  # count 0, as a concurrent flush saw it
    repo.set_usage_telemetry_state(consecutive_exhausted_batches=ut.PAUSE_AFTER_EXHAUSTED - 1)
    monkeypatch.setattr(repo, "usage_telemetry_state", lambda: dict(stale))
    now = datetime.now(UTC)
    _queue(repo, 1, at=now)
    out = ut.flush(now=now)
    assert out["status"] == "failed" and out["paused"] is True
    monkeypatch.undo()
    state = repo.usage_telemetry_state()
    assert state["consecutive_exhausted_batches"] == ut.PAUSE_AFTER_EXHAUSTED and state["paused"] is True


def test_identity_turned_off_between_build_and_send_is_stripped(repo, cfg, monkeypatch):
    """Devin 4113011565: the setting is re-read immediately before the send,
    so an opt-out that lands while the batch is being built still wins."""
    from src.artifacts import usage_telemetry as ut

    sink = _Sink()
    monkeypatch.setattr(f"{UT}.send_batch", sink)
    cfg["include_identity"] = True
    ut.emit(ut.EVENT_COMMENT, _art(repo), actor={"id": "u1"})
    real_build = ut.build_otlp_payload

    def build_then_opt_out(records, resource):
        payload = real_build(records, resource)
        cfg["include_identity"] = False  # the admin saves the opt-out now
        return payload

    monkeypatch.setattr(f"{UT}.build_otlp_payload", build_then_opt_out)
    assert ut.flush(now=datetime.now(UTC))["sent"] == 1
    keys = _sent_keys(sink)
    assert "agnes.artifact.id" in keys
    assert not {k for k in keys if k.startswith("user.")}
