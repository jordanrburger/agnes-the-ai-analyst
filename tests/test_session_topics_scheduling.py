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
rows (``tests/test_scheduler_session_facets_rows.py``).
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


def test_no_scheduler_row_when_clustering_is_off(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_session_analysis_clustering_config", lambda: None)
    from services.scheduler.__main__ import _session_topics_schedule, build_jobs

    assert _session_topics_schedule() is None
    assert _ROW not in {j[0] for j in build_jobs()}


def test_a_config_read_failure_omits_the_row(monkeypatch):
    """A broken/unreadable instance.yaml must not take build_jobs() down --
    same defensive posture as _session_facets_schedule/_extraction_schedule."""

    def _boom():
        raise RuntimeError("config unreadable")

    monkeypatch.setattr("app.instance_config.get_session_analysis_clustering_config", _boom)
    from services.scheduler.__main__ import _session_topics_schedule, build_jobs

    assert _session_topics_schedule() is None
    assert _ROW not in {j[0] for j in build_jobs()}  # must not raise
