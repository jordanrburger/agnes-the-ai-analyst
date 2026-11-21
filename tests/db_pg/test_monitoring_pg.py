from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.repositories.monitoring_pg import MonitoringConflict, MonitoringPgRepository


@pytest.fixture
def repo(pg_engine_at_head):
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, name) VALUES (:id, :email, :name)"),
            [
                {"id": "monitor-owner", "email": "owner@example.com", "name": "Owner"},
                {"id": "monitor-reader", "email": "reader@example.com", "name": "Reader"},
            ],
        )
    return MonitoringPgRepository(pg_engine_at_head)


def _set(repo):
    parent = repo.save_set("monitor-owner", {"name": "Numbers", "scope": "personal"})
    indicator = repo.save_indicator(
        parent["id"], {"name": "Margin", "source": {"kind": "metric", "metric_id": "margin"}}
    )
    return repo.get_set(parent["id"]), indicator


def _publish(repo, parent, indicator, key, *, material=False, status="open", proof=None):
    run = repo.begin_evaluation(parent["id"], parent["config_revision"], idempotency_key=key)
    repo.claim_evaluation(run["id"], key)
    proof = proof or {"digest": "common-evidence"}
    repo.update_evaluation_context(run["id"], key, proof)
    assert repo.publish_evaluation(
        run["id"],
        key,
        parent["config_revision"],
        proof,
        {"observations": [{"indicator_id": indicator["id"], "value": 38.4}]},
        [
            {
                "indicator_id": indicator["id"],
                "status": status,
                "material_change": material,
                "headline": "Margin",
                "explanation": "Changed costs",
                "evidence": ["metric:margin"],
            }
        ],
    )
    return repo.list_findings(parent["id"])[0]


def test_selection_is_personal_and_does_not_change_set(repo):
    parent, indicator = _set(repo)
    repo.select("monitor-owner", set_id=parent["id"])
    repo.select("monitor-owner", set_id=parent["id"])
    repo.select("monitor-reader", indicator_id=indicator["id"])
    assert repo.selection("monitor-owner") == {"set_ids": [parent["id"]], "indicator_ids": []}
    assert repo.selection("monitor-reader") == {"set_ids": [], "indicator_ids": [indicator["id"]]}
    with pytest.raises(ValueError, match="one_selection_target_required"):
        repo.select("monitor-reader", set_id=parent["id"], indicator_id=indicator["id"])
    repo.select("monitor-reader", indicator_id=indicator["id"], selected=False)
    assert repo.selection("monitor-reader") == {"set_ids": [], "indicator_ids": []}
    assert repo.get_set(parent["id"])["config_revision"] == parent["config_revision"]


