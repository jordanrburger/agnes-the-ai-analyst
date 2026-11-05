"""Artifact visits on Postgres: the report, close and webhook state machine.

Exceptions used: a security property (forged numbers, replay, reopening a closed
visit) and concurrency or atomicity logic that running the product does not
exercise (two closers, a crash between enqueue and clear).
"""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa

from src.artifacts import engagement
from tests.db_pg import test_artifacts_readership_webhooks_service_pg as _svc

OWNER = _svc.OWNER
service = _svc.service
artifact = _svc.artifact

SLACK = 2


class _Jobs:
    def __init__(self) -> None:
        self.enqueued: list[tuple[dict, str | None]] = []
        self.fail = False

    def enqueue(self, kind: str, payload: dict, *, idempotency_key: str | None = None, **_: object) -> dict:
        if kind == "artifact-webhook-deliver":
            if self.fail:
                raise RuntimeError("queue down")
            self.enqueued.append((payload, idempotency_key))
        return {}


@pytest.fixture
def visits(pg_engine, service, monkeypatch):
    from src.repositories.artifact_visits_pg import ArtifactVisitsPgRepository

    repo = ArtifactVisitsPgRepository(pg_engine)
    monkeypatch.setattr("src.repositories.artifact_visits_repo", lambda: repo)
    monkeypatch.setattr(type(service), "_webhook_url_validator", staticmethod(lambda: lambda url: "203.0.113.1"))
    return repo


@pytest.fixture
def jobs(monkeypatch):
    fake = _Jobs()
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: fake)
    return fake


def _report(
    repo,
    artifact_id,
    visit_id=None,
    *,
    seq=1,
    active=5,
    scroll=20,
    mode="document",
    interacted=True,
    cap=500,
    loaded_ago=0,
):
    visit_id = visit_id or str(uuid.uuid4())
    changed = repo.report(
        visit_id=visit_id,
        artifact_id=artifact_id,
        page_id=None,
        version_number=1,
        utm={"utm_content": "acme-jana"},
        started_epoch=int(time.time()) - loaded_ago,
        seq=seq,
        active_seconds=active,
        scroll_pct=scroll,
        scroll_mode=mode,
        interacted=interacted,
        max_new_per_hour=cap,
    )
    return visit_id, changed


def _row(engine, visit_id):
    with engine.connect() as conn:
        row = (
            conn.execute(sa.text("SELECT * FROM artifact_visits WHERE id = CAST(:id AS UUID)"), {"id": visit_id})
            .mappings()
            .one()
        )
    return dict(row)


def _age(engine, visit_id, seconds):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_visits SET started_at = started_at - make_interval(secs => :s), "
                "last_report_at = last_report_at - make_interval(secs => :s) WHERE id = CAST(:id AS UUID)"
            ),
            {"s": seconds, "id": visit_id},
        )


def _close(repo, *, close_minutes=15):
    return repo.close_idle(close_minutes=close_minutes, min_active_seconds=10)


def _enable(service, artifact):
    service.update_settings(actor={"id": OWNER}, artifact_id=artifact["id"], readership_enabled=True)


def _hook(service, artifact, events):
    return service.create_webhook(
        actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/hook", events=events
    )


def _closed_visit(visits, engine, artifact, *, active=30, interacted=True):
    visit_id, _ = _report(visits, artifact["id"], active=5, interacted=interacted)
    _age(engine, visit_id, 3600)
    _report(visits, artifact["id"], visit_id, seq=2, active=active, interacted=interacted)
    _age(engine, visit_id, 3600)
    assert _close(visits) == 1
    return visit_id


def test_a_replayed_or_stale_report_changes_nothing_and_holds_nothing_open(visits, pg_engine, artifact):
    visit_id, created = _report(visits, artifact["id"], seq=5, active=5)
    assert created is True
    _age(pg_engine, visit_id, 60)
    before = _row(pg_engine, visit_id)

    for seq in (5, 4):
        assert _report(visits, artifact["id"], visit_id, seq=seq, active=40, scroll=90)[1] is False

    assert _row(pg_engine, visit_id) == before


def test_a_final_report_right_after_another_is_kept(visits, pg_engine, artifact):
    visit_id, _ = _report(visits, artifact["id"], seq=1, scroll=20)
    assert _report(visits, artifact["id"], visit_id, seq=2, scroll=60)[1] is True
    assert _row(pg_engine, visit_id)["scroll_max_pct"] == 60


