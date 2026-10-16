from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from connectors.mcp.oauth_client import OAuthTokenError, OAuthTransportError, TokenSet
from src.source_access import credentials
from src.source_access.refusals import SourceAccessRefusal
from tests._wait import wait_until

REPO_ROOT = Path(__file__).resolve().parents[2]
CONN = "bigquery"
INVALID_GRANT = "token refresh failed (HTTP 400): invalid_grant: Token has been expired or revoked."


class FakeGoogle:
    def __init__(self):
        self.calls = 0
        self.lock = threading.Lock()
        self.behaviour = lambda rt: TokenSet(f"new-for-{rt}", None, 3599, None)
        self.delay = 0.0

    def __call__(self, refresh_token):
        with self.lock:
            self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        return self.behaviour(refresh_token)


@pytest.fixture
def env(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", "TWMxHbnAmXbo9lHXNfLC8_ItqIYWatKQ_rOx1Vgg1yA=")
    monkeypatch.setenv("AGNES_COORDINATION_BACKEND", "memory")
    monkeypatch.setenv("SERVER_URL", "https://agnes.example.com")

    with pg_engine_at_head.begin() as conn:
        for uid in ("u1", "u2"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:id, :e, :e)"),
                {"id": uid, "e": f"{uid}@example.com"},
            )

    from app.coordination.factory import reset_coordination_for_tests
    from src.repositories.source_user_credentials_pg import SourceUserCredentialsPgRepository

    reset_coordination_for_tests()
    credentials.reset_for_tests()
    repo = SourceUserCredentialsPgRepository(pg_engine_at_head)
    monkeypatch.setattr(credentials, "_repo", lambda: repo)
    audits: list[dict] = []
    monkeypatch.setattr(credentials, "log_safe", lambda **kw: audits.append(kw))
    google = FakeGoogle()
    monkeypatch.setattr(credentials.google_oauth, "refresh", google)
    monkeypatch.setattr(credentials, "_LEASE_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(credentials, "_lease_wait_budget_s", lambda: 0.2, raising=False)
    yield repo, google, audits
    credentials.reset_for_tests()
    reset_coordination_for_tests()


def _save(repo, uid="u1", *, access="at-1", refresh="rt-1", expires_in=3600):
    repo.upsert(
        CONN,
        uid,
        access_token=access,
        refresh_token=refresh,
        expires_at=None if expires_in is None else datetime.now(UTC) + timedelta(seconds=expires_in),
        scopes="openid email",
        subject=f"sub-{uid}",
        display_key=f"{uid}@example.com",
    )


def _refusal(uid="u1") -> SourceAccessRefusal:
    with pytest.raises(SourceAccessRefusal) as exc:
        credentials.get_valid_access_token(uid, CONN)
    return exc.value


def test_fresh_token_is_returned_without_calling_google(env):
    repo, google, _ = env
    _save(repo)
    assert credentials.get_valid_access_token("u1", CONN) == ("at-1", 1)
    assert google.calls == 0


def test_missing_row_refuses_credential_missing_with_connect_url(env):
    _, google, _ = env
    r = _refusal()
    assert r.reason == "credential_missing"
    assert r.user_id == "u1"
    assert r.to_detail()["connect_url"] == "https://agnes.example.com/api/source-credentials/bigquery/connect"
    assert google.calls == 0


def test_expired_row_refuses_without_calling_google(env):
    repo, google, _ = env
    _save(repo)
    repo.mark_expired(CONN, "u1")
    r = _refusal()
    assert r.reason == "credential_expired"
    assert r.user_id == "u1"
    assert "connect_url" in r.to_detail()
    assert google.calls == 0


def test_near_expiry_refreshes_and_persists(env):
    repo, google, _ = env
    _save(repo, expires_in=30)
    google.behaviour = lambda rt: TokenSet("at-new", "rt-rotated", 3599, None)
    assert credentials.get_valid_access_token("u1", CONN) == ("at-new", 1)
    row = repo.get(CONN, "u1")
    assert row["access_token"] == "at-new"
    assert row["refresh_token"] == "rt-rotated"
    assert row["expires_at"] > datetime.now(UTC) + timedelta(minutes=50)
    assert credentials.get_valid_access_token("u1", CONN) == ("at-new", 1)
    assert google.calls == 1


def test_unknown_expiry_refreshes(env):
    repo, google, _ = env
    _save(repo, expires_in=None)
    assert credentials.get_valid_access_token("u1", CONN) == ("new-for-rt-1", 1)
    assert google.calls == 1


def test_refresh_keeps_stored_refresh_token_when_google_does_not_rotate(env):
    repo, _, _ = env
    _save(repo, expires_in=10)
    credentials.get_valid_access_token("u1", CONN)
    assert repo.get(CONN, "u1")["refresh_token"] == "rt-1"


def _hammer(n, uid="u1"):
    barrier = threading.Barrier(n)
    results, errors = [], []

    def worker():
        barrier.wait()
        try:
            results.append(credentials.get_valid_access_token(uid, CONN))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return results, errors


def test_eight_concurrent_callers_refresh_exactly_once(env):
    repo, google, _ = env
    _save(repo, expires_in=20)
    google.delay = 0.2
    results, errors = _hammer(8)
    assert errors == []
    assert results == [("new-for-rt-1", 1)] * 8
    assert google.calls == 1


def test_coordination_unavailable_still_single_refresh_per_process(env, monkeypatch):
    from app.coordination.base import CoordinationUnavailable

    repo, google, _ = env
    _save(repo, expires_in=20)
    google.delay = 0.2

    class DownBackend:
        def lease_acquire(self, *a, **k):
            raise CoordinationUnavailable("down")

        def lease_release(self, *a, **k):
            raise CoordinationUnavailable("down")

    monkeypatch.setattr(credentials, "coordination", lambda: DownBackend())
    results, errors = _hammer(8)
    assert errors == []
    assert results == [("new-for-rt-1", 1)] * 8
    assert google.calls == 1


def test_lease_held_elsewhere_does_not_refresh_and_returns_still_valid_token(env, monkeypatch):
    repo, google, _ = env
    _save(repo, expires_in=30)

    class HeldElsewhere:
        def lease_acquire(self, *a, **k):
            return False

        def lease_release(self, *a, **k):
            raise AssertionError("must not release a lease it never acquired")

    monkeypatch.setattr(credentials, "coordination", lambda: HeldElsewhere())
    assert credentials.get_valid_access_token("u1", CONN) == ("at-1", 1)
    assert google.calls == 0


def test_lease_held_elsewhere_with_lapsed_token_refuses_source_unavailable(env, monkeypatch):
    repo, google, _ = env
    _save(repo, expires_in=-5)

    class HeldElsewhere:
        def lease_acquire(self, *a, **k):
            return False

    monkeypatch.setattr(credentials, "coordination", lambda: HeldElsewhere())
    r = _refusal()
    assert r.reason == "source_unavailable"
    assert google.calls == 0


def test_lease_released_after_refresh(env):
    from app.coordination.factory import coordination

    repo, _, _ = env
    _save(repo, expires_in=10)
    credentials.get_valid_access_token("u1", CONN)
    assert coordination().lease_owner(f"source_cred_refresh:{CONN}:u1") is None


def test_invalid_grant_marks_expired_and_refuses(env):
    repo, google, audits = env
    _save(repo, expires_in=10)

    def revoked(rt):
        raise OAuthTokenError(INVALID_GRANT)

    google.behaviour = revoked
    r = _refusal()
    assert r.reason == "credential_expired"
    assert r.user_id == "u1"
    assert "connect_url" in r.to_detail()
    assert repo.get(CONN, "u1")["status"] == "expired"
    assert len(audits) == 1
    a = audits[0]
    assert a["action"] == "source_access.token_refresh_failed"
    assert a["user_id"] == "u1"
    assert a["resource"] == f"source_credential:{CONN}"
    assert a["params"]["error"] == "invalid_grant"
    flat = repr(a)
    assert "rt-1" not in flat and "at-1" not in flat

    assert _refusal().reason == "credential_expired"
    assert google.calls == 1


def test_invalid_grant_cooldown_holds_when_the_row_could_not_be_marked(env, monkeypatch):
    repo, google, audits = env
    _save(repo, expires_in=10)

    def revoked(rt):
        raise OAuthTokenError(INVALID_GRANT)

    google.behaviour = revoked

    def db_down(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(repo, "mark_expired", db_down)
    assert _refusal().reason == "credential_expired"
    assert repo.get(CONN, "u1")["status"] == "active"
    r = _refusal()
    assert r.reason == "credential_expired"
    assert r.user_id == "u1"
    assert google.calls == 1
    assert len(audits) == 1


def test_transport_error_refuses_source_unavailable_and_backs_off(env):
    repo, google, audits = env
    _save(repo, expires_in=-1)

    def unreachable(rt):
        raise OAuthTransportError("token refresh failed: ConnectTimeout")

    google.behaviour = unreachable
    r = _refusal()
    assert r.reason == "source_unavailable"
    assert r.status_code == 502
    assert r.user_id == "u1"
    assert repo.get(CONN, "u1")["status"] == "active"
    assert audits[0]["params"]["error"] == "transport"

    assert _refusal().reason == "source_unavailable"
    assert google.calls == 1


def test_non_oauth_exception_is_source_unavailable_with_cooldown(env):
    repo, google, _ = env
    _save(repo, expires_in=-1)

    def ssrf(rt):
        raise RuntimeError("blocked address")

    google.behaviour = ssrf
    assert _refusal().reason == "source_unavailable"
    assert _refusal().reason == "source_unavailable"
    assert google.calls == 1


def test_cooldown_returns_still_valid_token_instead_of_refusing(env):
    repo, google, _ = env
    _save(repo, expires_in=30)

    def unreachable(rt):
        raise OAuthTransportError("down")

    google.behaviour = unreachable
    assert credentials.get_valid_access_token("u1", CONN) == ("at-1", 1)
    assert credentials.get_valid_access_token("u1", CONN) == ("at-1", 1)
    assert google.calls == 1


def test_reconnect_clears_cooldown(env):
    repo, google, _ = env
    _save(repo, expires_in=-1)

    def unreachable(rt):
        raise OAuthTransportError("down")

    google.behaviour = unreachable
    assert _refusal().reason == "source_unavailable"
    _save(repo, access="at-2", refresh="rt-2", expires_in=-1)
    google.behaviour = lambda rt: TokenSet(f"new-for-{rt}", None, 3599, None)
    assert credentials.get_valid_access_token("u1", CONN) == ("new-for-rt-2", repo.get(CONN, "u1")["generation"])


def test_cas_loss_to_revocation_refuses_credential_expired(env):
    repo, google, _ = env
    _save(repo, expires_in=10)

    def revoked_meanwhile(rt):
        repo.mark_expired(CONN, "u1")
        return TokenSet("at-stale", None, 3599, None)

    google.behaviour = revoked_meanwhile
    r = _refusal()
    assert r.reason == "credential_expired"
    assert repo.get(CONN, "u1")["access_token"] == "at-1"


def test_cas_loss_to_reconnect_returns_the_reconnected_token(env):
    repo, google, _ = env
    _save(repo, expires_in=10)

    def reconnected_meanwhile(rt):
        _save(repo, access="at-reconnected", refresh="rt-2", expires_in=3600)
        return TokenSet("at-from-old-generation", None, 3599, None)

    google.behaviour = reconnected_meanwhile
    assert credentials.get_valid_access_token("u1", CONN) == ("at-reconnected", repo.get(CONN, "u1")["generation"])
    assert repo.get(CONN, "u1")["access_token"] == "at-reconnected"


def test_invalid_grant_does_not_expire_a_concurrent_reconnect(env):
    repo, google, _ = env
    _save(repo, expires_in=10)

    def reconnected_then_revoked(rt):
        _save(repo, access="at-reconnected", refresh="rt-2", expires_in=3600)
        raise OAuthTokenError(INVALID_GRANT)

    google.behaviour = reconnected_then_revoked
    assert credentials.get_valid_access_token("u1", CONN) == ("at-reconnected", repo.get(CONN, "u1")["generation"])
    assert repo.get(CONN, "u1")["status"] == "active"


def test_no_refresh_token_and_lapsed_access_token_refuses_expired(env):
    repo, google, _ = env
    _save(repo, refresh=None, expires_in=-1)
    assert _refusal().reason == "credential_expired"
    assert google.calls == 0


def test_no_refresh_token_that_outlives_the_read_returns_it(env):
    repo, google, _ = env
    _save(repo, refresh=None, expires_in=int(credentials.handout_lifetime_s()) + 120)
    assert credentials.get_valid_access_token("u1", CONN) == ("at-1", 1)
    assert google.calls == 0


def test_no_refresh_token_that_lapses_before_the_read_deadline_refuses_expired(env):
    repo, google, _ = env
    _save(repo, refresh=None, expires_in=30)
    r = _refusal()
    assert r.reason == "credential_expired"
    assert "connect_url" in r.to_detail()
    assert google.calls == 0


def test_each_user_only_ever_gets_their_own_token(env):
    repo, google, _ = env
    _save(repo, "u1", access="at-u1", refresh="rt-u1", expires_in=10)
    _save(repo, "u2", access="at-u2", refresh="rt-u2", expires_in=10)
    google.delay = 0.05
    out: dict[str, list] = {"u1": [], "u2": []}

    def worker(uid):
        out[uid].append(credentials.get_valid_access_token(uid, CONN))

    threads = [threading.Thread(target=worker, args=(u,)) for u in ("u1", "u2") * 4]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert out["u1"] == [("new-for-rt-u1", repo.get(CONN, "u1")["generation"])] * 4
    assert out["u2"] == [("new-for-rt-u2", repo.get(CONN, "u2")["generation"])] * 4
    assert google.calls == 2


def test_lock_wait_is_bounded_and_refuses_source_unavailable(env, monkeypatch):
    repo, google, _ = env
    _save(repo, expires_in=-1)
    refreshing = threading.Event()
    release = threading.Event()

    def held_refresh(rt):
        refreshing.set()
        release.wait(10)
        return TokenSet(f"new-for-{rt}", None, 3599, None)

    google.behaviour = held_refresh
    monkeypatch.setattr(credentials, "_lock_wait_s", lambda: 0.2)
    first: list = []
    t = threading.Thread(target=lambda: first.append(credentials.get_valid_access_token("u1", CONN)))
    t.start()
    assert refreshing.wait(10)
    try:
        r = _refusal()
    finally:
        release.set()
        t.join(timeout=10)
    assert r.reason == "source_unavailable"
    assert r.user_id == "u1"
    assert first == [("new-for-rt-1", 1)]
    assert google.calls == 1


def test_lock_wait_bound_tracks_the_oauth_timeout():
    from connectors.mcp.oauth_client import DEFAULT_TIMEOUT_SEC

    assert DEFAULT_TIMEOUT_SEC < credentials._lock_wait_s() <= DEFAULT_TIMEOUT_SEC + 10


def _disconnect_and_reconnect(repo, *, access="at-NEW", refresh="rt-NEW"):
    repo.delete(CONN, "u1")
    _save(repo, access=access, refresh=refresh, expires_in=3600)


def test_a_reconnect_never_reuses_the_generation_of_the_credential_it_replaced(env):
    repo, _, _ = env
    _save(repo)
    first = repo.get(CONN, "u1")["generation"]
    _disconnect_and_reconnect(repo)
    assert repo.get(CONN, "u1")["generation"] != first


def test_a_refresh_in_flight_across_disconnect_and_reconnect_does_not_write_the_old_grant(env):
    repo, google, _ = env
    _save(repo, expires_in=10)

    def reconnected_during_refresh(rt):
        _disconnect_and_reconnect(repo)
        return TokenSet("at-STALE", None, 3599, None)

    google.behaviour = reconnected_during_refresh
    token, _ = credentials.get_valid_access_token("u1", CONN)
    row = repo.get(CONN, "u1")
    assert row["access_token"] == "at-NEW"
    assert row["refresh_token"] == "rt-NEW"
    assert token == "at-NEW"


def test_invalid_grant_of_the_old_grant_leaves_the_reconnected_credential_active(env):
    repo, google, _ = env
    _save(repo, expires_in=10)

    def old_grant_revoked_after_reconnect(rt):
        _disconnect_and_reconnect(repo)
        raise OAuthTokenError(INVALID_GRANT)

    google.behaviour = old_grant_revoked_after_reconnect
    token, _ = credentials.get_valid_access_token("u1", CONN)
    assert token == "at-NEW"
    assert repo.get(CONN, "u1")["status"] == "active"


def test_a_stale_rejection_after_reconnect_leaves_the_new_credential_active(env):
    repo, _, _ = env
    _save(repo)
    stale = repo.get(CONN, "u1")["generation"]
    _disconnect_and_reconnect(repo)
    credentials.invalidate_access_token("u1", CONN, generation=stale, rejected_token="at-1", error="unauthorized")
    assert repo.get(CONN, "u1")["status"] == "active"
    assert credentials.get_valid_access_token("u1", CONN)[0] == "at-NEW"


def test_the_cooldown_of_the_old_credential_does_not_refuse_the_reconnected_one(env):
    repo, google, _ = env
    _save(repo, expires_in=10)

    def revoked(rt):
        raise OAuthTokenError(INVALID_GRANT)

    google.behaviour = revoked
    assert _refusal().reason == "credential_expired"
    _disconnect_and_reconnect(repo)
    assert credentials.get_valid_access_token("u1", CONN)[0] == "at-NEW"


def test_a_waiter_keeps_waiting_for_a_refresh_that_takes_longer_than_two_seconds(env, monkeypatch):
    from app.coordination.factory import coordination

    repo, google, _ = env
    _save(repo, expires_in=-5)
    generation = repo.get(CONN, "u1")["generation"]
    monkeypatch.setattr(credentials, "_LEASE_POLL_INTERVAL_S", 0.2)
    monkeypatch.setattr(credentials, "_lease_wait_budget_s", lambda: 15.0, raising=False)
    lease = f"source_cred_refresh:{CONN}:u1"
    assert coordination().lease_acquire(lease, "another-replica", ttl_s=60)
    clock = {"now": 0.0}
    finished_at: list[float] = []

    def virtual_sleep(seconds):
        clock["now"] += seconds
        if clock["now"] >= 2.5 and not finished_at:
            finished_at.append(clock["now"])
            repo.update_tokens(
                CONN,
                "u1",
                access_token="at-from-other-replica",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
                expected_generation=generation,
            )

    monkeypatch.setattr(credentials, "time", SimpleNamespace(monotonic=lambda: clock["now"], sleep=virtual_sleep))
    assert credentials.get_valid_access_token("u1", CONN)[0] == "at-from-other-replica"
    assert finished_at and finished_at[0] >= 2.5
    assert google.calls == 0


def test_the_waiters_give_up_within_their_budget(env, monkeypatch):
    from app.coordination.factory import coordination

    repo, _, _ = env
    _save(repo, expires_in=-5)
    monkeypatch.setattr(credentials, "_lease_wait_budget_s", lambda: 0.5, raising=False)
    assert coordination().lease_acquire(f"source_cred_refresh:{CONN}:u1", "another-replica", ttl_s=60)
    started = time.monotonic()
    assert _refusal().reason == "source_unavailable"
    assert time.monotonic() - started < 2.0


def test_the_holder_renews_its_lease_while_google_is_slow(env, monkeypatch):
    from app.coordination.factory import coordination

    repo, google, _ = env
    _save(repo, expires_in=-5)
    monkeypatch.setattr(credentials, "_lease_ttl_s", lambda: 1)
    lease = f"source_cred_refresh:{CONN}:u1"
    coord = coordination()
    clock = {"now": 0.0}
    monkeypatch.setattr(coord, "_now", lambda: clock["now"])
    real_renew = coord.lease_renew
    renewals: list[bool] = []

    def counting_renew(*args, **kwargs):
        renewed = real_renew(*args, **kwargs)
        renewals.append(renewed)
        return renewed

    monkeypatch.setattr(coord, "lease_renew", counting_renew)
    stolen: list[bool] = []

    def slow_google(rt):
        clock["now"] = 0.9
        wait_until(lambda: renewals, timeout=10)
        clock["now"] = 1.5
        stolen.append(coordination().lease_acquire(lease, "another-replica", ttl_s=60))
        return TokenSet(f"new-for-{rt}", None, 3599, None)

    google.behaviour = slow_google
    assert credentials.get_valid_access_token("u1", CONN)[0] == "new-for-rt-1"
    assert stolen == [False]
    assert all(renewals)


def _reconnect_over_the_existing_row(repo):
    _save(repo, access="at-NEW", refresh="rt-NEW", expires_in=3600)


def _reconnect_soon_expiring(repo):
    repo.delete(CONN, "u1")
    _save(repo, access="at-NEW", refresh="rt-NEW", expires_in=10)


@pytest.mark.parametrize(
    "reconnect", [_reconnect_over_the_existing_row, _disconnect_and_reconnect, _reconnect_soon_expiring]
)
def test_a_renewal_for_a_read_started_before_a_reconnect_never_gets_the_new_grants_token(env, reconnect):
    repo, google, _ = env
    _save(repo)
    read_started_at = repo.get(CONN, "u1")["generation"]
    reconnect(repo)
    assert repo.get(CONN, "u1")["generation"] != read_started_at

    with pytest.raises(SourceAccessRefusal) as refused:
        credentials.refreshed_access_token("u1", CONN, generation=read_started_at, stale_token="at-1")

    assert refused.value.reason == "source_unavailable"
    assert "connection was replaced" in refused.value.hint
    assert google.calls == 0
    assert repo.get(CONN, "u1")["access_token"] == "at-NEW"


def test_a_reconnect_over_a_live_row_then_disconnect_and_reconnect_never_repeats_a_generation(env):
    repo, _, _ = env
    _save(repo)
    inserted = repo.get(CONN, "u1")["generation"]
    _save(repo, access="at-2", refresh="rt-2")
    reconnected = repo.get(CONN, "u1")["generation"]
    repo.delete(CONN, "u1")
    _save(repo, access="at-3", refresh="rt-3")
    after_disconnect = repo.get(CONN, "u1")["generation"]

    assert len({inserted, reconnected, after_disconnect}) == 3


def test_a_late_rejection_of_an_old_token_leaves_a_fresher_token_from_another_replica_alone(env):
    repo, google, _ = env
    _save(repo)
    generation = repo.get(CONN, "u1")["generation"]
    assert repo.update_tokens(
        CONN,
        "u1",
        access_token="at-2",
        expires_at=datetime.now(UTC) + timedelta(seconds=3600),
        expected_generation=generation,
    )

    credentials.invalidate_access_token("u1", CONN, generation=generation, rejected_token="at-1", error="unauthorized")

    row = repo.get(CONN, "u1")
    assert row["access_token"] == "at-2"
    assert credentials._as_utc(row["expires_at"]) > datetime.now(UTC) + timedelta(seconds=3000)
    assert credentials.get_valid_access_token("u1", CONN) == ("at-2", generation)
    assert google.calls == 0


def test_a_rejection_of_the_stored_token_moves_its_expiry_to_now(env):
    repo, _, audits = env
    _save(repo)
    generation = repo.get(CONN, "u1")["generation"]

    credentials.invalidate_access_token("u1", CONN, generation=generation, rejected_token="at-1", error="unauthorized")

    row = repo.get(CONN, "u1")
    assert credentials._as_utc(row["expires_at"]) <= datetime.now(UTC) + timedelta(seconds=1)
    assert audits[-1]["params"]["invalidated"] is True


def test_a_reconnect_over_a_live_row_takes_a_generation_no_credential_has_held(env):
    repo, _, _ = env
    _save(repo, "u1")
    _save(repo, "u2")
    held = {repo.get(CONN, uid)["generation"] for uid in ("u1", "u2")}
    _save(repo, "u1", access="at-2", refresh="rt-2")

    assert repo.get(CONN, "u1")["generation"] not in held