def test_parallel_admission_and_completed_request_retry_are_idempotent(repo):
    parent, indicator = _set(repo)
    due = datetime(2026, 11, 15, 7, tzinfo=UTC)
    following = due + timedelta(days=1)
    parent = repo.save_set("monitor-owner", {"next_due_at": due}, parent["id"], parent["config_revision"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = list(
            pool.map(
                lambda _: repo.begin_evaluation(
                    parent["id"],
                    parent["config_revision"],
                    idempotency_key="daily:1",
                    expected_due=due,
                    next_due=following,
                ),
                range(2),
            )
        )
    assert rows[0]["id"] == rows[1]["id"]
    assert sorted(row["deduped"] for row in rows) == [False, True]
    assert repo.get_set(parent["id"])["next_due_at"] == following
    with ThreadPoolExecutor(max_workers=2) as pool:
        joined = list(
            pool.map(
                lambda key: repo.begin_evaluation(parent["id"], parent["config_revision"], idempotency_key=key),
                ["manual:B", "manual:C"],
            )
        )
    assert [(row["id"], row["deduped"], row["idempotency_key"]) for row in joined] == [
        (rows[0]["id"], True, "daily:1"),
        (rows[0]["id"], True, "daily:1"),
    ]
    finding = _publish(repo, parent, indicator, "daily:1")
    repeated = repo.begin_evaluation(parent["id"], parent["config_revision"], idempotency_key="daily:1")
    assert repeated["status"] == "succeeded"
    assert repeated["id"] == rows[0]["id"]
    assert repo.list_findings(parent["id"])[0]["id"] == finding["id"]
    for key in ("manual:B", "manual:C"):
        joined_retry = repo.begin_evaluation(parent["id"], parent["config_revision"], idempotency_key=key)
        assert (joined_retry["id"], joined_retry["status"], joined_retry["sequence"], joined_retry["deduped"]) == (
            rows[0]["id"],
            "succeeded",
            1,
            True,
        )


def test_reclaimed_attempt_and_changed_configuration_cannot_publish(repo):
    parent, indicator = _set(repo)
    run = repo.begin_evaluation(parent["id"], parent["config_revision"])
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO jobs (id, kind, status, lease_token, attempts, max_attempts, created_at) "
                "VALUES ('monitor-job', 'monitoring_evaluation', 'running', 'old-worker', 1, 3, now())"
            )
        )
    repo.set_evaluation_job(run["id"], "monitor-job")
    assert repo.claim_evaluation(run["id"], "old-worker", "monitor-job")
    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET lease_token = 'current-worker' WHERE id = 'monitor-job'"))
    assert repo.claim_evaluation(run["id"], "old-worker", "monitor-job") is None
    assert repo.fail_evaluation(run["id"], "old-worker", "stale_worker") is None
    assert repo.claim_evaluation(run["id"], "current-worker", "monitor-job")
    proof = {"digest": "evidence"}
    assert repo.update_evaluation_context(run["id"], "old-worker", proof) is None
    repo.update_evaluation_context(run["id"], "current-worker", proof)
    assert repo.publish_evaluation(run["id"], "old-worker", parent["config_revision"], proof, {}, []) is None
    updated = repo.save_set("monitor-owner", {"name": "New context"}, parent["id"], parent["config_revision"])
    with pytest.raises(MonitoringConflict, match="config_changed"):
        repo.save_indicator(parent["id"], {"name": "Stale"}, indicator["id"], parent["config_revision"])
    assert repo.publish_evaluation(run["id"], "current-worker", parent["config_revision"], proof, {}, []) is None
    assert repo.get_evaluation(run["id"])["status"] == "superseded"
    assert repo.get_set(parent["id"])["current_evaluation_id"] is None
    assert repo.list_findings(parent["id"]) == []
    assert updated["config_revision"] > parent["config_revision"]


def test_exhausted_job_recovery_unblocks_parallel_admission_without_stale_publication(repo):
    from src.repositories.jobs_pg import JobsPgRepository

    parent, indicator = _set(repo)
    previous = _publish(repo, parent, indicator, "previous-good-result")
    evaluation = repo.begin_evaluation(parent["id"], parent["config_revision"], idempotency_key="interrupted")
    jobs = JobsPgRepository(repo.engine)
    job = jobs.enqueue("monitoring-evaluate", {"evaluation_id": evaluation["id"]}, max_attempts=2)
    repo.set_evaluation_job(evaluation["id"], job["id"])
    claims = []
    proof = {"digest": "interrupted-evidence"}
    for worker in ("interrupted-one", "interrupted-two"):
        claim = jobs.claim_next(kinds=["monitoring-evaluate"], worker_id=worker)
        assert claim["id"] == job["id"]
        claims.append(claim)
        assert repo.claim_evaluation(evaluation["id"], claim["lease_token"], job["id"])["status"] == "running"
        repo.update_evaluation_context(evaluation["id"], claim["lease_token"], proof)
        assert repo.reconcile_evaluation_jobs() == 0
        with repo.engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE jobs SET lease_expires_at = now() - interval '1 second' WHERE id = :id"),
                {"id": job["id"]},
            )
    assert jobs.reap_exhausted()[0]["id"] == job["id"]
    assert repo.get_evaluation(evaluation["id"])["status"] == "running"
    assert repo.pending_evaluations() == []
    with ThreadPoolExecutor(max_workers=2) as pool:
        admitted = list(
            pool.map(
                lambda key: repo.begin_evaluation(parent["id"], parent["config_revision"], idempotency_key=key),
                ("replacement-one", "replacement-two"),
            )
        )
    assert admitted[0]["id"] == admitted[1]["id"] != evaluation["id"]
    assert sorted(row["deduped"] for row in admitted) == [False, True]
    failed = repo.begin_evaluation(parent["id"], parent["config_revision"], idempotency_key="interrupted")
    assert failed["id"] == evaluation["id"]
    assert failed["status"] == "failed" and failed["error_code"] == "monitoring_job_exhausted"
    assert failed["finished_at"] is not None
    for claim in claims:
        assert (
            repo.publish_evaluation(evaluation["id"], claim["lease_token"], parent["config_revision"], proof, {}, [])
            is None
        )
    assert repo.get_set(parent["id"])["current_evaluation_id"] == previous["evaluation_id"]
    assert repo.list_findings(parent["id"])[0]["status"] == "open"


