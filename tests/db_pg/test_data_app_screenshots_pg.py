from __future__ import annotations

import threading

import pytest
import sqlalchemy as sa

from src.repositories.artifact_previews_pg import ArtifactPreviewsPgRepository
from src.repositories.data_app_screenshots_pg import DataAppScreenshotsPgRepository

pytestmark = pytest.mark.pg_only

ROUNDS = 20


def _app(engine, app_id: str, *, deployment_id: str = "") -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO data_apps (id, slug, name, owner_user_id, state, deployed_sha) "
                "VALUES (:id, :id, :id, 'owner1', 'running', 'abc')"
            ),
            {"id": app_id},
        )
        if deployment_id:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_deployments (id, app_id, sha, mode, state, finished_at) "
                    "VALUES (:d, :a, 'abc', 'prod', 'succeeded', now())"
                ),
                {"d": deployment_id, "a": app_id},
            )


def _queued_artifact_preview(engine) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('owner1', 'owner@example.com')"))
        conn.execute(
            sa.text("INSERT INTO artifacts (id, share_id, owner_user_id, title) VALUES ('art1', 'sh1', 'owner1', 't')")
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_previews (artifact_id, version_number, status, reason) "
                "VALUES ('art1', 1, 'queued', 'new_version')"
            )
        )


def _claim(repo, barrier, claimed) -> None:
    barrier.wait()
    claimed.append(repo.claim(lease_s=120, max_attempts=3))


