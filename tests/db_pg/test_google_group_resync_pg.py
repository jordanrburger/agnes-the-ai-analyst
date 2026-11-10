"""Freshness-based Google Workspace group resync, on Postgres.

The clock (``google_group_sync_state``) is Postgres-only (A3), so everything
that reads or writes it is tested here; the request-path scheduling (no I/O,
dedupe, skips) and the DuckDB no-op live in ``tests/test_google_group_resync.py``.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

INTERVAL = 15 * 60


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    monkeypatch.setenv("GOOGLE_ADMIN_SDK_MOCK_GROUPS", "")
    monkeypatch.delenv("AGNES_GOOGLE_GROUP_PREFIX", raising=False)
    monkeypatch.delenv("AGNES_GROUP_ADMIN_EMAIL", raising=False)

    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories import use_pg

    assert use_pg(), "fixture failed to select the Postgres backend"

    import app.auth.access as access_mod
    from app.auth import group_resync

    group_resync._reset_for_tests()
    access_mod._google_resync_last.clear()
    yield pg_engine_with_schema
    db_pg.dispose()


@pytest.fixture
def alice(pg_instance):
    from src.repositories import users_repo

    users_repo().create(id="u-alice", email="alice@example.com", name="Alice")
    return {"id": "u-alice", "email": "alice@example.com"}


@pytest.fixture
def google(monkeypatch):
    """Stub the Admin SDK: ``google.groups`` is what it returns, ``google.calls``
    counts Directory calls, ``google.fail`` makes it fail soft (empty list)."""
    import app.auth.group_sync as gs

    class _Google:
        def __init__(self) -> None:
            self.groups: list[str] = []
            self.calls = 0
            self.fail = False

    g = _Google()

    def fetch(email):
        g.calls += 1
        return [] if g.fail else list(g.groups)

    monkeypatch.setattr(gs, "fetch_user_groups", fetch)
    return g


def _synced(user_id: str) -> set[str]:
    from src.repositories import user_group_members_repo

    return {
        r["name"]
        for r in user_group_members_repo().list_groups_with_meta_for_user(user_id)
        if r["source"] == "google_sync"
    }


def _age_clock(engine, user_id: str, seconds: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE google_group_sync_state SET attempted_at = current_timestamp - make_interval(secs => :s) "
                "WHERE user_id = :u"
            ),
            {"u": user_id, "s": seconds},
        )


def _state(user_id: str):
    from src.repositories import google_group_sync_state_repo

    return google_group_sync_state_repo().get(user_id)


# --- repository -------------------------------------------------------------


def test_claim_wins_once_per_window(alice, pg_instance):
    from src.repositories import google_group_sync_state_repo

    repo = google_group_sync_state_repo()
    assert repo.claim(alice["id"], INTERVAL) is True
    assert repo.claim(alice["id"], INTERVAL) is False, "a second claim inside the window must lose"
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    assert repo.claim(alice["id"], INTERVAL) is True


def test_record_moves_synced_at_only_when_applied(alice):
    from src.repositories import google_group_sync_state_repo

    repo = google_group_sync_state_repo()
    repo.record(alice["id"], "soft_failed", applied=False)
    row = repo.get(alice["id"])
    assert row["attempted_at"] is not None and row["synced_at"] is None
    assert row["last_outcome"] == "soft_failed"
    repo.record(alice["id"], "applied", applied=True)
    first_synced = repo.get(alice["id"])["synced_at"]
    assert first_synced is not None
    repo.record(alice["id"], "soft_failed", applied=False)
    assert repo.get(alice["id"])["synced_at"] == first_synced, "a failure must not erase the last good sync"


# --- apply_user_groups stamps the clock (OAuth callback / refresh endpoint) --


def test_apply_user_groups_stamps_the_clock(alice, google):
    from app.auth.group_sync import apply_user_groups

    google.groups = ["analysts@example.com"]
    result = apply_user_groups(alice["id"], alice["email"], None)
    assert result.applied
    row = _state(alice["id"])
    assert row["synced_at"] is not None and row["last_outcome"] == "applied"


# --- the background resync ---------------------------------------------------


def test_stale_user_is_resynced_and_a_removal_is_restored(alice, google, pg_instance):
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups
    from src.repositories import user_group_members_repo, user_groups_repo

    google.groups = ["analysts@example.com", "finance@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    assert _synced(alice["id"]) == {"analysts@example.com", "finance@example.com"}

    # Workspace dropped finance; the clock is stale.
    google.groups = ["analysts@example.com"]
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    assert resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness") == "applied"
    assert _synced(alice["id"]) == {"analysts@example.com"}, "a Workspace removal must reach Agnes"

    # And a membership deleted locally comes back from Google.
    gid = user_groups_repo().get_by_name("analysts@example.com")["id"]
    user_group_members_repo().replace_google_sync_groups(alice["id"], [])
    assert _synced(alice["id"]) == set()
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness")
    assert _synced(alice["id"]) == {"analysts@example.com"}
    assert gid


def test_fresh_user_does_not_call_google(alice, google):
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    google.groups = ["analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    calls = google.calls
    assert resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness") == "fresh"
    assert google.calls == calls


def test_admin_sdk_failure_keeps_memberships_and_backs_off(alice, google, pg_instance):
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    google.groups = ["analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    synced_before = _state(alice["id"])["synced_at"]

    google.fail = True
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    assert resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness") == "soft_failed"
    assert _synced(alice["id"]) == {"analysts@example.com"}, "an Admin SDK error must never clear memberships"
    row = _state(alice["id"])
    assert row["synced_at"] == synced_before
    # The failed attempt still counts: no retry storm inside the window.
    calls = google.calls
    assert resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness") == "fresh"
    assert google.calls == calls


def test_non_google_user_is_skipped(alice, google):
    """No sync-state row and no google_sync membership → a password / other-IdP
    account; the background path must not call Google for it."""
    from app.auth.group_resync import resync_user

    assert resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness") == "not_google"
    assert google.calls == 0


def test_service_account_is_skipped(pg_instance, google):
    from app.auth.group_resync import resync_user
    from src.repositories import users_repo

    users_repo().create(id="u-svc", email="svc@example.com", name="svc")
    with pg_instance.begin() as conn:
        conn.execute(sa.text("UPDATE users SET kind = 'service' WHERE id = 'u-svc'"))
    assert resync_user("u-svc", "svc@example.com", min_age_seconds=INTERVAL, trigger="freshness") == "inactive"
    assert google.calls == 0


def test_audit_row_only_when_memberships_change(alice, google, pg_instance):
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    def _audit_rows():
        with pg_instance.connect() as conn:
            return conn.execute(
                sa.text("SELECT params FROM audit_log WHERE action = 'auth.refresh_groups' AND user_id = :u"),
                {"u": alice["id"]},
            ).all()

    google.groups = ["analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)

    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness")
    assert _audit_rows() == [], "a no-op sync must not write an audit row"

    google.groups = ["finance@example.com"]
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness")
    rows = _audit_rows()
    assert len(rows) == 1
    params = rows[0][0]
    assert params["trigger"] == "freshness"
    assert params["added"] == ["finance@example.com"]
    assert params["removed"] == ["analysts@example.com"]


# --- the on-denial self-heal shares the clock --------------------------------


def test_self_heal_skips_google_when_background_just_synced(alice, google):
    import app.auth.access as access_mod
    from app.auth.group_resync import resync_user

    google.groups = ["analysts@example.com"]
    # Seed google origin, then a background sync "just ran".
    from app.auth.group_sync import apply_user_groups

    apply_user_groups(alice["id"], alice["email"], None)
    calls = google.calls
    assert resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness") == "fresh"

    # A denial now: the self-heal must not call Google again, but still asks
    # the caller to re-read groups (the fresh sync may have granted access).
    assert access_mod._maybe_resync_google_groups(alice["id"], alice["email"]) is True
    assert google.calls == calls


def test_self_heal_stamps_the_clock_the_background_reads(alice, google, pg_instance):
    import app.auth.access as access_mod
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    google.groups = ["analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)

    calls = google.calls
    assert access_mod._maybe_resync_google_groups(alice["id"], alice["email"]) is True
    assert google.calls == calls + 1
    # The background path now sees a fresh clock.
    assert resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness") == "fresh"
    assert google.calls == calls + 1


def test_losing_the_last_allowed_group_drops_synced_memberships(alice, google, pg_instance, monkeypatch):
    """Google answers with groups, none under the prefix: the user left every
    allowed group. Sign-in would refuse them; a live session must lose the
    grants too, not keep the last removed group forever."""
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    monkeypatch.setenv("AGNES_GOOGLE_GROUP_PREFIX", "grp_")
    google.groups = ["grp_analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    assert _synced(alice["id"]) == {"grp_analysts@example.com"}

    google.groups = ["all-staff@example.com"]
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    assert resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness") == "denied"
    assert _synced(alice["id"]) == set()
    with pg_instance.connect() as conn:
        params = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'auth.refresh_groups' AND user_id = :u"),
            {"u": alice["id"]},
        ).scalar_one()
    assert params["removed"] == ["grp_analysts@example.com"] and params["denied"] is True


def test_empty_fetch_is_never_treated_as_leaving_every_group(alice, google, pg_instance, monkeypatch):
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    monkeypatch.setenv("AGNES_GOOGLE_GROUP_PREFIX", "grp_")
    google.groups = ["grp_analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    google.groups = []
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    assert resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness") == "soft_failed"
    assert _synced(alice["id"]) == {"grp_analysts@example.com"}


def test_sign_in_during_an_outage_admits_only_a_recent_snapshot(alice, google, pg_instance, monkeypatch):
    from app.auth.group_sync import GroupAnswer, apply_user_groups, sign_in_refusal

    monkeypatch.setenv("AGNES_GOOGLE_GROUP_PREFIX", "grp_")
    google.groups = ["grp_analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    outage = GroupAnswer(None, None)
    assert sign_in_refusal(outage, alice["id"]) is None

    with pg_instance.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE google_group_sync_state SET synced_at = current_timestamp - interval '8 days' WHERE user_id = :u"
            ),
            {"u": alice["id"]},
        )
    assert sign_in_refusal(outage, alice["id"]) == "group_check_unavailable"


def test_background_resync_uses_the_current_email(alice, google, pg_instance, monkeypatch):
    """A task queued before an email change must not fetch the OLD address's groups."""
    import app.auth.group_sync as gs
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    google.groups = ["analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    with pg_instance.begin() as conn:
        conn.execute(sa.text("UPDATE users SET email = 'alice.new@example.com' WHERE id = :u"), {"u": alice["id"]})
    seen: list[str] = []
    monkeypatch.setattr(gs, "fetch_user_groups", lambda email: seen.append(email) or ["analysts@example.com"])
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    resync_user(alice["id"], "alice@example.com", min_age_seconds=INTERVAL, trigger="freshness")
    assert seen == ["alice.new@example.com"]


def test_self_heal_never_syncs_a_non_google_account(alice, google):
    """A password / other-IdP account whose email exists in Workspace must not
    pick up that Workspace user's groups on a denial."""
    import app.auth.access as access_mod

    google.groups = ["admins@example.com"]
    assert access_mod._maybe_resync_google_groups(alice["id"], alice["email"]) is True
    assert google.calls == 0
    assert _synced(alice["id"]) == set()


def test_self_heal_fetches_when_the_recent_attempt_has_not_landed(alice, google, pg_instance):
    """A background attempt claimed the clock but has not applied yet (or
    failed): the denial must not be answered from the old snapshot."""
    import app.auth.access as access_mod
    from app.auth.group_sync import apply_user_groups
    from src.repositories import google_group_sync_state_repo

    google.groups = ["analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)
    # Background task claims (attempted_at = now, synced_at older): in flight.
    assert google_group_sync_state_repo().claim(alice["id"], INTERVAL) is True

    google.groups = ["analysts@example.com", "finance@example.com"]
    calls = google.calls
    assert access_mod._maybe_resync_google_groups(alice["id"], alice["email"]) is True
    assert google.calls == calls + 1
    assert _synced(alice["id"]) == {"analysts@example.com", "finance@example.com"}


def test_deleting_the_user_deletes_the_clock(alice, google, pg_instance):
    from app.auth.group_sync import apply_user_groups

    google.groups = ["analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    assert _state(alice["id"]) is not None
    with pg_instance.begin() as conn:
        conn.execute(sa.text("DELETE FROM user_group_members WHERE user_id = :u"), {"u": alice["id"]})
        conn.execute(sa.text("DELETE FROM users WHERE id = :u"), {"u": alice["id"]})
    assert _state(alice["id"]) is None


def _paused_background_sync(alice, monkeypatch, older: list[str]):
    """Start a background resync whose Admin SDK answer (``older``) is taken
    and then held until ``release`` is set; every other fetch returns
    ``google.groups``. Returns (thread, fetched_event, release_event, out)."""
    import threading

    import app.auth.group_sync as gs
    from app.auth.group_resync import resync_user

    fetched, release, out = threading.Event(), threading.Event(), {}
    real = gs.fetch_user_groups

    def fetch(email):
        if threading.current_thread().name == "bg":
            fetched.set()
            assert release.wait(30)
            return list(older)
        return real(email)

    monkeypatch.setattr(gs, "fetch_user_groups", fetch)
    t = threading.Thread(
        name="bg",
        target=lambda: out.__setitem__(
            "bg", resync_user(alice["id"], alice["email"], min_age_seconds=INTERVAL, trigger="freshness")
        ),
    )
    t.start()
    assert fetched.wait(30)
    return t, release, out


def test_an_older_background_fetch_cannot_overwrite_a_newer_self_heal(alice, google, pg_instance, monkeypatch):
    """The background sync fetched BEFORE a Workspace grant and is still on
    the wire; a self-heal on a denial fetches AFTER it and writes. When the
    background task finally writes, its older snapshot is refused — last
    FETCH wins, not last write — so the grant is not undone. Nothing is held
    across the Admin SDK call: the self-heal never waits for the other sync."""
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    google.groups = ["analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)

    bg, release, out = _paused_background_sync(alice, monkeypatch, older=["analysts@example.com"])
    google.groups = ["analysts@example.com", "finance@example.com"]  # the grant lands in Workspace
    assert resync_user(alice["id"], alice["email"], min_age_seconds=60, trigger="self_heal") == "applied"
    assert _synced(alice["id"]) == {"analysts@example.com", "finance@example.com"}
    clock_after_winner = _state(alice["id"])["attempted_at"]

    release.set()
    bg.join(60)
    assert out == {"bg": "superseded"}
    assert _synced(alice["id"]) == {"analysts@example.com", "finance@example.com"}
    # The losing fetch must not restart the 15-min window from its own finish.
    assert _state(alice["id"])["attempted_at"] == clock_after_winner


def test_an_older_background_fetch_cannot_restore_access_a_sign_in_removed(alice, google, pg_instance, monkeypatch):
    """Sign-in and ``POST /auth/refresh-groups`` write through the same
    ordered path: a background snapshot fetched before a Workspace removal
    cannot bring the removed group back after a newer sign-in applied."""
    from app.auth.group_sync import apply_user_groups

    google.groups = ["analysts@example.com", "finance@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)
    _age_clock(pg_instance, alice["id"], INTERVAL + 5)

    bg, release, out = _paused_background_sync(
        alice, monkeypatch, older=["analysts@example.com", "finance@example.com"]
    )
    google.groups = ["analysts@example.com"]  # finance removed in Workspace
    assert apply_user_groups(alice["id"], alice["email"], None).applied  # e.g. the OAuth callback
    assert _synced(alice["id"]) == {"analysts@example.com"}

    release.set()
    bg.join(60)
    assert out == {"bg": "superseded"}
    assert _synced(alice["id"]) == {"analysts@example.com"}, "revoked access must not come back"


def test_an_explicit_refresh_is_not_google_provenance(alice, google):
    """A non-Google account that calls POST /auth/refresh-groups gets a
    sync-state row. That row alone must not enrol it in automatic syncing;
    only a Google sign-in (or an existing google_sync membership) does."""
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    google.fail = True  # the refresh endpoint's call soft-fails: row, no memberships
    apply_user_groups(alice["id"], alice["email"], None)
    assert _state(alice["id"]) is not None and _state(alice["id"])["google_sign_in"] is False
    google.fail = False
    calls = google.calls
    assert resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness") == "not_google"
    assert google.calls == calls


def test_a_google_sign_in_is_provenance_even_without_groups(alice, google):
    from app.auth.group_resync import resync_user
    from app.auth.group_sync import apply_user_groups

    google.fail = True
    apply_user_groups(alice["id"], alice["email"], None, google_sign_in=True)
    assert _state(alice["id"])["google_sign_in"] is True
    google.fail = False
    google.groups = ["analysts@example.com"]
    assert resync_user(alice["id"], alice["email"], min_age_seconds=0, trigger="freshness") == "applied"
    # A later refresh-endpoint call never turns the flag back off.
    apply_user_groups(alice["id"], alice["email"], None)
    assert _state(alice["id"])["google_sign_in"] is True


def test_no_database_clock_means_no_write(alice, google, monkeypatch):
    """On Postgres an unordered write could let an older snapshot win, so a
    failed clock read skips the sync (fail soft) instead of writing blind."""
    from app.auth.group_sync import apply_user_groups
    from src.repositories.google_group_sync_state_pg import GoogleGroupSyncStatePgRepository

    google.groups = ["analysts@example.com"]
    apply_user_groups(alice["id"], alice["email"], None)

    def broken(self):
        raise RuntimeError("connection reset")

    monkeypatch.setattr(GoogleGroupSyncStatePgRepository, "db_now", broken)
    google.groups = ["finance@example.com"]
    calls = google.calls
    result = apply_user_groups(alice["id"], alice["email"], None)
    assert result.soft_failed and not result.applied
    assert google.calls == calls, "no Admin SDK call without an ordering clock"
    assert _synced(alice["id"]) == {"analysts@example.com"}