def test_terminal_job_recovery_preserves_live_and_unbound_queue_intent(repo):
    from src.repositories.jobs_pg import JobsPgRepository

    jobs = JobsPgRepository(repo.engine)
    pending_parent, _indicator = _set(repo)
    unbound = repo.begin_evaluation(pending_parent["id"], pending_parent["config_revision"])
    assert repo.reconcile_evaluation_jobs() == 0
    assert repo.get_evaluation(unbound["id"])["status"] == "queued"
    for terminal, status, error in (
        ("cancelled", "cancelled", "monitoring_job_cancelled"),
        ("missing", "failed", "monitoring_job_missing"),
        ("done", "failed", "monitoring_job_finished_without_result"),
    ):
        parent, _indicator = _set(repo)
        evaluation = repo.begin_evaluation(parent["id"], parent["config_revision"])
        job = jobs.enqueue("monitoring-evaluate", {"evaluation_id": evaluation["id"]})
        repo.set_evaluation_job(evaluation["id"], job["id"])
        assert repo.reconcile_evaluation_jobs() == 0
        if terminal == "cancelled":
            assert jobs.cancel(job["id"])
        elif terminal == "missing":
            with repo.engine.begin() as conn:
                conn.execute(sa.text("DELETE FROM jobs WHERE id = :id"), {"id": job["id"]})
        else:
            claim = jobs.claim_next(kinds=["monitoring-evaluate"], worker_id="finished-worker")
            assert jobs.complete(job["id"], "finished-worker", claim["lease_token"])
        with ThreadPoolExecutor(max_workers=2) as pool:
            repaired = list(pool.map(lambda _: repo.reconcile_evaluation_jobs(), range(2)))
        assert sorted(repaired) == [0, 1]
        result = repo.get_evaluation(evaluation["id"])
        assert result["status"] == status and result["error_code"] == error
        assert repo.get_evaluation(unbound["id"])["status"] == "queued"


def test_finding_revision_preserves_acknowledgement_and_resurfaces_material_change(repo):
    parent, indicator = _set(repo)
    first = _publish(repo, parent, indicator, "one")
    repo.acknowledge("monitor-owner", first["id"], first["attention_revision"])
    repo.snooze("monitor-reader", first["id"], first["attention_revision"], datetime.now(UTC) + timedelta(days=1))
    assert (
        repo.delivered(
            "monitor-owner",
            "external-client",
            [{"finding_id": first["id"], "attention_revision": first["attention_revision"]}],
        )
        == 1
    )
    second = _publish(repo, parent, indicator, "two")
    assert second["id"] == first["id"]
    assert second["attention_revision"] == first["attention_revision"]
    changed = _publish(repo, parent, indicator, "three", material=True)
    assert changed["attention_revision"] > first["attention_revision"]
    assert repo.finding_state("monitor-owner", first["id"])["acknowledged_revision"] == first["attention_revision"]
    assert repo.finding_state("monitor-reader", first["id"])["acknowledged_revision"] == 0
    with pytest.raises(MonitoringConflict, match="finding_changed"):
        repo.acknowledge("monitor-owner", first["id"], first["attention_revision"])
    failed = repo.begin_evaluation(parent["id"], parent["config_revision"])
    assert repo.latest_evaluation(parent["id"])["id"] == failed["id"]
    assert repo.latest_evaluation(parent["id"])["status"] == "queued"
    repo.claim_evaluation(failed["id"], "failed")
    repo.fail_evaluation(failed["id"], "failed", "source_unavailable")
    assert repo.latest_evaluation(parent["id"])["id"] == failed["id"]
    assert repo.latest_evaluation(parent["id"])["status"] == "failed"
    assert repo.list_findings(parent["id"])[0]["status"] == "open"
    assert repo.get_set(parent["id"])["current_evaluation_id"] == changed["evaluation_id"]
    resolved = _publish(repo, parent, indicator, "resolved", status="resolved")
    reopened = _publish(repo, parent, indicator, "reopened")
    assert reopened["id"] == resolved["id"]
    assert reopened["attention_revision"] > resolved["attention_revision"]