def test_forged_active_time_is_clamped_to_server_elapsed_time(visits, pg_engine, artifact):
    visit_id, _ = _report(visits, artifact["id"], active=100000)
    assert _row(pg_engine, visit_id)["active_seconds"] <= SLACK + 2 < 10

    _age(pg_engine, visit_id, 30)
    _report(visits, artifact["id"], visit_id, seq=2, active=100000)
    assert SLACK + 30 <= _row(pg_engine, visit_id)["active_seconds"] <= SLACK + 32


def test_a_late_first_report_is_bounded_from_the_load(visits, pg_engine, artifact):
    visit_id, _ = _report(visits, artifact["id"], active=29, loaded_ago=30)

    row = _row(pg_engine, visit_id)

    assert row["active_seconds"] == 29
    assert row["last_report_at"] > row["started_at"]
    forged, _ = _report(visits, artifact["id"], active=100000, loaded_ago=30)
    assert SLACK + 30 <= _row(pg_engine, forged)["active_seconds"] <= SLACK + 32


def test_scroll_never_falls_and_interaction_is_sticky(visits, pg_engine, artifact):
    visit_id, _ = _report(visits, artifact["id"], scroll=70, interacted=True)
    _age(pg_engine, visit_id, 10)
    _report(visits, artifact["id"], visit_id, seq=2, scroll=30, interacted=False)
    row = _row(pg_engine, visit_id)
    assert (row["scroll_max_pct"], row["interacted"]) == (70, True)

    _age(pg_engine, visit_id, 10)
    _report(visits, artifact["id"], visit_id, seq=3, scroll=None, mode="none")
    row = _row(pg_engine, visit_id)
    assert (row["scroll_max_pct"], row["scroll_mode"]) == (70, "document")


def test_a_report_after_close_changes_nothing_and_recreates_no_row(visits, pg_engine, artifact):
    visit_id = _closed_visit(visits, pg_engine, artifact)
    before = _row(pg_engine, visit_id)

    assert _report(visits, artifact["id"], visit_id, seq=99, active=999)[1] is False

    assert _row(pg_engine, visit_id) == before
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM artifact_visits")).scalar() == 1


def test_a_report_never_reaches_another_artifacts_visit(visits, pg_engine, service, artifact):
    other = service.create(
        actor={"id": OWNER},
        title="Other",
        content={"markdown": "# Other\n"},
        visibility="instance",
        instance_audience="everyone",
        comments_open=False,
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )
    visit_id, _ = _report(visits, artifact["id"])
    _age(pg_engine, visit_id, 60)
    before = _row(pg_engine, visit_id)

    assert _report(visits, other["id"], visit_id, seq=2, active=9)[1] is False

    assert _row(pg_engine, visit_id) == before


def test_new_visits_stop_at_the_hourly_cap_while_admitted_ones_keep_reporting(visits, pg_engine, artifact):
    visit_id, _ = _report(visits, artifact["id"], cap=1)
    assert _report(visits, artifact["id"], cap=1)[1] is False

    assert _report(visits, artifact["id"], visit_id, seq=2, cap=1)[1] is True


def test_the_hourly_cap_holds_under_concurrent_first_reports(visits, pg_engine, artifact):
    workers = 8
    barrier = threading.Barrier(workers)

    def first_report(_):
        barrier.wait()
        return _report(visits, artifact["id"], cap=1)[1]

    with ThreadPoolExecutor(workers) as pool:
        admitted = list(pool.map(first_report, range(workers)))

    assert sum(admitted) == 1


def test_two_closers_never_take_the_same_row(visits, pg_engine, artifact):
    visit_id, _ = _report(visits, artifact["id"])
    _age(pg_engine, visit_id, 3600)

    with pg_engine.connect() as holder:
        transaction = holder.begin()
        holder.execute(
            sa.text("SELECT 1 FROM artifact_visits WHERE id = CAST(:id AS UUID) FOR UPDATE"), {"id": visit_id}
        )
        assert _close(visits) == 0
        transaction.rollback()

    assert _close(visits) == 1
    assert _close(visits) == 0


def test_a_scanner_with_no_input_is_hidden_and_sends_no_webhook(visits, pg_engine, service, artifact, jobs):
    _enable(service, artifact)
    _hook(service, artifact, ["engagement"])
    visit_id = _closed_visit(visits, pg_engine, artifact, interacted=False)

    assert _row(pg_engine, visit_id)["webhook_pending"] is False
    assert engagement.run_close_tick(service) == {"closed": 0, "dispatched": 0}
    assert jobs.enqueued == []
    assert visits.list(artifact["id"])["total"] == 0
    assert visits.list(artifact["id"], include_uninteracted=True)["total"] == 1


def test_a_short_visit_with_input_sends_no_webhook(visits, pg_engine, artifact):
    visit_id = _closed_visit(visits, pg_engine, artifact, active=9)
    assert _row(pg_engine, visit_id)["webhook_pending"] is False