def test_two_claims_at_once_never_both_get_a_row(pg_engine_at_head):
    repo = DataAppScreenshotsPgRepository(pg_engine_at_head)
    for round_no in range(ROUNDS):
        with pg_engine_at_head.begin() as conn:
            conn.execute(sa.text("DELETE FROM data_app_screenshots"))
            conn.execute(sa.text("DELETE FROM data_apps"))
        for name in ("a", "b"):
            _app(pg_engine_at_head, f"app_{name}{round_no}")
            assert repo.enqueue(f"app_{name}{round_no}", f"dep_{name}", "deployed", deployed_sha="abc", deadline_s=900)
        barrier = threading.Barrier(2)
        claimed: list[dict | None] = []
        threads = [threading.Thread(target=_claim, args=(repo, barrier, claimed)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert sorted(row is None for row in claimed) == [False, True]


def test_one_job_runs_across_artifact_previews_and_app_screenshots(pg_engine_at_head):
    shots = DataAppScreenshotsPgRepository(pg_engine_at_head)
    previews = ArtifactPreviewsPgRepository(pg_engine_at_head)
    _queued_artifact_preview(pg_engine_at_head)
    _app(pg_engine_at_head, "app_one")
    shots.enqueue("app_one", "dep1", "deployed", deployed_sha="abc", deadline_s=900)

    shot = shots.claim(lease_s=120, max_attempts=3)
    assert shot is not None
    assert previews.claim(lease_s=120, max_attempts=3) is None

    assert shots.close("app_one", "dep1", shot["lease_token"], status="failed", outcome="http_status")
    preview = previews.claim(lease_s=120, max_attempts=3)
    assert preview is not None
    shots.enqueue("app_one", "dep2", "deployed", deployed_sha="abc", deadline_s=900)
    assert shots.claim(lease_s=120, max_attempts=3) is None


def test_a_newer_deployment_supersedes_a_running_job_and_its_lease_stops_holding(pg_engine_at_head):
    repo = DataAppScreenshotsPgRepository(pg_engine_at_head)
    _app(pg_engine_at_head, "app_one")
    repo.enqueue("app_one", "dep1", "deployed", deployed_sha="abc", deadline_s=900)
    running = repo.claim(lease_s=120, max_attempts=3)
    assert running is not None and repo.lease_holds("app_one", "dep1", running["lease_token"])

    assert repo.enqueue("app_one", "dep2", "deployed", deployed_sha="abc", deadline_s=900)

    assert not repo.lease_holds("app_one", "dep1", running["lease_token"])
    with pg_engine_at_head.begin() as conn:
        assert not repo.lock_lease_in(conn, "app_one", "dep1", running["lease_token"])
        assert (
            repo.complete_in(
                conn, "app_one", "dep1", running["lease_token"], cover_key="k", cover_sha256="h", authority={}
            )
            == []
        )
    assert repo.get("app_one", "dep1")["status"] == "superseded"
    assert repo.pictures(["app_one"]).get("app_one") is None


def test_not_ready_release_keeps_attempts_and_the_deadline_ends_the_wait(pg_engine_at_head):
    repo = DataAppScreenshotsPgRepository(pg_engine_at_head)
    _app(pg_engine_at_head, "app_one")
    repo.enqueue("app_one", "dep1", "deployed", deployed_sha="abc", deadline_s=900)
    for _ in range(5):
        row = repo.claim(lease_s=120, max_attempts=3)
        assert row is not None and row["attempts"] == 0
        assert repo.release("app_one", "dep1", row["lease_token"], delay_s=0, refund=False)

    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE data_app_screenshots SET deadline_at = now() - interval '1 second'"))
    assert repo.claim(lease_s=120, max_attempts=3) is None
    assert repo.fail_overdue() == [{"app_id": "app_one", "deployment_id": "dep1", "outcome": "deadline_passed"}]
    assert repo.fail_overdue() == []
    assert repo.get("app_one", "dep1")["outcome"] == "deadline_passed"


def test_a_new_picture_replaces_the_previous_one_only_when_it_is_stored(pg_engine_at_head):
    repo = DataAppScreenshotsPgRepository(pg_engine_at_head)
    _app(pg_engine_at_head, "app_one", deployment_id="dep1")
    repo.enqueue("app_one", "dep1", "deployed", deployed_sha="abc", deadline_s=900)
    first = repo.claim(lease_s=120, max_attempts=3)
    with pg_engine_at_head.begin() as conn:
        assert repo.lock_lease_in(conn, "app_one", "dep1", first["lease_token"])
        assert (
            repo.complete_in(
                conn,
                "app_one",
                "dep1",
                first["lease_token"],
                cover_key="k1",
                cover_sha256="h1",
                authority={"deployed_sha": "abc"},
            )
            == []
        )

    repo.enqueue("app_one", "dep2", "deployed", deployed_sha="abc", deadline_s=900)
    second = repo.claim(lease_s=120, max_attempts=3)
    assert repo.open_attempt("app_one", "dep2", second["lease_token"], max_attempts=3)
    assert repo.retry("app_one", "dep2", second["lease_token"], outcome="blank", delay_s=0, max_attempts=1) == "failed"
    assert repo.pictures(["app_one"]).get("app_one")["cover_key"] == "k1"

    repo.enqueue("app_one", "dep3", "deployed", deployed_sha="abc", deadline_s=900)
    third = repo.claim(lease_s=120, max_attempts=3)
    with pg_engine_at_head.begin() as conn:
        assert repo.lock_lease_in(conn, "app_one", "dep3", third["lease_token"])
        replaced = repo.complete_in(
            conn,
            "app_one",
            "dep3",
            third["lease_token"],
            cover_key="k3",
            cover_sha256="h3",
            authority={"deployed_sha": "abc"},
        )
    assert replaced == ["k1"]
    assert repo.pictures(["app_one"]).get("app_one")["cover_key"] == "k3"
    assert repo.current_deployment("app_one") == "dep1"


def test_a_store_and_an_owner_change_never_overlap(pg_engine_at_head):
    repo = DataAppScreenshotsPgRepository(pg_engine_at_head)
    _app(pg_engine_at_head, "app_one", deployment_id="dep1")
    repo.enqueue("app_one", "dep1", "deployed", deployed_sha="abc", deadline_s=900)
    lease = repo.claim(lease_s=120, max_attempts=3)["lease_token"]
    owner_sql = sa.text("SELECT owner_user_id FROM data_apps WHERE id = 'app_one'")
    transfer_sql = sa.text("UPDATE data_apps SET owner_user_id = :o WHERE id = 'app_one'")
    seen: list[tuple[bool, str]] = []
    locked = threading.Event()

    def store() -> None:
        with pg_engine_at_head.begin() as conn:
            held = repo.lock_lease_in(conn, "app_one", "dep1", lease)
            locked.set()
            with pg_engine_at_head.connect() as other:
                seen.append((held, other.execute(owner_sql).scalar()))

    with pg_engine_at_head.connect() as transfer:
        pending = transfer.begin()
        transfer.execute(transfer_sql, {"o": "owner2"})
        thread = threading.Thread(target=store)
        thread.start()
        assert not locked.wait(0.5)
        pending.commit()
    thread.join(10)
    assert seen == [(True, "owner2")]

    transferred = threading.Event()

    def transfer_later() -> None:
        with pg_engine_at_head.begin() as conn:
            conn.execute(transfer_sql, {"o": "owner3"})
        transferred.set()

    with pg_engine_at_head.begin() as conn:
        assert repo.lock_lease_in(conn, "app_one", "dep1", lease)
        thread = threading.Thread(target=transfer_later)
        thread.start()
        assert not transferred.wait(0.5)
        with pg_engine_at_head.connect() as other:
            assert other.execute(owner_sql).scalar() == "owner2"
    thread.join(10)
    assert transferred.is_set()


def test_one_deployed_code_is_opened_at_most_three_times_across_its_deployments(pg_engine_at_head):
    repo = DataAppScreenshotsPgRepository(pg_engine_at_head)
    _app(pg_engine_at_head, "app_one", deployment_id="depA")
    with pg_engine_at_head.begin() as conn:
        for deployment_id in ("depB", "depC"):
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_deployments (id, app_id, sha, mode, state, finished_at) "
                    "VALUES (:d, 'app_one', 'abc', 'prod', 'succeeded', now())"
                ),
                {"d": deployment_id},
            )
    repo.enqueue("app_one", "depA", "deployed", deployed_sha="abc", deadline_s=900)
    for _ in range(2):
        row = repo.claim(lease_s=120, max_attempts=3)
        assert repo.open_attempt("app_one", "depA", row["lease_token"], max_attempts=3)
        assert repo.retry("app_one", "depA", row["lease_token"], outcome="blank", delay_s=0, max_attempts=3) == "queued"

    assert repo.enqueue("app_one", "depB", "backfill", deployed_sha="abc", deadline_s=900)
    row = repo.claim(lease_s=120, max_attempts=3)
    assert row["deployment_id"] == "depB"
    assert repo.open_attempt("app_one", "depB", row["lease_token"], max_attempts=3)
    assert repo.retry("app_one", "depB", row["lease_token"], outcome="blank", delay_s=0, max_attempts=3) == "failed"

    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("UPDATE data_app_screenshots SET status = 'queued' WHERE deployment_id = 'depB'"))
    assert repo.claim(lease_s=120, max_attempts=3) is None
    assert not repo.enqueue("app_one", "depC", "deployed", deployed_sha="abc", deadline_s=900)