@pytest.fixture
def inbox_world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Monitoring notifications require Postgres.")
    from app.instance_config import reset_cache
    from src.monitoring.authority import provision_default_evaluator
    from src.repositories import metric_repo, monitoring_repo, user_group_members_repo, user_groups_repo, users_repo

    overlay = seeded_app_both["data_dir"] / "state" / "instance.yaml"
    overlay.write_text("features:\n  monitored_indicators: true\n")
    reset_cache()
    owner = users_repo().get_by_email("analyst@test.com")
    users_repo().create(id="notice-reader", email="notice-reader@example.com", name="Reader")
    reader = users_repo().get_by_id("notice-reader")
    group = user_groups_repo().create("Indicator audience")
    for uid in (owner["id"], reader["id"]):
        user_group_members_repo().add_member(uid, group["id"], source="admin")
    provision_default_evaluator(owner["id"])
    metric_repo().create(
        id="notice-metric",
        name="notice-metric",
        display_name="Restricted number",
        category="Test",
        sql="SELECT 38.4 AS value",
        grain="current",
    )
    repo = monitoring_repo()
    parent = repo.save_set(owner["id"], {"name": "Restricted set", "scope": "shared", "group_ids": [group["id"]]})
    indicator = repo.save_indicator(
        parent["id"], {"name": "Restricted metric", "source": {"kind": "metric", "metric_id": "notice-metric"}}
    )
    parent = repo.get_set(parent["id"])
    for uid in (owner["id"], reader["id"]):
        repo.select(uid, set_id=parent["id"])
    yield {"repo": repo, "parent": parent, "indicator": indicator, "owner": owner, "reader": reader, "group": group}
    reset_cache()


@pytest.mark.pg_only
def test_feature_off_sweep_recovers_a_job_failed_before_evaluation_claim(inbox_world):
    from types import SimpleNamespace

    from app.instance_config import reset_cache
    from app.secrets import _state_dir
    from src.monitoring.runtime import run_evaluation, sweep_due
    from src.monitoring.schemas import MonitoringRefused
    from src.repositories import jobs_repo

    repo, parent = inbox_world["repo"], inbox_world["parent"]
    evaluation = repo.begin_evaluation(parent["id"], parent["config_revision"])
    jobs = jobs_repo()
    job = jobs.enqueue("monitoring-evaluate", {"evaluation_id": evaluation["id"]})
    repo.set_evaluation_job(evaluation["id"], job["id"])
    claim = jobs.claim_next(kinds=["monitoring-evaluate"], worker_id="disabled-worker")
    (_state_dir() / "instance.yaml").write_text("features:\n  monitored_indicators: false\n")
    reset_cache()
    with pytest.raises(MonitoringRefused) as stopped:
        run_evaluation(
            {"evaluation_id": evaluation["id"]}, SimpleNamespace(job_id=job["id"], lease_token=claim["lease_token"])
        )
    assert stopped.value.code == "monitored_indicators_disabled"
    assert jobs.fail(job["id"], "disabled-worker", claim["lease_token"], str(stopped.value))
    assert repo.get_evaluation(evaluation["id"])["status"] == "queued"
    assert sweep_due() == {"queued": 0}
    result = repo.get_evaluation(evaluation["id"])
    assert result["status"] == "failed" and result["error_code"] == "monitoring_job_failed"
    assert repo.pending_evaluations() == []
    assert repo.get_set(parent["id"])["current_evaluation_id"] is None


