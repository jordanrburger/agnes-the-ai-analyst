from __future__ import annotations

import threading

import pytest
import sqlalchemy as sa

SOURCE = "fake_sync"


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_SUBJECT", raising=False)
    monkeypatch.delenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", raising=False)

    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from app.auth import group_resync

    group_resync._reset_for_tests()
    yield pg_engine_with_schema
    group_resync._reset_for_tests()
    db_pg.dispose()


class _Fake:
    def __init__(self) -> None:
        self.groups: list[str] = []
        self.outcome = "applied"
        self.calls = 0
        self.raises = False
        self.is_configured = True
        self.is_eligible = True

    def spec(self):
        from app.auth.group_resync import SourceSpec
        from src.repositories import group_sync_state_repo, user_group_members_repo, user_groups_repo
        from src.repositories.group_sync_state_pg import BoundGroupSyncState

        def apply(user_id: str, email: str) -> str:
            self.calls += 1
            if self.raises:
                raise RuntimeError("boom")
            repo = group_sync_state_repo()
            ids = [user_groups_repo().ensure(g, description=g, created_by="system:fake")["id"] for g in self.groups]
            repo.apply_snapshot(user_id, SOURCE, ids, repo.db_now(), "system:fake")
            repo.record(user_id, SOURCE, self.outcome, applied=True)
            return self.outcome

        def names(user_id: str) -> set[str]:
            return {
                r["name"]
                for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)
                if r["source"] == SOURCE
            }

        return SourceSpec(
            name=SOURCE,
            label="fake-group",
            configured=lambda: self.is_configured,
            state=lambda: BoundGroupSyncState(group_sync_state_repo(), SOURCE),
            eligible=lambda user_id, state: self.is_eligible,
            ineligible_outcome="not_eligible",
            apply=apply,
            synced_names=names,
            audited_outcomes=frozenset({"applied"}),
            audit_params=lambda trigger, added, removed, outcome: {
                "source": SOURCE,
                "trigger": trigger,
                "added": added,
                "removed": removed,
                "outcome": outcome,
            },
        )


@pytest.fixture
def fake(pg_instance):
    from app.auth import group_resync

    f = _Fake()
    group_resync.register_source(f.spec())
    return f


@pytest.fixture
def alice(pg_instance):
    from src.repositories import users_repo

    users_repo().create(id="u-alice", email="alice@example.com", name="Alice")
    return {"id": "u-alice", "email": "alice@example.com", "kind": "human"}


def _audit(engine) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'auth.refresh_groups' ORDER BY timestamp")
        ).fetchall()
    return [r[0] for r in rows]


def test_a_registered_source_is_refreshed_and_audited(pg_instance, fake, alice):
    from app.auth import group_resync

    fake.groups = ["fake:a"]
    outcome = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=900, trigger="freshness", source=SOURCE
    )
    assert outcome == "applied"
    assert _audit(pg_instance) == [
        {"source": SOURCE, "trigger": "freshness", "added": ["fake:a"], "removed": [], "outcome": "applied"}
    ]


def test_no_audit_row_when_nothing_changed(pg_instance, fake, alice):
    from app.auth import group_resync

    fake.groups = ["fake:a"]
    group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE)
    group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE)
    assert len(_audit(pg_instance)) == 1


def test_second_call_inside_the_window_is_fresh(fake, alice):
    from app.auth import group_resync

    first = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=900, trigger="freshness", source=SOURCE
    )
    second = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=900, trigger="freshness", source=SOURCE
    )
    assert (first, second, fake.calls) == ("applied", "fresh", 1)


def test_ineligible_account_is_not_refreshed(fake, alice):
    from app.auth import group_resync

    fake.is_eligible = False
    outcome = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE
    )
    assert (outcome, fake.calls) == ("not_eligible", 0)


def test_inactive_account_is_not_refreshed(pg_instance, fake, alice):
    from app.auth import group_resync

    with pg_instance.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = 'u-alice'"))
    outcome = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE
    )
    assert (outcome, fake.calls) == ("inactive", 0)


class _RecordingExecutor:
    def __init__(self) -> None:
        self.submitted: list[tuple] = []

    def submit(self, fn, *args):
        self.submitted.append(args)


def test_request_path_schedules_only_configured_sources(monkeypatch, fake, alice):
    from app.auth import group_resync

    executor = _RecordingExecutor()
    monkeypatch.setattr(group_resync, "_get_executor", lambda *_: executor)
    assert group_resync.schedule_if_stale(alice) is True
    assert executor.submitted == [("u-alice", "alice@example.com", SOURCE)]
    assert group_resync.schedule_if_stale(alice) is False

    fake.is_configured = False
    group_resync._reset_for_tests()
    group_resync.register_source(fake.spec())
    assert group_resync.schedule_if_stale(alice) is False


def test_a_failing_source_is_retried_soon_and_does_not_block_others(monkeypatch, fake, alice):
    from app.auth import group_resync

    fake.raises = True
    group_resync._background_resync(alice["id"], alice["email"], SOURCE)
    fake.raises = False
    fake.groups = ["fake:a"]
    outcome = group_resync.resync_user(
        alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE
    )
    assert outcome == "applied"


def test_non_human_and_agent_callers_are_never_scheduled(monkeypatch, fake):
    from app.auth import group_resync

    executor = _RecordingExecutor()
    monkeypatch.setattr(group_resync, "_get_executor", lambda *_: executor)
    assert group_resync.schedule_if_stale({"id": "s1", "email": "svc@example.com", "kind": "service"}) is False
    assert group_resync.schedule_if_stale({"id": "u1", "email": "a@example.com", "token_type": "agent_pat"}) is False
    assert group_resync.schedule_if_stale("not-a-dict") is False
    assert executor.submitted == []


def _state_rows(engine) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text("SELECT user_id, source, last_outcome FROM group_sync_state"))]


def test_an_ineligible_account_is_recorded_for_a_non_google_source(pg_instance, fake, alice):
    from app.auth import group_resync
    from src.repositories import group_sync_state_repo

    fake.is_eligible = False
    group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness", source=SOURCE)
    assert _state_rows(pg_instance) == [("u-alice", SOURCE, "not_eligible")]
    assert group_sync_state_repo().stats(SOURCE)["not_eligible_users"] == 1


def test_a_google_only_instance_writes_nothing_to_the_source_state(pg_instance, alice, monkeypatch):
    from app.auth import group_resync

    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "{}")
    outcome = group_resync.resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness")
    assert outcome == "not_google"
    assert _state_rows(pg_instance) == []


def test_each_source_gets_its_own_pool(fake):
    from app.auth import group_resync

    google = group_resync._get_executor()
    other = group_resync._get_executor(SOURCE)
    assert google is not other
    assert group_resync._get_executor(SOURCE) is other
    names = {
        google.submit(lambda: threading.current_thread().name).result().rsplit("_", 1)[0],
        other.submit(lambda: threading.current_thread().name).result().rsplit("_", 1)[0],
    }
    assert names == {"google-group-resync", "fake-group-resync"}
