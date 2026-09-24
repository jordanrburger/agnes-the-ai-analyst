"""Job-kind registration + scheduler row for conversation-topic clustering
(design 2026-09-16, Task 8).

Both ``session-topics-assign`` and ``session-topics-fit`` register on the
LIGHT lane, never EXTRACTION: ``app/worker/runtime.py``'s ``_DEFAULT_LANES``
is ``(heavy, light)`` — a process only polls the extraction lane when
``AGNES_WORKER_LANES`` names it, which in practice means one profile-gated
compose service built for a different connector, and no published image is
both extraction-lane-capable and embeddings-capable. A fit enqueued onto
EXTRACTION would sit ``'queued'`` forever on every default deployment.

The scheduler carries only ONE row, for the assign kind — the fit is
job-chained off the assign tick (``app.worker.kinds_session_topics
.run_assign`` enqueues it once a refit is due), not cron'd. ``_session_topics
_schedule()`` mirrors ``_session_facets_schedule``'s real shape: a plain
``"every Nh"``/``"every Nm"`` schedule STRING (not a dict), or ``None`` when
``session_analysis.clustering`` is off — the row is then OMITTED from
``build_jobs()`` entirely rather than registered-and-no-oped, same
off-by-default registration discipline as the facets/conversation-export
rows (``tests/test_scheduler_session_facets_rows.py``,
``tests/test_scheduler_conversation_export_tick.py``).
"""

from __future__ import annotations

from app.worker.registry import JOB_KINDS, LIGHT_LANE

_ROW = "session-topics-assign"


def test_both_kinds_are_registered_on_the_light_lane():
    """NOT the extraction lane.

    app/worker/runtime.py's _DEFAULT_LANES is (heavy, light) — a process
    polls 'extraction' only when AGNES_WORKER_LANES names it, which in
    practice means one profile-gated compose service. A fit enqueued there
    would sit 'queued' forever on every default deployment.
    """
    from app.worker.kinds import register_all_kinds

    register_all_kinds()
    for name in ("session-topics-assign", "session-topics-fit"):
        assert name in JOB_KINDS, f"{name} is not registered"
        assert JOB_KINDS[name].lane == LIGHT_LANE


def test_the_default_lanes_do_not_include_extraction():
    """Pins the premise the lane choice rests on, so a future change to
    _DEFAULT_LANES surfaces here rather than as silently queued jobs."""
    from app.worker.registry import EXTRACTION_LANE
    from app.worker.runtime import _DEFAULT_LANES

    assert EXTRACTION_LANE not in _DEFAULT_LANES


def test_assign_retries_like_session_facets():
    """session-topics-assign matches session-facets' retry posture (300s) —
    a raised EmbedderDegraded must surface loudly via jobs.error on every
    retry, not be swallowed."""
    from app.worker.kinds import register_all_kinds

    register_all_kinds()
    assert JOB_KINDS["session-topics-assign"].retry_in_seconds == 300


def test_fit_does_not_auto_retry():
    """A failed fit needs no retry: the next assign tick re-enqueues it
    because there is still no valid active run, and the previous active run
    is untouched meanwhile."""
    from app.worker.kinds import register_all_kinds

    register_all_kinds()
    assert JOB_KINDS["session-topics-fit"].retry_in_seconds is None


def test_no_scheduler_row_when_clustering_is_off(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_session_analysis_clustering_config", lambda: None)
    from services.scheduler.__main__ import _session_topics_schedule, build_jobs

    assert _session_topics_schedule() is None
    assert _ROW not in {j[0] for j in build_jobs()}


def test_one_scheduler_row_when_clustering_is_on(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_session_analysis_clustering_config", lambda: {"x": 1})
    from services.scheduler.__main__ import _ENQUEUE_BODIES, _ENQUEUE_TIMEOUT_SEC, _session_topics_schedule, build_jobs

    schedule = _session_topics_schedule()
    assert schedule == "every 1h"

    jobs = {j[0]: j for j in build_jobs()}
    assert _ROW in jobs
    _name, row_schedule, endpoint, method, timeout, body = jobs[_ROW]
    assert row_schedule == "every 1h"
    assert endpoint == "/api/jobs"
    assert method == "POST"
    assert timeout == _ENQUEUE_TIMEOUT_SEC
    assert body == _ENQUEUE_BODIES[_ROW]
    assert body["kind"] == "session-topics-assign"
    assert body["idempotency_key"] == "session-topics-assign"


def test_the_cadence_is_env_overridable(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_session_analysis_clustering_config", lambda: {"x": 1})
    monkeypatch.setenv("SCHEDULER_SESSION_TOPICS_INTERVAL", str(30 * 60))
    from services.scheduler.__main__ import _session_topics_schedule

    assert _session_topics_schedule() == "every 30m"


def test_a_config_read_failure_omits_the_row(monkeypatch):
    """A broken/unreadable instance.yaml must not take build_jobs() down --
    same defensive posture as _session_facets_schedule/_extraction_schedule."""

    def _boom():
        raise RuntimeError("config unreadable")

    monkeypatch.setattr("app.instance_config.get_session_analysis_clustering_config", _boom)
    from services.scheduler.__main__ import _session_topics_schedule, build_jobs

    assert _session_topics_schedule() is None
    assert _ROW not in {j[0] for j in build_jobs()}  # must not raise