@pytest.mark.pg_only
def test_monitoring_uses_one_inbox_item_with_revision_bound_attention(inbox_world):
    from app.notifications import NEEDS_YOU_KINDS
    from src.monitoring.authority import resolve_authority
    from src.monitoring.notifications import reconcile_all, reconcile_set, reconcile_user
    from src.repositories import monitoring_repo, notifications_inbox_repo

    repo, parent, indicator = (inbox_world[key] for key in ("repo", "parent", "indicator"))
    owner, reader = inbox_world["owner"]["id"], inbox_world["reader"]["id"]
    inbox = notifications_inbox_repo()
    _principal, proof, _agent = resolve_authority(parent)
    finding = _publish(repo, parent, indicator, "notice-one", proof=proof)
    assert reconcile_set(parent["id"]) == 2
    [original] = inbox.list_for_user(owner)
    assert inbox.counts(owner, sorted(NEEDS_YOU_KINDS))["needs_you"] == 1
    inbox.mark_read(owner, original["id"])
    read_at = inbox.list_for_user(owner)[0]["read_at"]
    assert reconcile_all() == 0
    [unchanged] = inbox.list_for_user(owner)
    assert unchanged["id"] == original["id"] and unchanged["read_at"] == read_at
    repo.acknowledge(owner, finding["id"], finding["attention_revision"])
    assert reconcile_user(owner) == 0
    assert reconcile_set(parent["id"]) == 0
    assert inbox.counts(owner, sorted(NEEDS_YOU_KINDS))["needs_you"] == 0
    assert inbox.counts(reader, sorted(NEEDS_YOU_KINDS))["needs_you"] == 1
    repo.snooze(reader, finding["id"], finding["attention_revision"], datetime.now(UTC) + timedelta(days=1))
    assert reconcile_user(reader) == 0
    assert reconcile_all() == 0
    assert inbox.counts(reader, sorted(NEEDS_YOU_KINDS))["needs_you"] == 0
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE monitoring_finding_states SET snoozed_until = now() - interval '1 second' WHERE user_id = :uid"
            ),
            {"uid": reader},
        )
    assert reconcile_all() == 1
    changed = _publish(repo, parent, indicator, "notice-material", material=True, proof=proof)
    assert changed["attention_revision"] > finding["attention_revision"]
    assert reconcile_set(parent["id"]) == 2
    [reopened] = inbox.list_for_user(owner)
    assert reopened["id"] == original["id"] and reopened["read_at"] is None
    assert inbox.counts(owner, sorted(NEEDS_YOU_KINDS))["needs_you"] == 1
    assert inbox.counts(reader, sorted(NEEDS_YOU_KINDS))["needs_you"] == 1
    _publish(repo, parent, indicator, "notice-resolved", status="resolved", proof=proof)
    assert reconcile_set(parent["id"]) == 0
    assert inbox.counts(owner, sorted(NEEDS_YOU_KINDS))["needs_you"] == 0
    assert inbox.counts(reader, sorted(NEEDS_YOU_KINDS))["needs_you"] == 0
    assert monitoring_repo().get_finding(finding["id"])["status"] == "resolved"


@pytest.mark.pg_only
def test_monitoring_inbox_contains_no_assessment_and_revocation_resolves_it(inbox_world):
    import json

    from src.monitoring.authority import resolve_authority
    from src.monitoring.notifications import reconcile_set, reconcile_user
    from src.repositories import notifications_inbox_repo, user_group_members_repo, users_repo

    repo, parent, indicator = (inbox_world[key] for key in ("repo", "parent", "indicator"))
    owner, reader = inbox_world["owner"]["id"], inbox_world["reader"]["id"]
    outsider = users_repo().get_by_email("admin@test.com")["id"]
    repo.select(outsider, set_id=parent["id"])
    _principal, proof, _agent = resolve_authority(parent)
    finding = _publish(repo, parent, indicator, "privacy-one", proof=proof)
    assert reconcile_set(parent["id"]) == 2
    inbox = notifications_inbox_repo()
    assert inbox.list_for_user(outsider) == []
    [notice] = inbox.list_for_user(reader)
    content = json.dumps([notice["title"], notice["body"]])
    for secret in (
        indicator["name"],
        parent["name"],
        finding["headline"],
        finding["explanation"],
        "38.4",
        finding["id"],
    ):
        assert secret not in content
    assert notice["url"] == f"/dashboard?monitoring_finding={finding['id']}"
    repo.select(reader, set_id=parent["id"], selected=False)
    assert reconcile_user(reader) == 0
    assert inbox.list_for_user(reader)[0]["resolved_at"] is not None
    user_group_members_repo().remove_member(owner, inbox_world["group"]["id"], require_source="admin")
    assert reconcile_set(parent["id"]) == 0
    assert inbox.list_for_user(owner)[0]["resolved_at"] is not None
    assert inbox.list_for_user(reader)[0]["resolved_at"] is not None