def test_a_closed_visit_reaches_only_a_webhook_subscribed_to_engagement(visits, pg_engine, service, artifact, jobs):
    _enable(service, artifact)
    subscribed = _hook(service, artifact, ["engagement"])
    _hook(service, artifact, ["read", "version", "comment"])
    visit_id = _closed_visit(visits, pg_engine, artifact)

    assert engagement.run_close_tick(service)["dispatched"] == 1

    assert [payload for payload, _key in jobs.enqueued] == [
        {"webhook_id": subscribed["id"], "engagement_visit_id": visit_id, "artifact_id": artifact["id"]}
    ]
    assert _row(pg_engine, visit_id)["webhook_pending"] is False


def test_a_delivery_body_comes_from_the_frozen_row_and_repeats_exactly(
    visits, pg_engine, service, artifact, monkeypatch
):
    _enable(service, artifact)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: service.repo)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: service.config)
    visit_id = _closed_visit(visits, pg_engine, artifact)

    first = engagement.delivery_body(visit_id, artifact["id"])
    second = engagement.delivery_body(visit_id, artifact["id"])

    assert first == second
    row = _row(pg_engine, visit_id)
    assert first["kinds"] == ["engagement"] and first["event_id"] == f"evt_{visit_id}"
    assert first["ts"] == row["closed_at"].isoformat()
    assert first["engagement"]["utm"] == {"content": "acme-jana"}
    assert first["engagement"]["active_seconds"] == row["active_seconds"]


def test_a_queued_delivery_is_dropped_when_it_lost_its_reason(visits, pg_engine, service, artifact, monkeypatch):
    _enable(service, artifact)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: service.repo)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: service.config)
    visit_id = _closed_visit(visits, pg_engine, artifact)
    open_visit, _ = _report(visits, artifact["id"])

    assert engagement.delivery_body(open_visit, artifact["id"]) is None
    assert engagement.delivery_body(str(uuid.uuid4()), artifact["id"]) is None
    assert engagement.delivery_body(visit_id, "another-artifact") is None
    service.update_settings(actor={"id": OWNER}, artifact_id=artifact["id"], readership_enabled=False)
    assert engagement.delivery_body(visit_id, artifact["id"]) is None


def test_a_webhook_created_with_the_default_events_is_not_subscribed(visits, service, artifact):
    assert "engagement" not in service.create_webhook(
        actor={"id": OWNER}, artifact_id=artifact["id"], url="https://example.com/hook", events=None
    ).get("events")


def test_a_crash_between_enqueue_and_clear_repeats_the_same_event(
    visits, pg_engine, service, artifact, jobs, monkeypatch
):
    _enable(service, artifact)
    _hook(service, artifact, ["engagement"])
    visit_id = _closed_visit(visits, pg_engine, artifact)
    original = visits.clear_webhook_pending

    def _crash(_visit_id):
        raise RuntimeError("worker died")

    monkeypatch.setattr(visits, "clear_webhook_pending", _crash)
    assert engagement.run_close_tick(service)["dispatched"] == 0
    assert _row(pg_engine, visit_id)["webhook_pending"] is True

    monkeypatch.setattr(visits, "clear_webhook_pending", original)
    assert engagement.run_close_tick(service)["dispatched"] == 1
    first, second = [key for _payload, key in jobs.enqueued]
    assert first == second
    assert jobs.enqueued[0][0]["engagement_visit_id"] == visit_id
    assert _row(pg_engine, visit_id)["webhook_pending"] is False


def test_a_queue_failure_leaves_the_webhook_pending(visits, pg_engine, service, artifact, jobs):
    _enable(service, artifact)
    _hook(service, artifact, ["engagement"])
    visit_id = _closed_visit(visits, pg_engine, artifact)

    jobs.fail = True
    assert engagement.run_close_tick(service)["dispatched"] == 0
    assert _row(pg_engine, visit_id)["webhook_pending"] is True


@pytest.mark.parametrize(
    "change", ["UPDATE artifacts SET readership_enabled = false", "UPDATE artifacts SET status = 'trashed'"]
)
def test_readership_off_or_trash_at_send_time_cancels_the_webhook(visits, pg_engine, service, artifact, jobs, change):
    _enable(service, artifact)
    _hook(service, artifact, ["engagement"])
    visit_id = _closed_visit(visits, pg_engine, artifact)
    with pg_engine.begin() as conn:
        conn.execute(sa.text(change + " WHERE id = :id"), {"id": artifact["id"]})

    engagement.run_close_tick(service)

    assert jobs.enqueued == []
    assert _row(pg_engine, visit_id)["webhook_pending"] is False


