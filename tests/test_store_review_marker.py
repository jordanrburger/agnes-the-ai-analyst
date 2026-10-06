import pytest

from app.coordination import CoordinationUnavailable, reset_coordination_for_tests
from src.store_guardrails import review_marker


@pytest.fixture(autouse=True)
def memory_coordination(monkeypatch):
    monkeypatch.setenv("AGNES_COORDINATION_BACKEND", "memory")
    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


def test_a_row_with_no_marker_is_held():
    assert review_marker.review_state({"id": "s1", "status": "pending_llm"}) == "held"


def test_a_scheduled_review_reads_as_in_flight_until_cleared():
    token = review_marker.mark_scheduled("s1")
    assert token
    assert review_marker.review_state({"id": "s1", "status": "pending_llm"}) == "in_flight"
    review_marker.clear("s1", token)
    assert review_marker.review_state({"id": "s1", "status": "pending_llm"}) == "held"


def test_scheduling_is_single_flight():
    assert review_marker.mark_scheduled("s1")
    assert review_marker.mark_scheduled("s1") is None
    assert review_marker.mark_scheduled("s2")


@pytest.mark.parametrize("status", ["review_error", "blocked_llm", "approved", "unpublished", "pending_inline"])
def test_only_pending_llm_has_a_review_state(status):
    review_marker.mark_scheduled("s1")
    assert review_marker.review_state({"id": "s1", "status": status}) is None


def test_the_marker_lives_as_long_as_the_reaper_grace(monkeypatch):
    seen = {}

    class Recorder:
        def lease_acquire(self, name, holder, *, ttl_s):
            seen["ttl_s"] = ttl_s
            return True

    monkeypatch.setattr(review_marker, "coordination", lambda: Recorder())
    monkeypatch.setattr("app.instance_config.get_guardrails_stuck_review_grace_seconds", lambda: 600)
    review_marker.mark_scheduled("s1")
    assert seen["ttl_s"] == 600
    monkeypatch.setattr("app.instance_config.get_guardrails_stuck_review_grace_seconds", lambda: 0)
    review_marker.mark_scheduled("s1")
    assert seen["ttl_s"] == 1800


class _Unavailable:
    def lease_acquire(self, *a, **kw):
        raise CoordinationUnavailable("down")

    def lease_release(self, *a, **kw):
        raise CoordinationUnavailable("down")

    def lease_owner(self, *a, **kw):
        raise CoordinationUnavailable("down")


def test_an_unreachable_backend_is_never_reported_as_held(monkeypatch):
    monkeypatch.setattr(review_marker, "coordination", lambda: _Unavailable())
    assert review_marker.review_state({"id": "s1", "status": "pending_llm"}) is None
    with pytest.raises(CoordinationUnavailable):
        review_marker.mark_scheduled("s1")
    assert review_marker.mark_scheduled_best_effort("s1") is None
    review_marker.clear("s1", "any-token")


def test_a_reaped_row_stops_reading_as_in_flight():
    from src.store_guardrails.reaper import reap_stuck_llm_reviews

    class Subs:
        def reap_stuck_pending_llm(self, **kw):
            return [("s1", "u1")]

    class Audit:
        def log(self, **kw):
            pass

    review_marker.mark_scheduled("s1")
    reap_stuck_llm_reviews(grace_seconds=60, subs_repo=Subs(), audit=Audit())
    assert review_marker.is_in_flight("s1") is False


def test_a_stale_attempt_cannot_release_or_write_over_a_newer_one(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_guardrails_stuck_review_grace_seconds", lambda: 1)
    stale = review_marker.mark_scheduled("s1")
    assert stale
    backend = review_marker.coordination()
    backend._leases[review_marker._lease_name("s1")] = (stale, backend._now() - 1)
    newer = review_marker.mark_scheduled("s1")
    assert newer and newer != stale

    review_marker.clear("s1", stale)
    assert review_marker.is_in_flight("s1") is True
    assert review_marker.may_write_verdict("s1", stale) is False
    assert review_marker.may_write_verdict("s1", newer) is True

    review_marker.clear("s1", newer)
    assert review_marker.is_in_flight("s1") is False
    assert review_marker.may_write_verdict("s1", stale) is True


def test_the_reaper_clears_whichever_attempt_holds_the_marker():
    from src.store_guardrails.reaper import reap_stuck_llm_reviews

    class Subs:
        def reap_stuck_pending_llm(self, **kw):
            return [("s1", "u1")]

    class Audit:
        def log(self, **kw):
            pass

    assert review_marker.mark_scheduled("s1")
    reap_stuck_llm_reviews(grace_seconds=60, subs_repo=Subs(), audit=Audit())
    assert review_marker.is_in_flight("s1") is False
    assert review_marker.mark_scheduled("s1")


def test_a_verdict_is_not_dropped_because_coordination_is_down(monkeypatch):
    from src.store_guardrails.runner import _verdict_allowed

    monkeypatch.setattr(review_marker, "coordination", lambda: _Unavailable())
    assert _verdict_allowed("s1", None) is True
    assert _verdict_allowed("s1", "some-token") is True