@pytest.mark.pg_only
def test_indicator_capacity_is_atomic_and_allows_existing_updates_and_home_backfill(inbox_world):
    from src.monitoring.home_pins import home_pin_set_id, sync_existing_home_pins
    from src.monitoring.schemas import MonitoringRefused
    from src.repositories import home_pins_repo

    repo, parent, owner = inbox_world["repo"], inbox_world["parent"], inbox_world["owner"]["id"]
    for number in range(98):
        repo.save_indicator(
            parent["id"], {"name": str(number), "source": {"kind": "metric", "metric_id": "notice-metric"}}
        )
    before = repo.get_set(parent["id"])

    def add(number):
        try:
            return repo.save_indicator(
                parent["id"], {"name": str(number), "source": {"kind": "metric", "metric_id": "notice-metric"}}
            )
        except MonitoringRefused as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(add, [99, 100]))
    accepted = [row for row in results if isinstance(row, dict)]
    refused = [row for row in results if isinstance(row, MonitoringRefused)]
    assert len(accepted) == len(refused) == 1
    assert (refused[0].code, refused[0].status) == ("monitoring_indicator_limit", 409)
    assert len(repo.list_indicators(parent["id"])) == 100
    assert repo.get_set(parent["id"])["config_revision"] == before["config_revision"] + 1
    edited = repo.save_indicator(parent["id"], {"name": "Renamed"}, indicator_id=accepted[0]["id"])
    assert (edited["id"], edited["name"], edited["config_revision"]) == (accepted[0]["id"], "Renamed", 2)
    assert len(repo.list_indicators(parent["id"])) == 100
    for number in range(8):
        home_pins_repo().add(owner, "", f"metric-{number}", kind="metric", limit=8)
    assert sync_existing_home_pins(owner)["added"] == 8
    assert len(repo.list_indicators(home_pin_set_id(owner))) == 8


def test_home_pins_sync_all_kinds_idempotently_without_overwriting_settings(inbox_world):
    from src.monitoring.authority import may_read_set
    from src.monitoring.home_pins import home_pin_set_id, sync_existing_home_pins
    from src.repositories import home_pins_repo

    repo = inbox_world["repo"]
    owner, reader = inbox_world["owner"], inbox_world["reader"]
    pins = home_pins_repo()
    metric, _ = pins.add(owner["id"], "", "gone-metric", limit=8, kind="metric")
    artifact, _ = pins.add(owner["id"], "gone-artifact", "value", limit=8, kind="artifact")
    usage, _ = pins.add(owner["id"], "", "my_questions", limit=8, kind="usage")
    pins.add(reader["id"], "", "my_agent_runs", limit=8, kind="usage")
    result = sync_existing_home_pins(owner["id"])
    assert result["added"] == 3 and result["pins"] == 3 and result["failed"] == 0
    parent = repo.get_set(home_pin_set_id(owner["id"]))
    assert parent["scope"] == "personal" and parent["owner_user_id"] == owner["id"]
    assert parent["next_due_at"] is not None
    assert not may_read_set(parent, reader)
    assert repo.get_set(home_pin_set_id(reader["id"])) is None
    sources = {row["source"]["_home_pin_id"]: row["source"] for row in repo.list_indicators(parent["id"])}
    assert sources == {
        metric["id"]: {"kind": "metric", "metric_id": "gone-metric", "_home_pin_id": metric["id"]},
        artifact["id"]: {
            "kind": "artifact",
            "artifact_id": "gone-artifact",
            "query_name": "value",
            "_home_pin_id": artifact["id"],
        },
        usage["id"]: {"kind": "usage", "key": "my_questions", "_home_pin_id": usage["id"]},
    }
    parent = repo.save_set(
        owner["id"],
        {
            "name": "My review",
            "cadence": {"schedule": "daily 08:00", "timezone": "UTC"},
            "context": {"text": "Review the latest approved plan."},
            "enabled": False,
        },
        parent["id"],
        parent["config_revision"],
    )
    repeated = sync_existing_home_pins(owner["id"])
    assert repeated["added"] == 0 and repeated["updated"] == 0 and repeated["removed"] == 0
    kept = repo.get_set(parent["id"])
    fields = ("name", "cadence", "context", "enabled", "config_revision")
    assert {key: kept[key] for key in fields} == {key: parent[key] for key in fields}
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE home_pins SET query_name = 'changed-metric' WHERE id = :id AND user_id = :uid"),
            {"id": metric["id"], "uid": owner["id"]},
        )
    assert sync_existing_home_pins(owner["id"])["updated"] == 1
    changed = repo.get_set(parent["id"])
    assert changed["config_revision"] > parent["config_revision"] and not changed["enabled"]
    assert {row["source"]["_home_pin_id"] for row in repo.list_indicators(parent["id"])} == set(sources)


