"""Scheduler rows for conversation facet extraction (design 2026-09-14).

Both drivers are scheduled here and NOWHERE else: the analyst corpus through
the parametrized ``run-session-processor`` endpoint, the chat corpus through
a ``/api/jobs`` enqueue. Registered ONLY when ``session_analysis`` is on and
the corpus is in ``session_analysis.corpora`` — the same off-by-default
registration discipline as ``conversation-export``
(``tests/test_scheduler_conversation_export_tick.py``).

Without these rows the whole feature is inert: an operator sets
``enabled: true`` and gets an empty aggregate forever, with no error.
"""

from __future__ import annotations

import pytest

_ANALYST_ROW = "session-processor:facets"
_CHAT_ROW = "session-facets"


def _config(monkeypatch, cfg: dict | None):
    """Point ``get_session_analysis_config`` at ``cfg`` by faking the config
    reads underneath it (``feature_enabled`` and ``get_value`` both route
    through ``app.instance_config.get_value``)."""
    import app.instance_config as ic

    values: dict[tuple[str, ...], object] = {}
    if cfg is not None:
        values[("session_analysis", "enabled")] = True
        values.update({("session_analysis", k): v for k, v in cfg.items()})
    monkeypatch.setattr(ic, "get_value", lambda *keys, default=None: values.get(keys, default))
    # The feature is Postgres-only and the scheduler refuses to register a row
    # on any other backend, so every "the rows appear" assertion below needs a
    # PG backend to be true. Tests that want the DuckDB behaviour override this.
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)


def test_no_rows_at_all_when_the_feature_is_off(monkeypatch):
    _config(monkeypatch, None)
    from services.scheduler.__main__ import _session_facets_schedule, build_jobs

    assert _session_facets_schedule("analyst") is None
    assert _session_facets_schedule("chat") is None
    names = {j[0] for j in build_jobs()}
    assert _ANALYST_ROW not in names
    assert _CHAT_ROW not in names


def test_both_rows_appear_when_the_feature_is_on(monkeypatch):
    _config(monkeypatch, {"corpora": ["chat", "analyst"]})
    from services.scheduler.__main__ import _ENQUEUE_BODIES, _ENQUEUE_TIMEOUT_SEC, build_jobs

    jobs = {j[0]: j for j in build_jobs()}
    assert _ANALYST_ROW in jobs
    assert _CHAT_ROW in jobs

    _name, schedule, endpoint, method, _timeout = jobs[_ANALYST_ROW]
    assert schedule == "every 1h"
    assert endpoint == "/api/admin/run-session-processor?processor=facets"
    assert method == "POST"

    _name, schedule, endpoint, method, timeout, body = jobs[_CHAT_ROW]
    assert schedule == "every 1h"
    assert endpoint == "/api/jobs"
    assert method == "POST"
    assert timeout == _ENQUEUE_TIMEOUT_SEC
    assert body == _ENQUEUE_BODIES[_CHAT_ROW]
    assert body["kind"] == "session-facets"
    assert body["idempotency_key"] == "session-facets"


@pytest.mark.parametrize(
    ("corpora", "present", "absent"),
    [
        (["chat"], _CHAT_ROW, _ANALYST_ROW),
        (["analyst"], _ANALYST_ROW, _CHAT_ROW),
    ],
)
def test_an_excluded_corpus_gets_no_row(monkeypatch, corpora, present, absent):
    """A row for a corpus nobody enabled would POST an endpoint that answers
    400 (unregistered processor) on every tick — a permanent red line in
    /admin/scheduler-runs for a feature the operator deliberately narrowed."""
    _config(monkeypatch, {"corpora": corpora})
    from services.scheduler.__main__ import build_jobs

    names = {j[0] for j in build_jobs()}
    assert present in names
    assert absent not in names


def test_the_cadence_is_env_overridable(monkeypatch):
    _config(monkeypatch, {"corpora": ["chat", "analyst"]})
    monkeypatch.setenv("SCHEDULER_SESSION_FACETS_INTERVAL", str(30 * 60))
    from services.scheduler.__main__ import _session_facets_schedule

    assert _session_facets_schedule("chat") == "every 30m"
    assert _session_facets_schedule("analyst") == "every 30m"


def test_a_config_read_failure_omits_both_rows(monkeypatch):
    """A broken/unreadable instance.yaml must not take build_jobs() down --
    same defensive posture as `_extraction_schedule`/`_acl_sync_schedule`."""
    import app.instance_config as ic

    def _boom(*keys, default=None):
        if keys and keys[0] == "session_analysis":
            raise RuntimeError("config unreadable")
        return default

    monkeypatch.setattr(ic, "get_value", _boom)
    from services.scheduler.__main__ import _session_facets_schedule, build_jobs

    assert _session_facets_schedule("chat") is None
    names = {j[0] for j in build_jobs()}  # must not raise
    assert _ANALYST_ROW not in names
    assert _CHAT_ROW not in names


def test_no_rows_are_registered_on_a_duckdb_backend(monkeypatch):
    """The feature is Postgres-only, so neither row belongs on DuckDB.

    The chat job would skip cleanly, but the analyst row posts to the generic
    run-session-processor endpoint — and the registry has already swallowed
    the RequiresPostgresBackend raised while building the processor, so that
    endpoint answers 400 "unknown processor" every hour. A backend mismatch
    must be a typed 501 or not attempted; an hourly 400 is neither.
    """
    import services.scheduler.__main__ as sched

    monkeypatch.setattr(
        "app.instance_config.get_session_analysis_config",
        lambda: {
            "model": "",
            "corpora": ("chat", "analyst"),
            "interval_minutes": 60,
            "max_conversations_per_run": 500,
            "max_concurrent": 8,
        },
    )
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)

    assert sched._session_facets_schedule("analyst") is None
    assert sched._session_facets_schedule("chat") is None


def test_a_duration_interval_reaches_the_scheduler_rows(monkeypatch):
    """`interval: 1 week` has to survive the whole path — config resolver,
    row builder, and the schedule grammar `is_table_due` reads.

    The row builder emits hours (`every 168h`), not a `d`/`w` unit: the
    shared schedule grammar has no such unit and does not need one, so long
    as what it emits round-trips through the evaluator.
    """
    from datetime import datetime, timedelta, timezone

    from src.scheduler import is_table_due

    _config(monkeypatch, {"corpora": ["chat", "analyst"], "interval": "1 week"})
    from services.scheduler.__main__ import _session_facets_schedule

    schedule = _session_facets_schedule("chat")
    assert schedule == "every 168h"
    assert _session_facets_schedule("analyst") == "every 168h"

    now = datetime(2026, 3, 15, 12, 0, 0, tzinfo=timezone.utc)
    assert not is_table_due(schedule, (now - timedelta(days=6)).isoformat(), now=now)
    assert is_table_due(schedule, (now - timedelta(days=8)).isoformat(), now=now)


def test_a_daily_duration_reaches_the_scheduler_rows(monkeypatch):
    _config(monkeypatch, {"corpora": ["chat"], "interval": "1 day"})
    from services.scheduler.__main__ import _session_facets_schedule

    assert _session_facets_schedule("chat") == "every 24h"