def test_pruning_removes_old_and_stranded_visits_in_batches_and_keeps_recent_ones(visits, pg_engine, artifact):
    for _ in range(3):
        _closed_visit(visits, pg_engine, artifact)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifact_visits SET closed_at = closed_at - interval '400 days'"))
    stranded, _ = _report(visits, artifact["id"])
    _age(pg_engine, stranded, 400 * 86400)
    open_visit, _ = _report(visits, artifact["id"])

    assert visits.prune_older_than(365, batch=2) == 4

    assert visits.list(artifact["id"], include_uninteracted=True)["rows"][0]["id"] == open_visit


def test_the_list_pages_newest_first_and_names_the_page(visits, pg_engine, service, artifact):
    first, _ = _report(visits, artifact["id"])
    _age(pg_engine, first, 60)
    second, _ = _report(visits, artifact["id"])

    page = service.list_visits(artifact["id"], limit=1, offset=1)

    assert page["total"] == 2 and page["limit"] == 1
    assert [row["id"] for row in page["visits"]] == [first]
    assert page["visits"][0]["utm"] == {"content": "acme-jana"}
    assert service.list_visits(artifact["id"], limit=1)["visits"][0]["id"] == second


def _admit_named(repo, artifact_id, *, user_id=OWNER):
    visit_id = str(uuid.uuid4())
    admitted = repo.admit_named(
        visit_id=visit_id,
        artifact_id=artifact_id,
        user_id=user_id,
        reader_binding={"sb": "cookie", "rsid": "sess-1"},
        page_id=None,
        version_number=1,
        utm={"utm_content": "acme-jana"},
    )
    assert admitted is True
    return visit_id


def test_a_named_visit_is_admitted_at_seq_zero_with_its_reader_and_binding(visits, pg_engine, artifact):
    visit_id = _admit_named(visits, artifact["id"])

    row = _row(pg_engine, visit_id)

    assert (row["seq"], row["user_id"], row["interacted"]) == (0, OWNER, False)
    assert row["reader_binding"] == {"sb": "cookie", "rsid": "sess-1"}
    assert visits.open_named(visit_id)["user_id"] == OWNER


def test_named_visits_are_not_capped_and_do_not_use_up_the_anonymous_cap(visits, pg_engine, artifact):
    for _ in range(3):
        _admit_named(visits, artifact["id"])

    assert _report(visits, artifact["id"], cap=1)[1] is True
    assert _report(visits, artifact["id"], cap=1)[1] is False


def test_a_named_report_never_inserts_a_missing_row(visits, pg_engine, artifact):
    visit_id = str(uuid.uuid4())

    changed = visits.report(
        visit_id=visit_id,
        artifact_id=artifact["id"],
        page_id=None,
        version_number=1,
        utm={},
        started_epoch=int(time.time()),
        seq=1,
        active_seconds=5,
        scroll_pct=None,
        scroll_mode="none",
        interacted=True,
        max_new_per_hour=500,
        insert=False,
    )

    assert changed is False
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM artifact_visits")).scalar() == 0


def test_closing_a_named_visit_drops_its_binding_and_a_later_report_is_refused(visits, pg_engine, artifact):
    visit_id = _admit_named(visits, artifact["id"])
    assert visits.report(
        visit_id=visit_id,
        artifact_id=artifact["id"],
        page_id=None,
        version_number=1,
        utm={},
        started_epoch=int(time.time()),
        seq=1,
        active_seconds=5,
        scroll_pct=None,
        scroll_mode="none",
        interacted=True,
        max_new_per_hour=500,
        insert=False,
    )
    _age(pg_engine, visit_id, 3600)
    assert _close(visits) == 1

    row = _row(pg_engine, visit_id)

    assert row["reader_binding"] is None and row["closed_at"] is not None
    assert visits.open_named(visit_id) is None
    assert _report(visits, artifact["id"], visit_id, seq=9, active=99)[1] is False
    assert _row(pg_engine, visit_id)["active_seconds"] == row["active_seconds"]


def test_visit_reads_carry_the_reader_id_and_never_the_binding(visits, pg_engine, artifact):
    visit_id = _admit_named(visits, artifact["id"])

    listed = visits.list(artifact["id"], include_uninteracted=True)["rows"][0]
    fetched = visits.get(visit_id)

    assert listed["user_id"] == OWNER and fetched["user_id"] == OWNER
    assert "reader_binding" not in listed and "reader_binding" not in fetched
    public = engagement.public_visit(listed, {OWNER: {"name": "Owner", "email": "owner@example.com"}})
    assert public["reader"]["name"] == "Owner"
    assert "reader_binding" not in str(public)