def test_jobs_superseded_after_their_claim_and_before_the_app_opens_spend_nothing(pg_engine_at_head):
    repo = DataAppScreenshotsPgRepository(pg_engine_at_head)
    _app(pg_engine_at_head, "app_one")
    row = None
    for deployment_id in ("depB", "depC", "depD", "depE"):
        assert repo.enqueue("app_one", deployment_id, "deployed", deployed_sha="abc", deadline_s=900)
        row = repo.claim(lease_s=120, max_attempts=3)
        assert row is not None and row["deployment_id"] == deployment_id

    assert repo.open_attempt("app_one", "depE", row["lease_token"], max_attempts=3)
    assert repo.get("app_one", "depE")["attempts"] == 1
    assert [repo.get("app_one", d)["attempts"] for d in ("depB", "depC", "depD")] == [0, 0, 0]


def test_a_pruned_deployment_history_does_not_reset_the_openings_of_a_code(pg_engine_at_head):
    repo = DataAppScreenshotsPgRepository(pg_engine_at_head)
    _app(pg_engine_at_head, "app_one", deployment_id="depA")
    repo.enqueue("app_one", "depA", "deployed", deployed_sha="abc", deadline_s=900)
    outcomes = []
    for _ in range(3):
        row = repo.claim(lease_s=120, max_attempts=3)
        assert repo.open_attempt("app_one", "depA", row["lease_token"], max_attempts=3)
        outcomes.append(repo.retry("app_one", "depA", row["lease_token"], outcome="blank", delay_s=0, max_attempts=3))
    assert outcomes == ["queued", "queued", "failed"]

    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("DELETE FROM data_app_deployments WHERE app_id = 'app_one'"))

    assert not repo.enqueue("app_one", "depB", "backfill", deployed_sha="abc", deadline_s=900)
    assert repo.enqueue("app_one", "depC", "deployed", deployed_sha="def", deadline_s=900)