@pytest.mark.pg_only
def test_home_pin_removal_is_owned_revision_fenced_and_stops_derived_monitoring(inbox_world):
    from src.monitoring.home_pins import home_pin_set_id, remove_home_pin, remove_home_pins, sync_existing_home_pins
    from src.repositories import home_pins_repo

    repo = inbox_world["repo"]
    owner, reader = inbox_world["owner"]["id"], inbox_world["reader"]["id"]
    pins = home_pins_repo()
    first, _ = pins.add(owner, "", "notice-metric", limit=8, kind="metric")
    second, _ = pins.add(owner, "", "my_questions", limit=8, kind="usage")
    assert sync_existing_home_pins(owner)["added"] == 2
    auto = repo.get_set(home_pin_set_id(owner))
    pending = repo.begin_evaluation(auto["id"], auto["config_revision"])
    manual = repo.save_set(owner, {"name": "Other personal context", "scope": "personal"})
    manual_indicator = repo.save_indicator(
        manual["id"], {"name": "Separate review", "source": {"kind": "metric", "metric_id": "notice-metric"}}
    )
    repo.select(owner, set_id=manual["id"])
    previous_choices = set(repo.selection(owner)["set_ids"])
    assert not remove_home_pin(reader, first["id"])
    with pytest.raises(MonitoringConflict, match="config_changed"):
        remove_home_pin(owner, first["id"], expected_revision=auto["config_revision"] - 1)
    assert {row["id"] for row in pins.list_for_user(owner)} == {first["id"], second["id"]}
    assert remove_home_pin(owner, first["id"], expected_revision=auto["config_revision"])
    assert repo.get_evaluation(pending["id"])["status"] == "superseded"
    assert [row["source"]["_home_pin_id"] for row in repo.list_indicators(auto["id"])] == [second["id"]]
    assert remove_home_pins(owner) == 1
    assert repo.list_indicators(auto["id"]) == []
    assert repo.get_set(auto["id"])["next_due_at"] is None
    assert set(repo.selection(owner)["set_ids"]) == previous_choices - {auto["id"]}
    assert repo.get_indicator(manual_indicator["id"])["set_id"] == manual["id"]
    assert sync_existing_home_pins()["added"] == 0
    fresh, _ = pins.add(owner, "", "notice-metric", limit=8, kind="metric")
    assert sync_existing_home_pins(owner)["added"] == 1
    assert repo.list_indicators(auto["id"])[0]["source"]["_home_pin_id"] == fresh["id"]
    assert auto["id"] in repo.selection(owner)["set_ids"]
    assert repo.get_set(auto["id"])["next_due_at"] is not None


@pytest.mark.pg_only
def test_inbox_names_the_number_only_while_the_reader_may_still_see_it(inbox_world):
    from app.api.notifications_inbox import _item
    from src.monitoring.authority import resolve_authority
    from src.monitoring.notifications import reconcile_set
    from src.repositories import notifications_inbox_repo, user_group_members_repo

    repo, parent, indicator = (inbox_world[key] for key in ("repo", "parent", "indicator"))
    owner, reader = inbox_world["owner"], inbox_world["reader"]
    _principal, proof, _agent = resolve_authority(parent)
    finding = _publish(repo, parent, indicator, "named-one", proof=proof)
    assert reconcile_set(parent["id"]) == 2
    inbox = notifications_inbox_repo()

    shown = _item(inbox.list_for_user(reader["id"])[0], reader["id"], reader)
    assert shown.title == "Restricted metric needs attention"
    assert shown.body.startswith(finding["headline"].rstrip("."))
    assert "· From Restricted set ·" in shown.body
    assert shown.reason == "You pinned or follow this number"

    own = _item(inbox.list_for_user(owner["id"])[0], owner["id"], owner)
    assert own.title == "Restricted metric needs attention"
    assert own.body.endswith("· From Restricted set")

    user_group_members_repo().remove_member(reader["id"], inbox_world["group"]["id"], require_source="admin")
    hidden = _item(inbox.list_for_user(reader["id"])[0], reader["id"], reader)
    assert hidden.title == "A number you follow needs attention"
    assert indicator["name"] not in (hidden.body or "") and finding["headline"] not in (hidden.body or "")
