"""Scheduler service — replaces systemd timers.

Lightweight sidecar that fires scheduled jobs over HTTP against the main
app. Authenticates with ``SCHEDULER_API_TOKEN`` (shared-secret synthetic
admin — see ``app.auth.scheduler_token``); falls back to no-auth in
LOCAL_DEV_MODE.

Schedules are strings parsed by ``src.scheduler.is_table_due`` — accepts
"every 15m", "every 1h", "daily 03:00", "daily 07:00,13:00".

Why every job is HTTP and nothing runs in-process: the scheduler container
shares ``/data/state/system.duckdb`` with the app container, but DuckDB
permits only one writer per file across processes. An in-process call
from the scheduler raced the app's long-lived handle and 500-ed on
``Could not set lock on file``. Going through HTTP makes the app the sole
writer; the scheduler is reduced to a pure cron clock.

Wave-2B job-queue migration (Task 6): four rows (``data-refresh``,
``marketplaces``, ``session-collector``, ``corporate-memory``) no longer
run their work inside that HTTP call at all — they POST a fire-and-forget
enqueue request to ``/api/jobs`` and a worker process executes the job
out-of-band. Wave-2G Task 5 added a fifth such row, ``ducklake-maintenance``.
See ``_ENQUEUE_BODIES`` below and ``docs/jobs-classification.md`` for the
full per-row classification.

Usage: python -m services.scheduler
"""

import json
import logging
import os
import signal
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.logging_config import setup_logging
from src.process_restart import (
    OUTCOME_RESTARTING,
    OUTCOME_SKIPPED_UNSUPERVISED,
    RESTART_EXIT_CODE,
    SCHEDULER_DRAIN_SECONDS,
    TARGET_SCHEDULER,
    supervisor_detected,
)
from src.scheduler import INITIAL_WORKSPACE_SYNC_SCHEDULE_DEFAULT, is_table_due
from src.scheduler_outcomes import classify, newest

setup_logging(__name__)
logger = logging.getLogger(__name__)

# Durable last-run state (three-plane spec §3.3: "per-job catch-up replaces
# in-memory last_run"). The scheduler is a DB-less HTTP cron clock, so its
# catch-up state can't live in the jobs table — it persists here, on the
# same /data volume the app + scheduler share, surviving container restart
# and recreate. Without it, every restart resets last_run to None → every
# job re-fires on the first post-grace tick (is_table_due(None) is always
# True); harmless for the idempotency-keyed enqueue jobs, but a burst of
# duplicate fires + audit noise on the HTTP jobs. Best-effort throughout: a
# load or persist failure logs and falls back to the old in-memory behavior,
# never crashing the scheduler.
_LAST_RUN_PATH = Path(os.environ.get("DATA_DIR", "/data")) / "state" / "scheduler_last_run.json"
_last_run_lock = threading.Lock()


def _load_last_run(job_names: set[str], keep_others: bool = False) -> dict[str, "str | None"]:
    """Seed last_run from the durable file, keyed to the current job set.

    Only keys still present in ``job_names`` are carried over (a renamed or
    removed job's stale entry is dropped); jobs with no persisted entry start
    at ``None`` (== "never ran, due now"), preserving first-boot behavior.

    ``keep_others`` also carries the persisted entries of names outside
    ``job_names``. The startup call sets it: a row that is not configured at
    start can appear later (runtime reconcile), and ``_persist_last_run``
    writes this dict back whole, so dropping its entry here would erase the
    row's last run the first time any job finishes.
    """
    seeded: dict[str, str | None] = {name: None for name in job_names}
    try:
        if _LAST_RUN_PATH.exists():
            stored = json.loads(_LAST_RUN_PATH.read_text())
            for name, ts in stored.items():
                if isinstance(ts, str) and (keep_others or name in seeded):
                    seeded[name] = ts
            logger.info(
                "scheduler: restored last_run for %d/%d jobs from %s",
                sum(1 for v in seeded.values() if v is not None),
                len(seeded),
                _LAST_RUN_PATH,
            )
    except Exception:
        logger.warning("scheduler: could not read %s; starting from empty last_run", _LAST_RUN_PATH, exc_info=True)
    return seeded


def _persist_last_run(last_run: dict[str, "str | None"]) -> None:
    """Atomically write last_run to the durable file. Best-effort — a write
    failure (read-only mount, disk full) is logged once and swallowed so the
    scheduler keeps running on its in-memory copy.

    The tmp filename is suffixed with our own PID: two scheduler containers
    sharing ``DATA_DIR`` (the anti-synchronize bq-metadata-refresh offset
    logic above assumes exactly this topology) would otherwise race on the
    same shared tmp path — one process's write clobbering the other's before
    either calls ``os.replace``. ``_last_run_lock`` only serializes threads
    within this process; it does nothing across processes."""
    try:
        with _last_run_lock:
            _LAST_RUN_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = _LAST_RUN_PATH.with_suffix(f".json.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(last_run))
            os.replace(tmp, _LAST_RUN_PATH)
    except Exception:
        logger.warning("scheduler: could not persist last_run to %s (non-fatal)", _LAST_RUN_PATH, exc_info=True)


_STATUS_PATH = _LAST_RUN_PATH.with_name("scheduler_status.json")
_STATUS_VERSION = 1
_STATUS_ERROR_MAX = 300
_status_lock = threading.Lock()
_status: dict = {"rows": [], "outcomes": {}, "failures": {}}
_call_detail = threading.local()


def _short_error(text: str) -> str:
    folded = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return folded[: _STATUS_ERROR_MAX - 1] + "…" if len(folded) > _STATUS_ERROR_MAX else folded


def _status_row(row: tuple) -> dict:
    name, schedule, endpoint, method = row[:4]
    body = row[5] if len(row) > 5 else None
    entry = {"name": name, "schedule": schedule, "endpoint": endpoint, "method": method}
    if isinstance(body, dict) and isinstance(body.get("kind"), str):
        entry["kind"] = body["kind"]
    return entry


def _load_status() -> None:
    try:
        if not _STATUS_PATH.exists():
            return
        stored = json.loads(_STATUS_PATH.read_text())
        with _status_lock:
            for key in ("outcomes", "failures"):
                value = stored.get(key)
                if isinstance(value, dict):
                    _status[key] = {k: v for k, v in value.items() if isinstance(k, str) and isinstance(v, dict)}
    except Exception:
        logger.warning("scheduler: could not read %s; starting from no outcomes", _STATUS_PATH, exc_info=True)


def _on_disk() -> dict:
    try:
        if _STATUS_PATH.exists():
            stored = json.loads(_STATUS_PATH.read_text())
            return stored if isinstance(stored, dict) else {}
    except Exception:
        logger.debug("scheduler: could not read %s before writing it", _STATUS_PATH, exc_info=True)
    return {}


def _persist_status() -> None:
    try:
        with _status_lock:
            stored = _on_disk()
            for key in ("outcomes", "failures"):
                _status[key] = newest(_status[key], stored.get(key))
            payload = {
                "version": _STATUS_VERSION,
                "process": _process_identity(),
                "seen_at": datetime.now(UTC).isoformat(),
                "rows": list(_status["rows"]),
                "outcomes": dict(_status["outcomes"]),
                "failures": dict(_status["failures"]),
            }
            _STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = _STATUS_PATH.with_suffix(f".json.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(payload))
            os.replace(tmp, _STATUS_PATH)
    except Exception:
        logger.warning("scheduler: could not persist its status to %s (non-fatal)", _STATUS_PATH, exc_info=True)


def _report_rows(jobs: list) -> None:
    with _status_lock:
        _status["rows"] = [_status_row(row) for row in jobs]
    _persist_status()


def _record_outcome(name: str, at: str, ok: bool, status: "int | None", error: "str | None") -> None:
    state = classify(ok, status, error)
    entry = {"at": at, "ok": ok, "status": status, "error": error, "state": state}
    with _status_lock:
        _status["outcomes"][name] = entry
        if state == "failed":
            _status["failures"][name] = entry
    _persist_status()


API_URL = os.environ.get("API_URL", "http://localhost:8000")
SCHEDULER_API_TOKEN = os.environ.get("SCHEDULER_API_TOKEN", "")

_token_warning_emitted = False


def _get_auth_token() -> str:
    """Return the bearer token for API calls.

    Production: ``SCHEDULER_API_TOKEN`` is a shared secret generated by the
    Terraform startup script and written to ``/opt/agnes/.env``. Both the
    ``app`` and ``scheduler`` containers source the same .env via Docker
    Compose ``env_file:``, so the secret is symmetric. The app validates
    incoming Bearer tokens against this env var (constant-time compare in
    ``app.auth.scheduler_token``) and resolves matches to a synthetic
    ``scheduler@system.local`` user that is a member of the Admin group.

    Dev / LOCAL_DEV_MODE: leave it unset. The scheduler returns the empty
    string and calls the API without an ``Authorization`` header — the
    API's dev-bypass auto-authenticates the request as the dev user.
    """
    global _token_warning_emitted
    if SCHEDULER_API_TOKEN:
        return SCHEDULER_API_TOKEN
    if not _token_warning_emitted:
        logger.warning(
            "SCHEDULER_API_TOKEN is not set — calling the API without "
            "Authorization. Required in production; in LOCAL_DEV_MODE "
            "the dev-bypass auto-authenticates and this is fine."
        )
        _token_warning_emitted = True
    return ""


# --- Env parsing ------------------------------------------------------------

_DEFAULTS = {
    "SCHEDULER_DATA_REFRESH_INTERVAL": 15 * 60,  # seconds
    "SCHEDULER_HEALTH_CHECK_INTERVAL": 5 * 60,
    "SCHEDULER_SCRIPT_RUN_INTERVAL": 1 * 60,
    "SCHEDULER_TICK_SECONDS": 30,
    "SCHEDULER_SESSION_COLLECTOR_INTERVAL": 10 * 60,
    "SCHEDULER_USAGE_PROCESSOR_INTERVAL": 10 * 60,
    # Conversation facet extraction (design 2026-09-14), BOTH corpora: the
    # `session-processor:facets` row (analyst JSONL) and the `session-facets`
    # enqueue row (chat). Hourly, an order of magnitude slower than the
    # cadences above, because every tick can spend real LLM money — it
    # mirrors `FacetsProcessor.cadence_minutes = 60`, which nothing reads on
    # its own (no processor's cadence is derived from that attribute; the
    # scheduler's env intervals are the source of truth for all of them).
    # Deliberately NOT in the `smallest` min() below — hour-grain cadence
    # needs no minute-tick constraint, same judgement as `_acl_sync_schedule`.
    # Both rows are omitted entirely when session_analysis is off or the
    # corpus is excluded; see `_session_facets_schedule`.
    "SCHEDULER_SESSION_FACETS_INTERVAL": 60 * 60,
    # Conversation-topic clustering (design 2026-09-16), assign-tick cadence.
    # Only ONE scheduler row (`session-topics-assign`) — the fit is
    # job-chained off the assign tick, not cron'd (see
    # `_session_topics_schedule`), so this interval alone drives both the
    # embed/assign work AND how promptly a refit trigger (no active run, a
    # stale run, or drift over threshold) gets noticed. Hourly by default,
    # same cadence class as session-facets — every tick can spend real
    # embedding-model time. Omitted entirely when clustering is off; see
    # `_session_topics_schedule`.
    "SCHEDULER_SESSION_TOPICS_INTERVAL": 60 * 60,
    # BigQuery metadata refresh: walks remote registry rows and updates the
    # persistent ``bq_metadata_cache``. Default 4 h — long enough that the
    # cumulative BQ jobs API cost stays negligible on a typical 10–50-table
    # registry, short enough that operator-edited tables show real numbers
    # within an analyst's working day.
    "SCHEDULER_BQ_METADATA_REFRESH_INTERVAL": 4 * 60 * 60,
    # It REPLACED the two per-connector jobs that used to run beside it
    # (SCHEDULER_KEBOOLA_SEMANTIC_LAYER_REFRESH_INTERVAL /
    # SCHEDULER_DATABRICKS_SEMANTIC_LAYER_REFRESH_INTERVAL, removed in
    # step 4): their sources are auto-registered on this sweep under the same
    # provenance they already carried, so nothing an operator has to do —
    # see src/semantic/legacy_migration.py.
    "SCHEDULER_SEMANTIC_SOURCES_REFRESH_INTERVAL": 60 * 60,
    # Pause between scheduler startup and the first tick. Keeps the
    # scheduler from synchronising its "Table never synced, marking as
    # due" burst with the app's own startup cache_warmup. Set to 0 to
    # disable — useful in tests that need deterministic-fast first-tick.
    "SCHEDULER_STARTUP_GRACE_SECONDS": 60,
    # Daily prune of usage_events older than USAGE_EVENTS_RETENTION_DAYS
    # (default 0 = forever). Rollups are not pruned.
    "SCHEDULER_USAGE_PRUNE_INTERVAL": 86400,
    # Consistency still matches its systemd unit (30min); the SLA poll
    # deliberately does not match its 15min one. The poll walks every open
    # ticket serially (connectors/jira/scripts/poll_sla.py), so on a busy
    # service desk one pass runs well past 15min. systemd tolerated that —
    # it won't start a unit that is still active — but this scheduler
    # abandons the HTTP call at the job's timeout, clears its in_flight
    # guard, and re-fires on the next tick, stacking a second pass onto the
    # unfinished first. The two then contend on the same per-issue and
    # per-month advisory locks, doubling Jira API load for no fresher data.
    # So the cadence must exceed a realistic pass, not the legacy timer.
    "SCHEDULER_JIRA_SLA_POLL_INTERVAL": 45 * 60,
    "SCHEDULER_JIRA_CONSISTENCY_INTERVAL": 30 * 60,
    # K3 (#798) local knowledge packaging: rebuilds per-collection
    # knowledge.duckdb artifacts whose chunk content changed since the last
    # pass (fingerprint-only when idle — cheap). The ingest pipeline writes
    # chunks asynchronously, so a 15 min ceiling on artifact staleness
    # matches the corporate-memory cadence class.
    "SCHEDULER_KNOWLEDGE_PACKAGING_INTERVAL": 15 * 60,
    # K4 (#799) maintained digests: fingerprints each digest's instructions +
    # source corpora and regenerates via LLM only when the fingerprint
    # changed (fingerprint-only when idle — cheap; LLM only on change).
    # Same cadence class as corporate-memory, but a longer default since
    # digest regeneration is a heavier LLM call than the packaging rebuild.
    "SCHEDULER_KNOWLEDGE_DIGESTS_INTERVAL": 30 * 60,
    # Data apps idle-reaper: terminates idle data-app VMs (Task 7+9).
    # Default 5 min — lightweight (just marks stale VM rows for cleanup),
    # so the cadence doesn't require tuning. The actual cleanup runs
    # out-of-band via the jobs queue (not on the scheduler's tick).
    "SCHEDULER_DATA_APP_REAP_INTERVAL": 5 * 60,
}


def _read_positive_int(name: str) -> int:
    """Read an env var as a positive integer or fall back to the default.

    Treats unset env (``None``) as "use default". Treats explicitly empty
    string (``""``) as an operator typo and raises — silently defaulting
    on a literal ``FOO=`` in the env_file would mask configuration bugs.
    """
    raw = os.environ.get(name)
    if raw is None:
        if name not in _DEFAULTS:
            raise ValueError(f"Unknown scheduler env var: {name}")
        return _DEFAULTS[name]
    if raw == "":
        raise ValueError(f"{name}='' must be a positive integer (seconds)")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name}={raw!r} must be a positive integer (seconds)") from exc
    if value <= 0:
        raise ValueError(f"{name}={value} must be > 0 (seconds)")
    return value


def _read_non_negative_int(name: str) -> int:
    """Like ``_read_positive_int`` but also accepts ``0`` as a valid value.

    Used for knobs where ``0`` means "disable" rather than "operator typo"
    — e.g. ``SCHEDULER_STARTUP_GRACE_SECONDS=0`` legitimately skips the
    startup pause in unit tests / fast-iteration dev setups.
    """
    raw = os.environ.get(name)
    if raw is None:
        if name not in _DEFAULTS:
            raise ValueError(f"Unknown scheduler env var: {name}")
        return _DEFAULTS[name]
    if raw == "":
        raise ValueError(f"{name}='' must be a non-negative integer (seconds)")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name}={raw!r} must be a non-negative integer (seconds)") from exc
    if value < 0:
        raise ValueError(f"{name}={value} must be >= 0 (seconds)")
    return value


def _seconds_to_schedule(seconds: int) -> str:
    """Convert a seconds value to the closest 'every Nm' / 'every Nh' string.

    Uses ceiling division so a non-multiple-of-60 input never produces a
    schedule that fires MORE often than the operator configured (90s →
    'every 2m', not 'every 1m'). Sub-minute inputs clamp to 'every 1m'
    because the schedule grammar has minute-level resolution.
    """
    if seconds % 3600 == 0 and seconds >= 3600:
        return f"every {seconds // 3600}h"
    # Ceiling division: -(-x // y) is the standard trick.
    minutes = max(1, -(-seconds // 60))
    return f"every {minutes}m"


_IW_SYNC_SCHEDULE_DEFAULT = INITIAL_WORKSPACE_SYNC_SCHEDULE_DEFAULT

# Sentinel distinguishing "key absent / YAML null" (use the default) from an
# explicit empty string (admin cleared → disable). get_value collapses both a
# missing key and a null value to its `default`, so we pass this unique object
# and only a real "" value read back from YAML reaches the disable branch.
_IW_SCHEDULE_UNSET = object()


def _iw_sync_schedule() -> str | None:
    """Resolve the Initial Workspace Template nightly auto-sync cadence
    (#622 Slice 3 PR-B).

    Read order:
      1. ``SCHEDULER_INITIAL_WORKSPACE_SCHEDULE`` env override
      2. instance.yaml ``initial_workspace.sync_schedule``
      3. default ``daily 03:30`` (offset from the marketplaces job at 03:00
         so the two nightly git-clone bursts don't stack)

    Returns ``None`` when the admin has explicitly cleared the schedule
    (``sync_schedule: ""`` in the overlay) — the documented "leave empty to
    disable auto-sync" contract — and ``build_jobs`` then omits the nightly
    job entirely. A key that is absent or null is treated as "never
    configured" and falls back to the default, so existing instances keep
    auto-sync on.

    Any non-empty value that fails ``is_valid_schedule`` falls back to the
    default — defensive, matching ``_seconds_to_schedule``'s posture — so a
    typo in the env / YAML never produces a schedule string ``is_table_due``
    would silently ignore. The scheduler re-derives its rows every minute
    (:func:`reconcile_tick`), so an edit applies within about a minute.
    """
    from src.scheduler import is_valid_schedule

    raw = os.environ.get("SCHEDULER_INITIAL_WORKSPACE_SCHEDULE", "").strip()
    if not raw:
        try:
            from app.instance_config import get_value

            yaml_val = get_value("initial_workspace", "sync_schedule", default=_IW_SCHEDULE_UNSET)
            if yaml_val is _IW_SCHEDULE_UNSET:
                # Key absent or null → never explicitly configured.
                return _IW_SYNC_SCHEDULE_DEFAULT
            raw = (yaml_val or "").strip() if isinstance(yaml_val, str) else ""
            if not raw:
                # Explicitly set to empty → admin disabled auto-sync.
                return None
        except Exception:
            logger.exception("scheduler: failed to read initial_workspace.sync_schedule")
            return _IW_SYNC_SCHEDULE_DEFAULT

    if raw and is_valid_schedule(raw):
        return raw
    if raw:
        logger.warning(
            "scheduler: invalid initial_workspace sync_schedule %r — falling back to %r",
            raw,
            _IW_SYNC_SCHEDULE_DEFAULT,
        )
    return _IW_SYNC_SCHEDULE_DEFAULT


def _extraction_schedule() -> str | None:
    """Resolve the document-extraction sweep's cadence (TCRD-226): a single
    instance-wide schedule (``extraction.schedule`` in the ``extraction:``
    config block, or ``SCHEDULER_EXTRACTION_SCHEDULE`` env override) applied
    independently to each SharePoint connection's own last-run stamp by
    ``POST /api/admin/sharepoint/extraction/run-due``.

    Off by default — unlike :func:`_iw_sync_schedule` above, there is no
    sensible default cadence to fall back to for a feature that is itself
    off by default (``extraction.enabled``), so
    absent/null/empty/invalid all mean "disabled" and ``build_jobs()``
    omits the scheduler row entirely.
    """
    from src.scheduler import is_valid_schedule

    raw = os.environ.get("SCHEDULER_EXTRACTION_SCHEDULE", "").strip()
    if not raw:
        try:
            from app.instance_config import get_value

            yaml_val = get_value("extraction", "schedule", default="")
            raw = (yaml_val or "").strip() if isinstance(yaml_val, str) else ""
        except Exception:
            logger.exception("scheduler: failed to read extraction.schedule")
            return None

    if not raw:
        return None
    if is_valid_schedule(raw):
        return raw
    logger.warning("scheduler: invalid extraction schedule %r — extraction sweep disabled", raw)
    return None


def _acl_sync_schedule() -> str:
    """every-Nh row for sharepoint-acl-sync (2026-08-31 plan, Task 2).

    Env > instance.yaml > default 4. Mirrors the ``acl_sync_interval_hours``
    switch without importing ``app.switches`` — the sidecar reads env +
    ``get_value`` only (same pattern as :func:`_extraction_schedule` above).
    Deliberately NOT folded into the smallest-tick ``min()`` in
    :func:`build_jobs` — hour-grain cadence needs no minute-tick constraint.
    """
    from app.instance_config import get_value
    from src.scheduler import is_valid_schedule

    raw = os.environ.get("AGNES_ACL_SYNC_INTERVAL_HOURS") or get_value("acl_sync", "interval_hours", default=4)
    try:
        hours = max(1, int(raw))
    except (TypeError, ValueError):
        hours = 4
    schedule = f"every {hours}h"
    return schedule if is_valid_schedule(schedule) else "every 4h"


def _support_sync_schedule() -> "str | None":
    """``every Nm`` row for ``support-sync``, or ``None`` when no tracker is
    configured.

    Off by default, same registration discipline as
    :func:`_conversation_export_schedule`: absent config means no scheduler
    row at all rather than a guessed cadence. The cadence is the operator's
    own ``support.retry_interval`` — this is the retry path, and the
    immediate sends are what decide how long a reporter actually waits.
    """
    try:
        from app import support_config
        from src.repositories import use_pg

        # Both credentials, and the backend. ONE predicate, shared with the
        # handler's own re-check, so the two cannot restate the condition
        # differently and drift — which is what #2669 is really about.
        #
        # Not the cutover: the handler's comment phase never consults one,
        # so an instance that lost its cutover still has deliverable
        # reporter follow-ups and needs this row to retry them. See
        # `support_config.outbound_can_reach_tracker`.
        #
        # `issue_reports` is Postgres-only (A3), so on a DuckDB instance the
        # handler can only skip — and a row that enqueues a job every
        # interval to be told that is a standing red mark for nothing. A
        # backend mismatch must not be attempted, the same reason
        # `_session_facets_schedule` gates on `use_pg()`.
        if not support_config.outbound_can_reach_tracker():
            return None
        if not use_pg():
            return None
        return _seconds_to_schedule(support_config.retry_interval_seconds())
    except Exception:
        logger.exception("scheduler: failed to read the support config")
        return None


def _support_pull_schedule() -> "str | None":
    try:
        from app import support_config
        from src.repositories import use_pg

        if not support_config.pull_can_run():
            return None
        if not use_pg():
            return None
        return _seconds_to_schedule(support_config.pull_interval_seconds())
    except Exception:
        logger.exception("scheduler: failed to read the support pull config")
        return None


def _conversation_export_schedule() -> str | None:
    """``every Nm``/``every Nh`` row for the ``conversation-export`` push-sink
    job (design 2026-09-08 §3.12, Task 11), or ``None`` when
    ``observability.conversation_export.endpoint`` is unset — the row is
    then omitted from :func:`build_jobs` entirely, mirroring
    :func:`_extraction_schedule`'s off-by-default registration discipline
    above: this is an opt-in feature, so absent config means no scheduler
    row at all, not a guessed default cadence.

    The handler itself (``app/worker/kinds_conversation_export.py``) ALSO
    re-checks the same config before doing any work — belt-and-braces
    against a stray/stale manual enqueue, same posture as
    ``_run_ducklake_maintenance``'s own backend re-check.
    """
    try:
        from app.instance_config import get_conversation_export_config

        config = get_conversation_export_config()
    except Exception:
        logger.exception("scheduler: failed to read observability.conversation_export config")
        return None
    if config is None:
        return None
    return _seconds_to_schedule(config["interval_minutes"] * 60)


def _session_facets_schedule(corpus: str) -> "str | None":
    """``every Nh``/``every Nm`` row for one facet-extraction corpus (design
    2026-09-14), or ``None`` when that corpus should not be scheduled at all.

    ``corpus`` is ``"analyst"`` (the ``session-processor:facets`` row, which
    POSTs the parametrized run-session-processor endpoint like every other
    session-pipeline processor) or ``"chat"`` (the ``session-facets`` enqueue
    row). Returns ``None`` when ``session_analysis`` is off, when this corpus
    is excluded from ``session_analysis.corpora``, or when the config cannot
    be read at all — so the row is OMITTED rather than emitted-and-no-oped,
    the same off-by-default registration discipline as
    :func:`_conversation_export_schedule` and :func:`_extraction_schedule`.

    Omitting matters more here than the usual "harmless unconditional
    enqueue" posture: an unregistered processor answers the analyst endpoint
    with a 400 on every tick, which would turn a feature nobody enabled into
    a permanent scheduler error in ``/admin/scheduler-runs``.

    Both handlers ALSO re-check the same config before doing any work
    (``services/session_processors/__init__.py`` simply omits the processor;
    ``app/worker/kinds_session_facets.py`` returns a ``"skipped"`` result) —
    belt-and-braces against a stray or manual trigger, exactly as the
    conversation-export sink does.
    """
    try:
        from app.instance_config import get_session_analysis_config

        cfg = get_session_analysis_config()
    except Exception:
        logger.exception("scheduler: failed to read session_analysis config")
        return None
    if cfg is None or corpus not in cfg["corpora"]:
        return None
    # `session_facets` is Postgres-only, so on a DuckDB app-state instance the
    # feature cannot run at all and neither row should be registered. The chat
    # job would at least skip cleanly, but the analyst row posts to the generic
    # run-session-processor endpoint — and `_build_registry` has already
    # swallowed the `RequiresPostgresBackend` raised while building the
    # processor, so that endpoint sees no processor and answers 400 "unknown
    # processor" every hour. A backend mismatch must fail as a typed 501 or not
    # be attempted; an hourly 400 in the audit log is neither.
    try:
        from src.repositories import use_pg

        if not use_pg():
            logger.info(
                "scheduler: session_analysis is enabled but the app-state backend is "
                "not Postgres — the feature is Postgres-only, so no %s row is registered",
                corpus,
            )
            return None
    except Exception:
        logger.exception("scheduler: failed to resolve the app-state backend")
        return None
    # `session_analysis.interval_minutes` is the operator-facing knob — it
    # sits in the same instance.yaml block as the switch that turns the
    # feature on, so enabling and pacing are one decision in one place
    # rather than a config key plus an environment variable. The env var
    # stays as an override for a deployment that needs to pace one instance
    # differently without editing its config, matching how every other
    # cadence in this file behaves.
    env_override = os.environ.get("SCHEDULER_SESSION_FACETS_INTERVAL", "").strip()
    if env_override:
        return _seconds_to_schedule(_read_positive_int("SCHEDULER_SESSION_FACETS_INTERVAL"))
    return _seconds_to_schedule(int(cfg["interval_minutes"]) * 60)


def _corporate_memory_improve_schedule() -> "str | None":
    try:
        from app.instance_config import get_memory_config
        from src.repositories import use_pg

        if not use_pg() or get_memory_config() is None:
            return None
    except Exception:
        logger.exception("scheduler: could not read corporate memory config; no corporate-memory-improve row")
        return None
    return _seconds_to_schedule(3600)


def _brain_pages_schedule(row: str, schedule: str) -> "str | None":
    try:
        from app.instance_config import get_memory_config
        from app.switches import switch_value
        from src.repositories import use_pg

        if not use_pg() or get_memory_config() is None or not switch_value("brain_pages"):
            return None
    except Exception:
        logger.exception("scheduler: could not read the brain pages settings; no %s row", row)
        return None
    return schedule


def _brain_pages_sync_schedule() -> "str | None":
    return _brain_pages_schedule("brain-pages-sync", _seconds_to_schedule(300))


def _brain_pages_settle_schedule() -> "str | None":
    return _brain_pages_schedule("brain-pages-settle", _seconds_to_schedule(120))


def _session_sensitivity_schedule() -> "str | None":
    try:
        from app.instance_config import get_session_sensitivity_config
        from src.repositories import use_pg

        if not use_pg() or get_session_sensitivity_config() is None:
            return None
    except Exception:
        logger.exception("scheduler: could not read session sensitivity config; no session-sensitivity-rate row")
        return None
    return _seconds_to_schedule(600)


def _corporate_memory_check_schedule() -> "str | None":
    try:
        from app.instance_config import get_memory_config
        from src.repositories import use_pg

        if not use_pg() or get_memory_config() is None:
            return None
    except Exception:
        logger.exception("scheduler: could not read corporate memory config; no corporate-memory-check row")
        return None
    return _seconds_to_schedule(600)


def _corporate_memory_recheck_schedule() -> "str | None":
    try:
        from app.instance_config import get_memory_config
        from src.repositories import use_pg

        if not use_pg() or get_memory_config() is None:
            return None
    except Exception:
        logger.exception("scheduler: could not read corporate memory config; no corporate-memory-recheck row")
        return None
    return _seconds_to_schedule(3600)


def _artifacts_expiry_reminders_schedule() -> "str | None":
    """``every 15m`` for ``artifacts-expiry-reminders`` on Postgres, else
    ``None`` (omitted on DuckDB).
    A fixed cadence: it bounds how late a reminder may be, and is not an
    operator knob."""
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no artifacts-expiry-reminders row")
        return None
    return "every 15m"


def _capability_evidence_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no capability-evidence row")
        return None
    return "every 6h"


def _directory_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no directory-sweep row")
        return None
    return "every 5m"


def _computers_idle_sweep_schedule() -> "str | None":
    try:
        from app.switches import switch_value
        from src.repositories import use_pg

        if not use_pg() or not switch_value("computers"):
            return None
    except Exception:
        logger.exception("scheduler: could not read the computers switch; no computers-idle-sweep row")
        return None
    return "every 5m"


def _render_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no render-sweep row")
        return None
    return "every 5m"


def _artifacts_access_ends_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no artifacts-access-ends row")
        return None
    return "every 5m"


def _artifact_visits_close_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no artifact-visits-close row")
        return None
    return "every 1m"


def _knowledge_import_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no knowledge-import-sweep row")
        return None
    return "every 1h"


def _artifact_event_sequence_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no artifact-event-sequence row")
        return None
    return "every 1m"


def _personal_agent_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no personal-agent-sweep row")
        return None
    return "every 1m"


def _agent_notify_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no agent-notify-sweep row")
        return None
    return "every 1m"


def _agent_task_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no agent-task-sweep row")
        return None
    return "every 1m"


def _workflow_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no workflow-sweep row")
        return None
    return "every 1m"


def _artifact_follow_maintenance_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no artifact-follow-maintenance row")
        return None
    return "every 1h"


def _artifact_thumbs_fill_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no artifact-thumbs-fill row")
        return None
    return "every 5m"


def _issue_connector_maintenance_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no issue-connector-maintenance row")
        return None
    return "every 1h"


def _certified_queries_check_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no certified-queries-check row")
        return None
    from src.semantic.certified_query_checks import check_schedule

    return check_schedule()


def _wallet_reconcile_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no wallet-reconcile row")
        return None
    return "every 1m"


def _push_maintenance_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no push-maintenance row")
        return None
    return "every 5m"


def _push_inbox_drain_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no push-inbox-drain row")
        return None
    return "every 1m"


def _knowledge_repository_relabel_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no knowledge-repository-relabel-sweep row")
        return None
    return "every 15m"


def _admin_queue_notifications_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no admin-queue-notifications row")
        return None
    return "every 5m"


def _activity_prewarm_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no activity-prewarm row")
        return None
    return "every 5m"


def _memory_question_asks_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no memory-question-asks row")
        return None
    return "cron 0 8 * * *"


def _new_agent_cleanup_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no new-agent-cleanup row")
        return None
    return "cron 30 3 * * *"


def _sharepoint_crawl_watch_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no sharepoint-crawl-watch row")
        return None
    return "every 1h"


def _document_source_sync_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no document-source-sync row")
        return None
    return "every 5m"


def _telemetry_identity_watch_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no telemetry-identity-watch row")
        return None
    return "every 1h"


def _document_reader_schedule() -> str | None:
    from src.ingest.document_source_config import available_document_source_types
    from src.repositories import use_pg

    try:
        return "every 1m" if use_pg() and available_document_source_types() else None
    except Exception:
        logger.exception("scheduler: unable to resolve document reader schedules")
        return None


def _data_app_jobs_due_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the backend; no data-app-jobs-due row")
        return None
    return "every 1m"


_SERVICE_ACCOUNT_TOKEN_EXPIRY_SCHEDULE = "daily 06:50"


def _service_account_token_expiry_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no service-account-token-expiry row")
        return None
    return _SERVICE_ACCOUNT_TOKEN_EXPIRY_SCHEDULE


def _sharepoint_origin_classify_schedule() -> "str | None":
    try:
        from src.repositories import use_pg
        from src.sharepoint_access import read_model

        if not use_pg() or read_model.current() != "document":
            return None
    except Exception:
        logger.exception("scheduler: could not tell the read model; no sharepoint-origin-classify row")
        return None
    return "every 10m"


def _sharepoint_freshness_dispatch_schedule() -> "str | None":
    try:
        from src.repositories import sharepoint_drive_sync_repo, use_pg

        if not use_pg() or not sharepoint_drive_sync_repo().any_managed_drive():
            return None
    except Exception:
        logger.exception("scheduler: could not tell whether a drive is managed; no sp-freshness-dispatch row")
        return None
    return "every 5m"


def _agent_job_deliveries_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no agent-job-deliveries row")
        return None
    return "every 1m"


def _ontology_auto_proposal_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no ontology-auto-proposal row")
        return None
    return "every 1h"


def _graph_extraction_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no graph-extraction-sweep row")
        return None
    return "every 10m"


def _graph_record_reconcile_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no graph-record-reconcile row")
        return None
    return "every 1h"


def _voice_call_sweep_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no voice-call-sweep row")
        return None
    return "every 1m"


def _wallet_catalog_sync_schedule() -> "str | None":
    try:
        from app.switches import switch_value
        from src.repositories import use_pg

        if not use_pg() or not switch_value("wallet"):
            return None
    except Exception:
        logger.exception("scheduler: could not read the wallet switch; no wallet-catalog-sync row")
        return None
    from src.wallet import catalog

    return f"every {int(catalog.CATALOG_SYNC_INTERVAL.total_seconds() // 3600)}h"


def _artifacts_usage_telemetry_schedules() -> "tuple[str, str] | None":
    """``(flush, daily)`` schedules for workspace usage telemetry on
    Postgres, else ``None`` (omitted, same discipline as
    :func:`_artifacts_expiry_reminders_schedule`). Fixed cadences from the
    spec (2026-09-26 §2 "Pipeline"): the flush every minute, the daily
    summary at 00:15 UTC for the previous UTC day. Both handlers read
    ``artifacts.usage_telemetry.enabled`` live on every tick, so the rows
    need no restart when an admin turns the feature on."""
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no artifacts usage-telemetry rows")
        return None
    return "every 1m", "daily 00:15"


def _product_events_schedules() -> "tuple[str, str, str | None] | None":
    try:
        from src.product_events import emit
        from src.product_events.sink import settings
        from src.repositories import use_pg

        if not use_pg():
            return None
        flush_interval_s = int(settings()["flush_interval_s"])
        recording = emit.enabled()
    except Exception:
        logger.exception("scheduler: could not read the product events settings; no product-events rows")
        return None
    return f"every {max(1, flush_interval_s // 60)}m", "daily 02:10", "every 10m" if recording else None


def _ops_export_schedule() -> "str | None":
    try:
        from src.repositories import ops_export_repo, use_pg

        if not use_pg():
            return None
        provisioned = ops_export_repo().is_provisioned()
    except Exception:
        logger.exception("scheduler: could not read the ops export state; no ops-export row")
        return None
    return "every 1h" if provisioned else None


def _instance_mirror_schedule() -> "str | None":
    try:
        from src.instance_mirror import settings as mirror_settings

        if not mirror_settings.configured():
            return None
        interval = int(mirror_settings.settings()["interval_minutes"])
    except Exception:
        logger.exception("scheduler: could not read the instance mirror settings; no instance-mirror-sync row")
        return None
    return f"every {interval}m"


def _session_topics_schedule() -> "str | None":
    """``every Nh``/``every Nm`` row for the ``session-topics-assign`` job
    (design 2026-09-16), or ``None`` when clustering is off.

    Only ONE row, for the assign kind. The fit (``session-topics-fit``) is
    job-chained from the assign tick (``app.worker.kinds_session_topics
    .run_assign`` enqueues it under a fixed idempotency key once it decides a
    refit is due — no active run, a stale run, or drift over threshold)
    rather than cron'd on its own cadence: the refit trigger is measured
    state, not a schedule guessed in advance. Mirrors ``distribution-mirror``
    's event-chained shape (``app/worker/kinds.py``).

    Returns ``None`` — the row OMITTED rather than emitted-and-no-oped — when
    ``session_analysis.clustering`` is off, same off-by-default registration
    discipline as :func:`_session_facets_schedule` and
    :func:`_conversation_export_schedule`. The handler itself
    (``app/worker/kinds_session_topics.py``) also re-checks the same config
    before doing any work, belt-and-braces against a stray/manual enqueue,
    exactly as those two features' handlers do.

    Cadence is ``SCHEDULER_SESSION_TOPICS_INTERVAL`` (default hourly) — a
    dedicated knob, not ``session_analysis.interval_minutes``, which paces a
    different job (facet extraction) over a different read of the corpus.
    """
    try:
        from app.instance_config import get_session_analysis_clustering_config

        cfg = get_session_analysis_clustering_config()
    except Exception:
        logger.exception("scheduler: failed to read session_analysis.clustering config")
        return None
    if cfg is None:
        return None
    return _seconds_to_schedule(_read_positive_int("SCHEDULER_SESSION_TOPICS_INTERVAL"))


def _session_failure_issues_schedule() -> "str | None":
    try:
        from app.instance_config import get_session_analysis_failure_issues_config
        from src.repositories import use_pg

        if not use_pg() or get_session_analysis_failure_issues_config() is None:
            return None
    except Exception:
        logger.exception("scheduler: failed to read session_analysis.failure_issues config")
        return None
    return "daily 06:30"


def _session_data_requests_schedule() -> "str | None":
    try:
        from app.instance_config import get_session_analysis_config
        from src.repositories import use_pg

        if not use_pg() or get_session_analysis_config() is None:
            return None
    except Exception:
        logger.exception("scheduler: failed to read the session-analysis Data Requests config")
        return None
    return "daily 06:45"


def _issue_triage_sweep_schedule() -> "str | None":
    try:
        from app.switches import switch_value
        from src.repositories import use_pg

        if not use_pg():
            return None
        triage_on = bool(switch_value("issue_triage"))
    except Exception:
        logger.exception("scheduler: failed to read the issue_triage switch")
        return None
    return "every 10m" if triage_on else "every 1h"


def _session_topic_findings_schedule() -> "str | None":
    try:
        from app.instance_config import get_session_analysis_findings_config
        from src.repositories import use_pg

        if not use_pg() or get_session_analysis_findings_config() is None:
            return None
    except Exception:
        logger.exception("scheduler: failed to read session_analysis.findings config")
        return None
    return "daily 07:00"


def _corpus_chunks_embed_schedule() -> "str | None":
    try:
        from src.ingest.embeddings import embedding_source_available

        installed = embedding_source_available()
    except Exception:
        logger.exception("scheduler: could not tell whether the embeddings extra is installed")
        return None
    return "every 15m" if installed else None


def _collections_search_mirror_schedule() -> "str | None":
    try:
        from src.repositories import use_pg

        if not use_pg():
            return None
    except Exception:
        logger.exception("scheduler: could not tell the app-state backend; no collections-search-mirror row")
        return None
    return "every 15m"


#: Daily, off-peak. See :func:`_subscription_renewal_schedule` for why this
#: sweep has a default cadence where the extraction sweep above has none.
_SUBSCRIPTION_RENEWAL_SCHEDULE_DEFAULT = "daily 04:30"


def _sharepoint_webhook_feature_enabled() -> bool:
    """Whether this instance runs the Graph change-notification receiver —
    ``sharepoint.enabled``, with ``AGNES_SHAREPOINT_ENABLED``
    winning (the order ``app.instance_config.feature_enabled`` itself uses).

    Wrapped rather than called directly so a missing/unreadable
    ``instance.yaml`` — a normal state for the scheduler container on some
    deployments — reads as "off" instead of taking ``build_jobs()`` down
    with a traceback. Same defensive shape as ``_extraction_schedule``.
    """
    try:
        from app.instance_config import feature_enabled

        return bool(feature_enabled("sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False))
    except Exception:
        logger.exception("scheduler: failed to read sharepoint.enabled")
        return False


def _subscription_renewal_schedule() -> str | None:
    """Resolve the SharePoint Graph subscription renewal sweep's cadence.

    Graph expires a drive change-notification subscription (30-day ceiling;
    ``connectors/sharepoint/subscriptions.py`` asks for 25 days and renews
    inside 72h of expiry), so near-real-time crawling needs a clock of its
    own — this one, driving
    ``POST /api/admin/sharepoint/subscriptions/run-due``.

    Unlike :func:`_extraction_schedule` there IS a sensible default
    (``daily 04:30``): the cadence is not a policy choice an operator makes,
    it is what the 25-day/72h expiry math requires, and a renewal sweep that
    silently never runs costs the subscriptions themselves. So the switch
    here is the FEATURE flag, not the schedule — the row exists whenever
    ``sharepoint.enabled`` is on (the same flag gating the receiver
    route, since a subscription with no live receiver is pointless) — and
    ``SCHEDULER_SUBSCRIPTION_RENEWAL_SCHEDULE`` only re-times it. An invalid
    override falls back to the default rather than disabling the sweep, the
    opposite of the extraction sweep's choice and for the same reason the
    default exists at all.
    """
    from src.scheduler import is_valid_schedule

    if not _sharepoint_webhook_feature_enabled():
        return None
    raw = os.environ.get("SCHEDULER_SUBSCRIPTION_RENEWAL_SCHEDULE", "").strip()
    if raw and is_valid_schedule(raw):
        return raw
    if raw:
        logger.warning(
            "scheduler: invalid subscription renewal schedule %r — falling back to %r",
            raw,
            _SUBSCRIPTION_RENEWAL_SCHEDULE_DEFAULT,
        )
    return _SUBSCRIPTION_RENEWAL_SCHEDULE_DEFAULT


def resolved_tick_seconds() -> int:
    """Read + validate SCHEDULER_TICK_SECONDS in isolation (test helper)."""
    return _read_positive_int("SCHEDULER_TICK_SECONDS")


def resolved_startup_grace_seconds() -> int:
    """Read SCHEDULER_STARTUP_GRACE_SECONDS (default 60).

    Sleep duration between scheduler startup and the first tick. Mitigates
    the "post-deploy contention burst" where the scheduler's "everything
    is due" first tick (5+ paralle HTTP POSTs against the just-restarted
    app) overlaps the app's own startup ``cache_warmup`` job, doubling
    disk I/O on the host's boot disk and dropping concurrent parquet
    downloads from ~3 MB/s to ~1 MB/s for the duration of the burst.
    """
    return _read_non_negative_int("SCHEDULER_STARTUP_GRACE_SECONDS")


def resolved_bq_metadata_initial_offset_seconds(rng=None) -> int:
    """Random startup-jitter for ``bq-metadata-refresh``.

    Returns a value in ``[0, BQ_METADATA_INITIAL_OFFSET_MAX_SECONDS]``
    that the run loop uses to fake a recent ``last_run`` for the
    ``bq-metadata-refresh`` job at startup. With ``last_run = now - jitter``
    and the default 4 h interval, the first refresh fires
    ``interval - jitter`` seconds after the startup grace finishes
    (≈ 3 h 45 m to 4 h). This intentionally suppresses an immediate
    refresh on every container start — the app's own ``cache_warmup``
    already populates the persistent cache at startup, so a duplicate
    refresh from the scheduler would just compete for disk I/O while
    adding nothing.

    ``rng`` injectable for deterministic tests.
    """
    import random as _random

    cap = int(
        os.environ.get(
            "SCHEDULER_BQ_METADATA_INITIAL_OFFSET_MAX_SECONDS",
            "900",
        )
    )
    if cap <= 0:
        return 0
    r = rng or _random.Random()
    return r.randint(0, cap)


def _agent_schedules_enabled() -> bool:
    """Whether the ``agents:run-due`` sweep row is included in
    ``build_jobs()`` (agent-schedules design,
    docs/superpowers/specs/2026-08-17-agent-schedules-design.md).

    Default ON — a boolean toggle, not one of the interval-seconds knobs
    above, so it follows the codebase's existing default-on boolean-env
    convention (``AGNES_DB_SELF_HEAL``, ``EGRESS_BLOCK_PRIVATE``) rather
    than ``_read_positive_int``. Set ``SCHEDULER_AGENT_SCHEDULES=0`` (or
    ``false``/``no``) to disable the sweep on an instance that doesn't want
    scheduled agent runs firing.
    """
    return os.environ.get("SCHEDULER_AGENT_SCHEDULES", "1").strip().lower() not in ("0", "false", "no")


# Wave-2B job-queue migration (Task 6), plus ``ducklake-maintenance`` (wave-2G
# Task 5). These scheduler rows no longer run their work synchronously inside
# the scheduler's HTTP call — they POST
# an enqueue request to ``/api/jobs`` (see ``app/api/jobs.py``) and return
# immediately; a worker process picks the job up and does the actual work
# out-of-band. ``idempotency_key`` is a fixed per-kind string (not per-tick)
# so a second enqueue before the previous run finished is deduped by
# ``JobsRepository.enqueue`` instead of piling up duplicate queued rows.
# Full queued-vs-stays-HTTP classification of every scheduler row:
# docs/jobs-classification.md.
_ENQUEUE_BODIES: dict[str, dict[str, str]] = {
    "monitoring-sweep": {"kind": "monitoring-sweep", "idempotency_key": "monitoring-sweep"},
    "data-refresh": {"kind": "data-refresh", "idempotency_key": "sync"},
    "marketplaces": {"kind": "marketplaces-sync", "idempotency_key": "marketplaces-sync"},
    "session-collector": {"kind": "session-collector", "idempotency_key": "session-collector"},
    # wave-2G Task 5: DuckLake merge/expire/cleanup/VACUUM maintenance pass.
    # The handler itself (app/worker/kinds.py::_run_ducklake_maintenance)
    # no-ops when analytics.backend != "ducklake", so this row is enqueued
    # unconditionally — harmless on a legacy-backend instance.
    "ducklake-maintenance": {"kind": "ducklake-maintenance", "idempotency_key": "ducklake-maintenance"},
    "jobs-prune": {"kind": "jobs-prune", "idempotency_key": "jobs-prune"},
    "usage-turn-days-check": {"kind": "usage-turn-days-check", "idempotency_key": "usage-turn-days-check"},
    "usage-days-apply": {"kind": "usage-days-apply", "idempotency_key": "usage-days-apply"},
    "usage-days-build": {"kind": "usage-days-build", "idempotency_key": "usage-days-build"},
    "usage-days-check": {"kind": "usage-days-check", "idempotency_key": "usage-days-check"},
    "brain-test-cleanup": {"kind": "brain-test-cleanup", "idempotency_key": "brain-test-cleanup"},
    "extraction-runs-prune": {"kind": "extraction-runs-prune", "idempotency_key": "extraction-runs-prune"},
    "session-sensitivity-rate": {"kind": "session-sensitivity-rate", "idempotency_key": "session-sensitivity-rate"},
    # Jira organizations dimension. Daily rather than interval-driven: organization
    # names and detail fields change on a scale of weeks, and the refresh costs one
    # API request per organization. The handler no-ops when Jira is unconfigured, so
    # this row is harmless on an instance without Jira ingest.
    "jira-org-refresh": {"kind": "jira-org-refresh", "idempotency_key": "jira-org-refresh"},
    # 2026-08-30 plan, Task 4: SharePoint ACL mirroring's nightly sweep. The
    # handler (connectors/sharepoint/acl_sync.py::run_acl_sync) no-ops when
    # the sharepoint switch is false, so this row is harmless on an instance
    # that hasn't turned the feature on — same posture as
    # ducklake-maintenance/jira-org-refresh above.
    "sharepoint-acl": {"kind": "sharepoint-acl-sync", "idempotency_key": "sharepoint-acl-sync"},
    # design 2026-09-08 §3.12, Task 11: conversation-corpus export push
    # sink. The handler (app/worker/kinds_conversation_export.py) no-ops
    # when observability.conversation_export.endpoint is unset, when the
    # content-export policy excludes workload chat, or on a DuckDB-backed
    # instance — same harmless-unconditional-enqueue posture as
    # ducklake-maintenance above. This row itself is registered only when
    # an endpoint IS configured (see _conversation_export_schedule below),
    # unlike ducklake-maintenance/sharepoint-acl, which enqueue
    # unconditionally and rely solely on the handler's own no-op.
    "conversation-export": {
        "kind": "conversation-export",
        "idempotency_key": "conversation-export",
    },
    # The outbound support mirror's retry half. The write paths deliver
    # immediately; this picks up whatever they did not finish. Registered only
    # when a tracker is configured AND the app-state backend is Postgres (see
    # _support_sync_schedule); the handler re-checks both itself.
    "support-sync": {"kind": "support-sync", "idempotency_key": "support-sync"},
    "support-pull": {"kind": "support-pull", "idempotency_key": "support-pull"},
    # design 2026-09-14: chat-corpus conversation facet extraction. The
    # handler (app/worker/kinds_session_facets.py) no-ops when
    # session_analysis is off, when the chat corpus is excluded, or on a
    # DuckDB-backed instance. Like conversation-export above, this row is
    # registered only when the feature IS on (see _session_facets_schedule)
    # rather than enqueued unconditionally.
    "session-facets": {
        "kind": "session-facets",
        "idempotency_key": "session-facets",
    },
    "corporate-memory-improve": {
        "kind": "corporate-memory-improve",
        "idempotency_key": "corporate-memory-improve",
    },
    "brain-pages-sync": {
        "kind": "brain-pages-sync",
        "idempotency_key": "brain-pages-sync",
    },
    "brain-pages-settle": {
        "kind": "brain-pages-settle",
        "idempotency_key": "brain-pages-settle",
    },
    "corporate-memory-check": {
        "kind": "corporate-memory-check",
        "idempotency_key": "corporate-memory-check",
    },
    "corporate-memory-recheck": {
        "kind": "corporate-memory-recheck",
        "idempotency_key": "corporate-memory-recheck",
    },
    # design 2026-09-16: conversation-topic clustering, assign half. The
    # handler (app/worker/kinds_session_topics.py::run_assign) no-ops when
    # session_analysis.clustering is off, the embeddings extra is absent, or
    # on a DuckDB-backed instance. Like session-facets above, this row is
    # registered only when clustering IS on (see _session_topics_schedule)
    # rather than enqueued unconditionally.
    "session-topics-assign": {
        "kind": "session-topics-assign",
        "idempotency_key": "session-topics-assign",
    },
    "session-failure-issues": {
        "kind": "session-failure-issues",
        "idempotency_key": "session-failure-issues",
    },
    "session-data-requests": {
        "kind": "session-data-requests",
        "idempotency_key": "session-data-requests",
    },
    "issue-triage-sweep": {
        "kind": "issue-triage-sweep",
        "idempotency_key": "issue-triage-sweep",
    },
    "session-topic-findings": {
        "kind": "session-topic-findings",
        "idempotency_key": "session-topic-findings",
    },
    "corpus-chunks-embed": {
        "kind": "corpus-chunks-embed",
        "idempotency_key": "corpus-chunks-embed",
    },
    "collections-search-mirror": {
        "kind": "collections-search-mirror",
        "idempotency_key": "collections-search-mirror",
    },
    # Artifact expiry reminders (spec 2026-09-26 §1). Postgres only — the
    # notice outbox is a Postgres-only table; the handler also no-ops while
    # `artifacts.enabled` is off, which it reads live on every tick.
    "artifacts-expiry-reminders": {
        "kind": "artifacts-expiry-reminders",
        "idempotency_key": "artifacts-expiry-reminders",
    },
    "artifacts-prepare": {
        "kind": "artifacts-prepare",
        "idempotency_key": "artifacts-prepare",
    },
    "capability-evidence": {
        "kind": "capability-evidence",
        "idempotency_key": "capability-evidence",
    },
    "directory-sweep": {
        "kind": "directory-sweep",
        "idempotency_key": "directory-sweep",
    },
    "computers-idle-sweep": {
        "kind": "computers-idle-sweep",
        "idempotency_key": "computers-idle-sweep",
    },
    "render-sweep": {
        "kind": "render-sweep",
        "idempotency_key": "render-sweep",
    },
    "artifacts-access-ends": {
        "kind": "artifacts-access-ends",
        "idempotency_key": "artifacts-access-ends",
    },
    "artifact-visits-close": {
        "kind": "artifact-visits-close",
        "idempotency_key": "artifact-visits-close",
    },
    "knowledge-import-sweep": {
        "kind": "knowledge-import-sweep",
        "idempotency_key": "knowledge-import-sweep",
    },
    "artifact-event-sequence": {
        "kind": "artifact-event-sequence",
        "idempotency_key": "artifact-event-sequence",
    },
    "artifact-follow-maintenance": {
        "kind": "artifact-follow-maintenance",
        "idempotency_key": "artifact-follow-maintenance",
    },
    "artifact-thumbs-fill": {
        "kind": "artifact-thumbs-fill",
        "idempotency_key": "artifact-thumbs-fill",
    },
    "issue-connector-maintenance": {
        "kind": "issue-connector-maintenance",
        "idempotency_key": "issue-connector-maintenance",
    },
    "personal-agent-sweep": {
        "kind": "personal-agent-sweep",
        "idempotency_key": "personal-agent-sweep",
    },
    "agent-notify-sweep": {
        "kind": "agent-notify-sweep",
        "idempotency_key": "agent-notify-sweep",
    },
    "agent-task-sweep": {
        "kind": "agent-task-sweep",
        "idempotency_key": "agent-task-sweep",
    },
    "workflow-sweep": {
        "kind": "workflow-sweep",
        "idempotency_key": "workflow-sweep",
    },
    "workflow-event-deliveries": {
        "kind": "workflow-event-deliveries",
        "idempotency_key": "workflow-event-deliveries",
    },
    "certified-queries-check": {
        "kind": "certified-queries-check",
        "idempotency_key": "certified-queries-check",
    },
    "wallet-reconcile": {
        "kind": "wallet-reconcile",
        "idempotency_key": "wallet-reconcile",
    },
    "knowledge-repository-relabel-sweep": {
        "kind": "knowledge-repository-relabel-sweep",
        "idempotency_key": "knowledge-repository-relabel-sweep",
    },
    "push-maintenance": {
        "kind": "push-maintenance",
        "idempotency_key": "push-maintenance",
    },
    "push-inbox-drain": {
        "kind": "push-inbox-drain",
        "idempotency_key": "push-inbox-drain",
    },
    "admin-queue-notifications": {
        "kind": "admin-queue-notifications",
        "idempotency_key": "admin-queue-notifications",
    },
    "activity-prewarm": {
        "kind": "activity-prewarm",
        "idempotency_key": "activity-prewarm",
    },
    "memory-question-asks": {
        "kind": "memory-question-asks",
        "idempotency_key": "memory-question-asks",
    },
    "new-agent-cleanup": {
        "kind": "new-agent-cleanup",
        "idempotency_key": "new-agent-cleanup",
    },
    "sharepoint-origin-classify": {
        "kind": "sharepoint-origin-classify",
        "idempotency_key": "sharepoint-origin-classify",
    },
    "sp-freshness-dispatch": {
        "kind": "sp-freshness-dispatch",
        "idempotency_key": "sp-freshness-dispatch",
    },
    "sharepoint-crawl-watch": {
        "kind": "sharepoint-crawl-watch",
        "idempotency_key": "sharepoint-crawl-watch",
    },
    "document-source-sync": {
        "kind": "document-source-sync",
        "idempotency_key": "document-source-sync",
    },
    "telemetry-identity-watch": {
        "kind": "telemetry-identity-watch",
        "idempotency_key": "telemetry-identity-watch",
    },
    "service-account-token-expiry": {
        "kind": "service-account-token-expiry",
        "idempotency_key": "service-account-token-expiry",
    },
    "data-app-jobs-due": {
        "kind": "data-app-jobs-due",
        "idempotency_key": "data-app-jobs-due",
    },
    "wallet-catalog-sync": {
        "kind": "wallet-catalog-sync",
        "idempotency_key": "wallet-catalog-sync",
    },
    "agent-job-deliveries": {
        "kind": "agent-job-deliveries",
        "idempotency_key": "agent-job-deliveries",
    },
    "service-problem-posts": {
        "kind": "service-problem-posts",
        "idempotency_key": "service-problem-posts",
    },
    "agent-job-sweep": {
        "kind": "agent-job-sweep",
        "idempotency_key": "agent-job-sweep",
    },
    "ontology-auto-proposal": {
        "kind": "ontology-auto-proposal",
        "idempotency_key": "ontology-auto-proposal",
    },
    "graph-extraction-sweep": {
        "kind": "graph-extraction-sweep",
        "idempotency_key": "graph-extraction-sweep",
    },
    "graph-record-reconcile": {
        "kind": "graph-record-reconcile",
        "idempotency_key": "graph-record-reconcile",
    },
    "voice-call-sweep": {
        "kind": "voice-call-sweep",
        "idempotency_key": "voice-call-sweep",
    },
    # Workspace usage telemetry (spec 2026-09-26 §2). Postgres only — the
    # outbox is a Postgres-only table; both handlers no-op while
    # `artifacts.usage_telemetry.enabled` is off, read live on every tick.
    "artifacts-usage-telemetry-flush": {
        "kind": "artifacts-usage-telemetry-flush",
        "idempotency_key": "artifacts-usage-telemetry-flush",
    },
    "artifacts-usage-daily": {
        "kind": "artifacts-usage-daily",
        "idempotency_key": "artifacts-usage-daily",
    },
    "product-events-flush": {
        "kind": "product-events-flush",
        "idempotency_key": "product-events-flush",
    },
    "product-events-prune": {
        "kind": "product-events-prune",
        "idempotency_key": "product-events-prune",
    },
    "product-events-unfinished-turns": {
        "kind": "product-events-unfinished-turns",
        "idempotency_key": "product-events-unfinished-turns",
    },
    "ops-export": {
        "kind": "ops-export",
        "idempotency_key": "ops-export",
    },
    "instance-mirror-sync": {
        "kind": "instance-mirror-sync",
        "idempotency_key": "instance-mirror-sync",
    },
}

# HTTP timeout for a ``/api/jobs`` enqueue call. Short on purpose: enqueueing
# just inserts a row and returns 202 — the work no longer runs inside this
# HTTP call, so there's no reason to hold the long timeouts (120s-900s) the
# old synchronous endpoints needed.
_ENQUEUE_TIMEOUT_SEC = 30

JobRow = tuple[str, str, str, str, int]
EnqueueJobRow = tuple[str, str, str, str, int, dict[str, str]]


def build_jobs() -> list[JobRow | EnqueueJobRow]:
    """Build the JOBS list from env, applying defaults and validation.

    Tuple shape: (name, schedule_string, endpoint, method, http_timeout_sec)
    for HTTP-executed jobs, with an optional 6th element
    (json_body: dict) for jobs that enqueue via ``POST /api/jobs`` instead
    of running synchronously — see ``_ENQUEUE_BODIES`` above.
    Marketplaces stays hardcoded — promoting it to env is out of #77 scope.
    """
    refresh = _read_positive_int("SCHEDULER_DATA_REFRESH_INTERVAL")
    health = _read_positive_int("SCHEDULER_HEALTH_CHECK_INTERVAL")
    scripts = _read_positive_int("SCHEDULER_SCRIPT_RUN_INTERVAL")
    sess = _read_positive_int("SCHEDULER_SESSION_COLLECTOR_INTERVAL")
    usage = _read_positive_int("SCHEDULER_USAGE_PROCESSOR_INTERVAL")
    bqmeta = _read_positive_int("SCHEDULER_BQ_METADATA_REFRESH_INTERVAL")
    semsrc = _read_positive_int("SCHEDULER_SEMANTIC_SOURCES_REFRESH_INTERVAL")
    usageprune = _read_positive_int("SCHEDULER_USAGE_PRUNE_INTERVAL")
    jirasla = _read_positive_int("SCHEDULER_JIRA_SLA_POLL_INTERVAL")
    jiraconsis = _read_positive_int("SCHEDULER_JIRA_CONSISTENCY_INTERVAL")
    kpkg = _read_positive_int("SCHEDULER_KNOWLEDGE_PACKAGING_INTERVAL")
    kdig = _read_positive_int("SCHEDULER_KNOWLEDGE_DIGESTS_INTERVAL")
    reap = _read_positive_int("SCHEDULER_DATA_APP_REAP_INTERVAL")
    tick = _read_positive_int("SCHEDULER_TICK_SECONDS")
    smallest = min(
        refresh,
        health,
        scripts,
        sess,
        usage,
        bqmeta,
        semsrc,
        usageprune,
        jirasla,
        jiraconsis,
        kpkg,
        kdig,
        reap,
    )
    if tick > smallest:
        raise ValueError(
            f"SCHEDULER_TICK_SECONDS={tick} must be <= the smallest job "
            f"interval ({smallest}s) so jobs don't consistently miss their "
            f"cadence by up to one tick"
        )
    jobs: list[JobRow | EnqueueJobRow] = [
        (
            "data-refresh",
            _seconds_to_schedule(refresh),
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["data-refresh"],
        ),
        ("health-check", _seconds_to_schedule(health), "/api/health", "GET", 30),
        ("script-runner", _seconds_to_schedule(scripts), "/api/scripts/run-due", "POST", 600),
        (
            "marketplaces",
            "daily 03:00",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["marketplaces"],
        ),
        # Offset from every other daily row so none of them fire on the same tick:
        # `marketplaces` 03:00, `initial-workspace` 03:30, `store-blocked-purge` 04:00,
        # `ducklake-maintenance` 04:30. Sharing 04:30 with ducklake-maintenance was the
        # actual hazard, not a cosmetic one: both are LIGHT-lane and the worker runs
        # exactly `_LIGHT_CONCURRENCY = 2` light slots, so a minutes-long sweep next to
        # the maintenance pass occupies both and stalls `webhook-deliver` /
        # `agent_response` for the window (Devin Review on #1274). A fixed daily
        # schedule rather than an interval env var on purpose — an interval would have
        # to join the `smallest` min() above and constrain SCHEDULER_TICK_SECONDS for a
        # job that needs no precision at all.
        (
            "jira-org-refresh",
            "daily 05:00",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["jira-org-refresh"],
        ),
        (
            "session-collector",
            _seconds_to_schedule(sess),
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["session-collector"],
        ),
        # session-pipeline processors — independent loops, each invoked on
        # its own cadence via the parametrized run-session-processor endpoint.
        # Adding a third processor in the future is one line here + one entry
        # in services/session_processors/__init__.py registry.
        (
            "session-processor:usage",
            _seconds_to_schedule(usage),
            "/api/admin/run-session-processor?processor=usage",
            "POST",
            300,
        ),
        # v30: TTL purge of blocked-bundle bytes. Cheap (just rmtree
        # + UPDATE), runs once daily at 04:00 UTC so the spike is
        # visible in audit_log without competing with the marketplaces
        # job at 03:00. Endpoint reads guardrails.blocked_bundle_ttl_days
        # from instance.yaml and short-circuits when set to 0.
        ("store-blocked-purge", "daily 04:00", "/api/admin/run-blocked-purge", "POST", 600),
        # B8: retention-based audit_log pruning. Cheap (one indexed DELETE),
        # runs once daily at 05:30 UTC — offset from the other nightly rows
        # (marketplaces 03:00, initial-workspace 03:30, store-blocked-purge
        # 04:00, ducklake-maintenance 04:30, jira-org-refresh/store-lint-audit
        # 05:00) so none of them fire on the same tick. Endpoint reads
        # audit.retention_days from instance.yaml and short-circuits when
        # set to 0 (default 365). Short 60s timeout — a single DELETE.
        ("audit-prune", "daily 05:30", "/api/admin/run-audit-prune", "POST", 60),
        # Track E3 Slice 1: generalized per-trail retention sweep for
        # sync_history / llm_usage / agent_scope_snapshots — the other
        # unbounded trails alongside audit_log. Offset 15 min after
        # audit-prune so the two DELETE-only jobs never share a tick. Every
        # trail defaults to retention_days=0 (keep forever), so on a
        # freshly-installed instance this job runs and prunes nothing.
        # Endpoint reads retention.{sync_history,llm_usage,
        # agent_scope_snapshots}_days from instance.yaml. Short 60s
        # timeout — a handful of indexed DELETEs.
        ("retention-prune", "daily 05:45", "/api/admin/run-retention-prune", "POST", 60),
        # wave-2G Task 5: DuckLake merge_adjacent_files/expire_snapshots/
        # cleanup_old_files/VACUUM pass (app/worker/kinds.py::
        # _run_ducklake_maintenance). Offset 30 min after the 04:00 store
        # purge so the two nightly maintenance passes don't stack. LIGHT
        # lane, enqueued unconditionally — the handler itself no-ops when
        # analytics.backend != "ducklake" (see docs/jobs-classification.md).
        (
            "ducklake-maintenance",
            "daily 04:30",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["ducklake-maintenance"],
        ),
        (
            "jobs-prune",
            "every 1h",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["jobs-prune"],
        ),
        (
            "usage-turn-days-check",
            "every 30m",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["usage-turn-days-check"],
        ),
        (
            "usage-days-apply",
            "every 1m",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["usage-days-apply"],
        ),
        (
            "usage-days-build",
            "every 5m",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["usage-days-build"],
        ),
        (
            "usage-days-check",
            "daily 03:20",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["usage-days-check"],
        ),
        (
            "brain-test-cleanup",
            "daily 02:40",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["brain-test-cleanup"],
        ),
        (
            "extraction-runs-prune",
            "every 1h",
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["extraction-runs-prune"],
        ),
        # 2026-08-31 plan, Task 2: SharePoint ACL mirroring's sync
        # (connectors/sharepoint/acl_sync.py::run_acl_sync), now hours-scale
        # rather than a fixed daily row — the source-side revocation window
        # this bounds (spec §5.2/§5.3, Q7 ratified MUST NOT) is the interval
        # itself, so a slower default (daily) leaves rights live too long
        # after they are revoked upstream. `_acl_sync_schedule()` resolves
        # `every Nh` from the `acl_sync.interval_hours` switch (default 4h;
        # `AGNES_ACL_SYNC_INTERVAL_HOURS` overrides). The handler no-ops when
        # the sharepoint switch is false, so this row is harmless on an
        # instance that hasn't turned the feature on.
        (
            "sharepoint-acl",
            _acl_sync_schedule(),
            "/api/jobs",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
            _ENQUEUE_BODIES["sharepoint-acl"],
        ),
        # Stuck-review reaper (#7). A submission stays at
        # status='pending_llm' until the BackgroundTasks worker writes
        # a verdict. If the worker crashes, the row sits forever. Run
        # every 15 minutes; reap_stuck_llm_reviews flips rows older
        # than guardrails.stuck_review_grace_seconds (default 1800)
        # to review_error so admin can retry. Cheap (one indexed
        # SELECT + N small UPDATEs); short timeout sufficient.
        ("store-reap-stuck-reviews", "every 15m", "/api/admin/run-reap-stuck-reviews", "POST", 60),
        # Semantic-layer auto-draft sweep (semantic-phase5 wave 2): drafts a
        # semantic model for a handful of uncovered tables per tick via a
        # headless chat session, landing each result in the
        # authoring_suggestions moderation queue. `every 55m` is the V0
        # cadence; no env override — one more scheduler knob is unwarranted
        # before this has run in production. 60s timeout is
        # this HTTP call's own client-side budget only: the endpoint stamps
        # each table's dedup flag before invoking its session, so a call
        # that outruns this timeout server-side is never re-triggered for
        # the same table on the next tick.
        ("semantic-auto-draft-sweep", "every 55m", "/api/admin/semantic-auto-draft-sweep", "POST", 60),
        # Weekly skill-lint retro-audit (#687). Re-lints published skills,
        # skipping entities whose content is unchanged since their last lint
        # (zero LLM cost on a static store). The endpoint self-guards against
        # restart-refire via a min-interval check on the last scheduler run,
        # so the effective cadence holds even though scheduler last_run state
        # is in-memory. Monday 05:00 UTC — off-peak, distinct from the daily
        # 03:00/04:00 store jobs.
        ("store-lint-audit", "cron 0 5 * * 1", "/api/admin/store/lint-audit", "POST", 900),
        # BigQuery metadata refresh — keeps ``bq_metadata_cache`` warm so
        # ``GET /api/v2/catalog`` never has to call BQ at request time.
        ("bq-metadata-refresh", _seconds_to_schedule(bqmeta), "/api/admin/run-bq-metadata-refresh", "POST", 1800),
        # Semantic-sources refresh — issue #1707 Block 3. The ONE scheduled
        # sweep over every registered `semantic_sources` row (git/upload/
        # connection kinds), skipping `enabled=False` rows. It replaced the
        # per-connector Keboola and Databricks refresh jobs; each sweep first
        # auto-registers the sources those retired jobs implied, under the
        # provenance they already carried (src/semantic/legacy_migration.py).
        # One source failing never aborts the sweep, so an unconfigured or
        # unreachable upstream never crashes the scheduler.
        (
            "semantic-sources-refresh",
            _seconds_to_schedule(semsrc),
            "/api/admin/run-semantic-sources-refresh",
            "POST",
            900,
        ),
        # Usage event retention pruning. The server reads the window from
        # USAGE_EVENTS_RETENTION_DAYS or `retention.usage_events_days` and
        # short-circuits when it is unset or 0. Runs daily (default 86400s).
        # On the DuckDB app-state backend one run deletes a bounded batch of
        # rows, so a big backlog drains over several runs. Rollup tables
        # untouched. The route sits under the admin telemetry router
        # (`/api/admin/telemetry`), not `/api/admin/usage`.
        ("usage-prune", _seconds_to_schedule(usageprune), "/api/admin/telemetry/prune", "POST", 60),
        # poll-sla: refreshes elapsed_millis + status on open tickets
        # whose snapshot would otherwise stagnate between webhooks.
        # consistency-check: compares Jira API ↔ raw JSON ↔ parquet and
        # backfills small gaps left behind by missed webhooks. The
        # ``--max-age-days 30`` default in the endpoint matches the
        # cadence: 30 min cadence × 30-day window keeps the cost
        # bounded while catching realistic drift.
        # 3600s rather than the 900s its cadence class would suggest: the
        # scheduler must not abandon a pass that is still running server-side.
        # _run_job's finally releases in_flight on a timeout as readily as on
        # success, and a sync handler is not cancelled when its client
        # disconnects — so a short timeout is precisely what stacked a second
        # pass onto the unfinished first. The cadence above keeps passes from
        # running back-to-back; this keeps them from running concurrently.
        ("jira-sla-poll", _seconds_to_schedule(jirasla), "/api/admin/run-jira-sla-poll", "POST", 3600),
        (
            "jira-consistency-check",
            _seconds_to_schedule(jiraconsis),
            "/api/admin/run-jira-consistency-check",
            "POST",
            1800,
        ),
        # K3 (#798); TCRD-296 synthesis C.15: per-collection knowledge.duckdb
        # artifact rebuild. `/api/admin/run-knowledge-packaging` is now a
        # thin enqueue of the `knowledge-packaging` worker job kind (was:
        # ran the pass INLINE on this HTTP call, with only this scheduler
        # client timeout bounding it — the live incident that fix closes,
        # see src.knowledge_packaging's module docstring). Short
        # _ENQUEUE_TIMEOUT_SEC, same as every other enqueue-only row below,
        # since the call now just inserts a job row and returns. A 409
        # (idempotency-key dedupe — a previous run is still `queued`/
        # `running`) is expected, not an error: `_run_job` logs it as a
        # warning and moves on, exactly like every other dedupe-guarded row.
        (
            "knowledge-packaging",
            _seconds_to_schedule(kpkg),
            "/api/admin/run-knowledge-packaging",
            "POST",
            _ENQUEUE_TIMEOUT_SEC,
        ),
        # K4 (#799): maintained-digest regeneration. Fingerprint-only when
        # idle; LLM call only when a digest's sources or instructions
        # changed. Longer 900s timeout — same job class as corporate-memory
        # (an LLM generation, not just a DuckDB rebuild).
        ("knowledge-digests", _seconds_to_schedule(kdig), "/api/admin/run-knowledge-digests", "POST", 900),
        # Data-app idle-reaper (Task 7+9): marks stale VMs for cleanup.
        # Lightweight operation that runs every 5m by default; the actual
        # VM cleanup runs out-of-band via jobs.
        ("data-app-idle-reaper", _seconds_to_schedule(reap), "/api/data-apps/reap-idle", "POST", 120),
        # App-owned tables nightly compaction sweep (data-apps write-back
        # path, task G): merges each declared table's parquet parts older
        # than `tables_compact_after_hours` into one `compact-*` part.
        # Fixed daily slot, not an interval env var — 06:15 is free (offset
        # from audit-prune 05:30 / retention-prune 05:45 above).
        ("data-app-tables-compact", "daily 06:15", "/api/data-apps/compact-tables", "POST", 600),
        ("data-app-credential-rotate", "daily 06:30", "/api/data-apps/rotate-credentials", "POST", 600),
        ("data-app-trash-cleanup", "daily 06:45", "/api/data-apps/purge-trash", "POST", 600),
        # Artifacts GC (Task 8, spec §6, §18): drains the two-phase
        # blob-deletion outbox, expires reserved versions whose upload
        # never landed, and reconciles the bucket against the metadata
        # database. The route enqueues three worker job kinds and
        # self-gates on `artifacts.enabled` (a disabled instance's
        # daily tick is a quiet no-op, not a failed job).
        ("artifacts-gc", "daily 05:45", "/api/admin/artifacts/gc", "POST", 900),
    ]

    # Initial Workspace Template nightly auto-sync (#622 Slice 3 PR-B).
    # Endpoint self-gates: returns 200 {skipped:true} when no IWT repo is
    # registered, so this job is a no-op on instances without one. Default
    # 03:30 offsets from the marketplaces job (03:00) so the two nightly
    # git-clone bursts don't stack. Configurable via
    # SCHEDULER_INITIAL_WORKSPACE_SCHEDULE or instance.yaml
    # initial_workspace.sync_schedule; an explicitly cleared schedule
    # (_iw_sync_schedule() -> None) omits the job entirely. Inserted right
    # after marketplaces (index 4) to keep the nightly git-clone jobs grouped.
    iw_sched = _iw_sync_schedule()
    if iw_sched is not None:
        jobs.insert(
            4,
            ("initial-workspace", iw_sched, "/api/admin/initial-workspace/sync-if-configured", "POST", 900),
        )

    # Agent schedules run-due sweep (design doc
    # docs/superpowers/specs/2026-08-17-agent-schedules-design.md), modeled
    # on `script-runner` above. Fixed "every 1m" — not driven by an interval
    # env var, so (like `jira-org-refresh`'s fixed daily schedule) it
    # deliberately stays out of the `smallest`/tick-guard computation; a
    # coarser SCHEDULER_TICK_SECONDS only makes it fire less precisely on
    # the minute, never more often than configured.
    if _agent_schedules_enabled():
        jobs.append(("agents:run-due", "every 1m", "/api/v1/agents/run-due", "POST", 600))

    jobs.append(("monitoring-sweep", "every 1m", "/api/jobs", "POST", 60, _ENQUEUE_BODIES["monitoring-sweep"]))

    autoscaling_sched = _autoscaling_schedule()
    if autoscaling_sched is not None:
        jobs.append(("data-app-autoscaling", autoscaling_sched, "/api/admin/data-apps/autoscaling/passes", "POST", 600))

    # Document extraction sweep (TCRD-226): fires `corpus-extraction` for
    # every SharePoint connection whose cadence says it's due (see
    # app/api/admin_sharepoint.py::run_due_extraction). Same shape as
    # `agents:run-due` above — walk + per-row due-check + enqueue into an
    # EXISTING job kind, not a second scheduling mechanism. Registered ONLY
    # when a schedule is actually configured (`_extraction_schedule()` ->
    # None omits the row entirely) — off by default, mirroring
    # `extraction.enabled`'s own default posture. A `daily …` value is
    # deliberately excluded from the tick-guard `smallest`/env-interval
    # computation, same treatment as `initial-workspace`/`jira-org-refresh`.
    extraction_sched = _extraction_schedule()
    if extraction_sched is not None:
        jobs.append(
            (
                "extraction-run-due",
                extraction_sched,
                "/api/admin/sharepoint/extraction/run-due",
                "POST",
                900,
            )
        )

    # SharePoint Graph subscription renewal sweep: renews (and back-fills)
    # the drive change-notification subscriptions that make near-real-time
    # crawling work at all — see `connectors/sharepoint/subscriptions.py` and
    # `app/api/admin_sharepoint.py::run_due_subscription_renewal`. Same
    # walk + per-row due-check + act shape as `extraction-run-due` above, and
    # deliberately the same registration discipline: the row exists only when
    # the feature is on, so an instance that never turned the receiver on
    # never fires it. Its `daily …` cadence stays out of the tick-guard
    # `smallest` computation, same as the extraction row. The generous
    # timeout is because the sweep talks to Graph once per drive (and Graph
    # validates the notification URL synchronously on a create).
    subscription_sched = _subscription_renewal_schedule()
    if subscription_sched is not None:
        jobs.append(
            (
                "sharepoint-subscriptions-renew",
                subscription_sched,
                "/api/admin/sharepoint/subscriptions/run-due",
                "POST",
                900,
            )
        )

    # design 2026-09-08 §3.12, Task 11: conversation-corpus export push
    # sink. `_conversation_export_schedule()` -> None omits this row
    # entirely (off by default — an operator must set
    # `observability.conversation_export.endpoint` to turn it on), same
    # registration discipline as `extraction-run-due`/
    # `sharepoint-subscriptions-renew` above. Enqueues via `/api/jobs`
    # (see `_ENQUEUE_BODIES`) rather than running inline — the handler can
    # legitimately walk the whole conversation history on a cold-start
    # backfill.
    conversation_export_sched = _conversation_export_schedule()
    if conversation_export_sched is not None:
        jobs.append(
            (
                "conversation-export",
                conversation_export_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["conversation-export"],
            )
        )

    # The outbound support mirror's retry half. `_support_sync_schedule()` ->
    # None omits this row entirely — no tracker configured, or a DuckDB
    # app-state backend the PG-only tables cannot live on.
    support_sync_sched = _support_sync_schedule()
    if support_sync_sched is not None:
        jobs.append(
            (
                "support-sync",
                support_sync_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["support-sync"],
            )
        )

    support_pull_sched = _support_pull_schedule()
    if support_pull_sched is not None:
        jobs.append(
            (
                "support-pull",
                support_pull_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["support-pull"],
            )
        )

    # design 2026-09-14: conversation facet extraction, one row per corpus.
    # Both are omitted entirely when `session_analysis.enabled` is false or
    # the corpus is not in `session_analysis.corpora` — see
    # `_session_facets_schedule` for why these are registered conditionally
    # rather than unconditionally-with-a-no-op handler. Without these two
    # rows nothing ever drives either driver, and an operator who turns the
    # feature on gets an empty aggregate forever with no error anywhere.
    analyst_facets_sched = _session_facets_schedule("analyst")
    if analyst_facets_sched is not None:
        jobs.append(
            (
                "session-processor:facets",
                analyst_facets_sched,
                "/api/admin/run-session-processor?processor=facets",
                "POST",
                900,
            )
        )
    chat_facets_sched = _session_facets_schedule("chat")
    if chat_facets_sched is not None:
        jobs.append(
            (
                "session-facets",
                chat_facets_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["session-facets"],
            )
        )

    sensitivity_sched = _session_sensitivity_schedule()
    if sensitivity_sched is not None:
        jobs.append(
            (
                "session-sensitivity-rate",
                sensitivity_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["session-sensitivity-rate"],
            )
        )

    improve_sched = _corporate_memory_improve_schedule()
    if improve_sched is not None:
        jobs.append(
            (
                "corporate-memory-improve",
                improve_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["corporate-memory-improve"],
            )
        )

    brain_sched = _brain_pages_sync_schedule()
    if brain_sched is not None:
        jobs.append(
            (
                "brain-pages-sync",
                brain_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["brain-pages-sync"],
            )
        )

    settle_sched = _brain_pages_settle_schedule()
    if settle_sched is not None:
        jobs.append(
            (
                "brain-pages-settle",
                settle_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["brain-pages-settle"],
            )
        )

    check_sched = _corporate_memory_check_schedule()
    if check_sched is not None:
        jobs.append(
            (
                "corporate-memory-check",
                check_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["corporate-memory-check"],
            )
        )

    recheck_sched = _corporate_memory_recheck_schedule()
    if recheck_sched is not None:
        jobs.append(
            (
                "corporate-memory-recheck",
                recheck_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["corporate-memory-recheck"],
            )
        )

    # design 2026-09-16: conversation-topic clustering. Only ONE row — the
    # fit is job-chained off the assign tick, not cron'd (see
    # _session_topics_schedule) — omitted entirely when
    # session_analysis.clustering is off, same registration discipline as
    # the two facets rows above.
    corpus_embed_sched = _corpus_chunks_embed_schedule()
    if corpus_embed_sched is not None:
        jobs.append(
            (
                "corpus-chunks-embed",
                corpus_embed_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["corpus-chunks-embed"],
            )
        )

    mirror_sched = _collections_search_mirror_schedule()
    if mirror_sched is not None:
        jobs.append(
            (
                "collections-search-mirror",
                mirror_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["collections-search-mirror"],
            )
        )

    topics_assign_sched = _session_topics_schedule()
    if topics_assign_sched is not None:
        jobs.append(
            (
                "session-topics-assign",
                topics_assign_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["session-topics-assign"],
            )
        )

    failure_issues_sched = _session_failure_issues_schedule()
    if failure_issues_sched is not None:
        jobs.append(
            (
                "session-failure-issues",
                failure_issues_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["session-failure-issues"],
            )
        )

    data_requests_sched = _session_data_requests_schedule()
    if data_requests_sched is not None:
        jobs.append(
            (
                "session-data-requests",
                data_requests_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["session-data-requests"],
            )
        )

    triage_sweep_sched = _issue_triage_sweep_schedule()
    if triage_sweep_sched is not None:
        jobs.append(
            (
                "issue-triage-sweep",
                triage_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["issue-triage-sweep"],
            )
        )

    topic_findings_sched = _session_topic_findings_schedule()
    if topic_findings_sched is not None:
        jobs.append(
            (
                "session-topic-findings",
                topic_findings_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["session-topic-findings"],
            )
        )

    # Artifact expiry reminders (spec 2026-09-26 §1) — Postgres only, see
    # `_artifacts_expiry_reminders_schedule`.
    expiry_sched = _artifacts_expiry_reminders_schedule()
    if expiry_sched is not None:
        jobs.append(
            (
                "artifacts-expiry-reminders",
                expiry_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["artifacts-expiry-reminders"],
            )
        )

    if expiry_sched is not None:
        jobs.append(
            (
                "artifacts-prepare",
                expiry_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["artifacts-prepare"],
            )
        )

    capability_evidence_sched = _capability_evidence_schedule()
    if capability_evidence_sched is not None:
        jobs.append(
            (
                "capability-evidence",
                capability_evidence_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["capability-evidence"],
            )
        )

    directory_sweep_sched = _directory_sweep_schedule()
    if directory_sweep_sched is not None:
        jobs.append(
            (
                "directory-sweep",
                directory_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["directory-sweep"],
            )
        )

    computers_sweep_sched = _computers_idle_sweep_schedule()
    if computers_sweep_sched is not None:
        jobs.append(
            (
                "computers-idle-sweep",
                computers_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["computers-idle-sweep"],
            )
        )

    render_sweep_sched = _render_sweep_schedule()
    if render_sweep_sched is not None:
        jobs.append(
            (
                "render-sweep",
                render_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["render-sweep"],
            )
        )

    access_ends_sched = _artifacts_access_ends_schedule()
    if access_ends_sched is not None:
        jobs.append(
            (
                "artifacts-access-ends",
                access_ends_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["artifacts-access-ends"],
            )
        )

    visits_close_sched = _artifact_visits_close_schedule()
    if visits_close_sched is not None:
        jobs.append(
            (
                "artifact-visits-close",
                visits_close_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["artifact-visits-close"],
            )
        )

    import_sweep_sched = _knowledge_import_sweep_schedule()
    if import_sweep_sched is not None:
        jobs.append(
            (
                "knowledge-import-sweep",
                import_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["knowledge-import-sweep"],
            )
        )

    event_sequence_sched = _artifact_event_sequence_schedule()
    if event_sequence_sched is not None:
        jobs.append(
            (
                "artifact-event-sequence",
                event_sequence_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["artifact-event-sequence"],
            )
        )

    connector_maintenance_sched = _issue_connector_maintenance_schedule()
    if connector_maintenance_sched is not None:
        jobs.append(
            (
                "issue-connector-maintenance",
                connector_maintenance_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["issue-connector-maintenance"],
            )
        )

    follow_maintenance_sched = _artifact_follow_maintenance_schedule()
    if follow_maintenance_sched is not None:
        jobs.append(
            (
                "artifact-follow-maintenance",
                follow_maintenance_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["artifact-follow-maintenance"],
            )
        )

    thumbs_fill_sched = _artifact_thumbs_fill_schedule()
    if thumbs_fill_sched is not None:
        jobs.append(
            (
                "artifact-thumbs-fill",
                thumbs_fill_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["artifact-thumbs-fill"],
            )
        )

    personal_agent_sweep_sched = _personal_agent_sweep_schedule()
    if personal_agent_sweep_sched is not None:
        jobs.append(
            (
                "personal-agent-sweep",
                personal_agent_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["personal-agent-sweep"],
            )
        )

    agent_notify_sweep_sched = _agent_notify_sweep_schedule()
    if agent_notify_sweep_sched is not None:
        jobs.append(
            (
                "agent-notify-sweep",
                agent_notify_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["agent-notify-sweep"],
            )
        )

    agent_task_sweep_sched = _agent_task_sweep_schedule()
    if agent_task_sweep_sched is not None:
        jobs.append(
            (
                "agent-task-sweep",
                agent_task_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["agent-task-sweep"],
            )
        )

    workflow_sweep_sched = _workflow_sweep_schedule()
    if workflow_sweep_sched is not None:
        jobs.append(
            (
                "workflow-sweep",
                workflow_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["workflow-sweep"],
            )
        )
        jobs.append(
            (
                "workflow-event-deliveries",
                workflow_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["workflow-event-deliveries"],
            )
        )

    certified_checks_sched = _certified_queries_check_schedule()
    if certified_checks_sched is not None:
        jobs.append(
            (
                "certified-queries-check",
                certified_checks_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["certified-queries-check"],
            )
        )

    wallet_sched = _wallet_reconcile_schedule()
    if wallet_sched is not None:
        jobs.append(
            (
                "wallet-reconcile",
                wallet_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["wallet-reconcile"],
            )
        )

    relabel_sweep_sched = _knowledge_repository_relabel_sweep_schedule()
    if relabel_sweep_sched is not None:
        jobs.append(
            (
                "knowledge-repository-relabel-sweep",
                relabel_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["knowledge-repository-relabel-sweep"],
            )
        )

    push_maintenance_sched = _push_maintenance_schedule()
    if push_maintenance_sched is not None:
        jobs.append(
            (
                "push-maintenance",
                push_maintenance_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["push-maintenance"],
            )
        )

    push_inbox_drain_sched = _push_inbox_drain_schedule()
    if push_inbox_drain_sched is not None:
        jobs.append(
            (
                "push-inbox-drain",
                push_inbox_drain_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["push-inbox-drain"],
            )
        )

    admin_queue_sched = _admin_queue_notifications_schedule()
    if admin_queue_sched is not None:
        jobs.append(
            (
                "admin-queue-notifications",
                admin_queue_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["admin-queue-notifications"],
            )
        )

    activity_prewarm_sched = _activity_prewarm_schedule()
    if activity_prewarm_sched is not None:
        jobs.append(
            (
                "activity-prewarm",
                activity_prewarm_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["activity-prewarm"],
            )
        )

    question_asks_sched = _memory_question_asks_schedule()
    if question_asks_sched is not None:
        jobs.append(
            (
                "memory-question-asks",
                question_asks_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["memory-question-asks"],
            )
        )

    new_agent_cleanup_sched = _new_agent_cleanup_schedule()
    if new_agent_cleanup_sched is not None:
        jobs.append(
            (
                "new-agent-cleanup",
                new_agent_cleanup_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["new-agent-cleanup"],
            )
        )

    crawl_watch_sched = _sharepoint_crawl_watch_schedule()
    if crawl_watch_sched is not None:
        jobs.append(
            (
                "sharepoint-crawl-watch",
                crawl_watch_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["sharepoint-crawl-watch"],
            )
        )

    document_sync_sched = _document_source_sync_schedule()
    if document_sync_sched is not None:
        jobs.append(
            (
                "document-source-sync",
                document_sync_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["document-source-sync"],
            )
        )

    identity_watch_sched = _telemetry_identity_watch_schedule()
    if identity_watch_sched is not None:
        jobs.append(
            (
                "telemetry-identity-watch",
                identity_watch_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["telemetry-identity-watch"],
            )
        )

    token_expiry_sched = _service_account_token_expiry_schedule()
    if token_expiry_sched is not None:
        jobs.append(
            (
                "service-account-token-expiry",
                token_expiry_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["service-account-token-expiry"],
            )
        )

    reader_schedule = _document_reader_schedule()
    if reader_schedule:
        jobs.append(
            ("document-reader-schedules", reader_schedule, "/api/admin/document-reader-schedules/run-due", "POST", 60)
        )

    jobs_due_sched = _data_app_jobs_due_schedule()
    if jobs_due_sched is not None:
        jobs.append(
            (
                "data-app-jobs-due",
                jobs_due_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["data-app-jobs-due"],
            )
        )

    origin_classify_sched = _sharepoint_origin_classify_schedule()
    if origin_classify_sched is not None:
        jobs.append(
            (
                "sharepoint-origin-classify",
                origin_classify_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["sharepoint-origin-classify"],
            )
        )

    freshness_sched = _sharepoint_freshness_dispatch_schedule()
    if freshness_sched is not None:
        jobs.append(
            (
                "sp-freshness-dispatch",
                freshness_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["sp-freshness-dispatch"],
            )
        )

    deliveries_sched = _agent_job_deliveries_schedule()
    if deliveries_sched is not None:
        jobs.append(
            (
                "agent-job-deliveries",
                deliveries_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["agent-job-deliveries"],
            )
        )
        jobs.append(
            (
                "service-problem-posts",
                deliveries_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["service-problem-posts"],
            )
        )

    if deliveries_sched is not None:
        jobs.append(
            (
                "agent-job-sweep",
                deliveries_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["agent-job-sweep"],
            )
        )

    ontology_sched = _ontology_auto_proposal_schedule()
    if ontology_sched is not None:
        jobs.append(
            (
                "ontology-auto-proposal",
                ontology_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["ontology-auto-proposal"],
            )
        )

    extraction_sweep_sched = _graph_extraction_sweep_schedule()
    if extraction_sweep_sched is not None:
        jobs.append(
            (
                "graph-extraction-sweep",
                extraction_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["graph-extraction-sweep"],
            )
        )

    graph_record_sched = _graph_record_reconcile_schedule()
    if graph_record_sched is not None:
        jobs.append(
            (
                "graph-record-reconcile",
                graph_record_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["graph-record-reconcile"],
            )
        )

    voice_sweep_sched = _voice_call_sweep_schedule()
    if voice_sweep_sched is not None:
        jobs.append(
            (
                "voice-call-sweep",
                voice_sweep_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["voice-call-sweep"],
            )
        )

    catalog_sched = _wallet_catalog_sync_schedule()
    if catalog_sched is not None:
        jobs.append(
            (
                "wallet-catalog-sync",
                catalog_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["wallet-catalog-sync"],
            )
        )

    # Workspace usage telemetry (spec 2026-09-26 §2) — Postgres only, see
    # `_artifacts_usage_telemetry_schedules`.
    telemetry_scheds = _artifacts_usage_telemetry_schedules()
    if telemetry_scheds is not None:
        for name, sched in zip(("artifacts-usage-telemetry-flush", "artifacts-usage-daily"), telemetry_scheds):
            jobs.append((name, sched, "/api/jobs", "POST", _ENQUEUE_TIMEOUT_SEC, _ENQUEUE_BODIES[name]))

    product_events_scheds = _product_events_schedules()
    if product_events_scheds is not None:
        for name, event_sched in zip(
            ("product-events-flush", "product-events-prune", "product-events-unfinished-turns"), product_events_scheds
        ):
            if event_sched is None:
                continue
            jobs.append((name, event_sched, "/api/jobs", "POST", _ENQUEUE_TIMEOUT_SEC, _ENQUEUE_BODIES[name]))

    ops_export_sched = _ops_export_schedule()
    if ops_export_sched is not None:
        jobs.append(
            ("ops-export", ops_export_sched, "/api/jobs", "POST", _ENQUEUE_TIMEOUT_SEC, _ENQUEUE_BODIES["ops-export"])
        )

    mirror_sched = _instance_mirror_schedule()
    if mirror_sched is not None:
        jobs.append(
            (
                "instance-mirror-sync",
                mirror_sched,
                "/api/jobs",
                "POST",
                _ENQUEUE_TIMEOUT_SEC,
                _ENQUEUE_BODIES["instance-mirror-sync"],
            )
        )

    return jobs


# --- Runtime reconcile (#2855) -------------------------------------------------
#
# ``build_jobs()`` used to run once at start, so a row whose presence or
# cadence comes from runtime-editable config (``support-sync``, the
# ``session_analysis`` rows) was frozen until the next restart. The loop now
# re-derives the rows every RECONCILE_INTERVAL_SECONDS and applies the diff to
# the live list. Adding a row and changing its schedule take effect on the next
# reconcile; removing one waits for two consecutive absences, because several
# row helpers read the vault or the database and report a transient failure as
# "not configured" (``_support_sync_schedule`` returns None on any exception),
# which must not unregister a retry row for a blip.

#: How often the loop re-derives the job rows. A constant, not a setting: it is
#: only the latency between an admin save and the row appearing.
RECONCILE_INTERVAL_SECONDS = 60
#: Consecutive reconciles a row must be absent from before it is dropped.
_REMOVE_AFTER_MISSES = 2
#: Extra pool workers over the job count at start, for rows added later.
_RECONCILE_WORKER_HEADROOM = 8


@dataclass
class ReconcileResult:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.added or self.removed or self.updated)


class _LogOnce(logging.Filter):
    """Drop a record already emitted through this filter.

    Row helpers log a warning for a bad config value on every call; called once
    a minute that would fill the log with the same line.
    """

    def __init__(self) -> None:
        super().__init__()
        self._seen: set[tuple[int, str]] = set()
        self._thread = threading.get_ident()

    def filter(self, record: logging.LogRecord) -> bool:
        # Pool workers log through this same logger while a reconcile runs;
        # only the thread that built the rows is subject to the dedup.
        if record.thread != self._thread:
            return True
        key = (record.levelno, record.getMessage())
        if key in self._seen:
            return False
        self._seen.add(key)
        return True


@dataclass
class _ReconcileState:
    #: job name -> consecutive reconciles it has been absent from build_jobs()
    misses: dict[str, int] = field(default_factory=dict)
    log_once: _LogOnce = field(default_factory=_LogOnce)


def reconcile_jobs(
    jobs: list,
    fresh: list,
    misses: dict[str, int],
    last_run: dict[str, "str | None"],
) -> ReconcileResult:
    """Apply ``fresh`` (a new ``build_jobs()``) to ``jobs`` in place.

    Only the main loop thread reads ``jobs``, so mutating it between ticks is
    safe. ``last_run`` keeps the entry of a removed row (its cadence survives a
    quick re-enable); a row seen for the first time is seeded from the durable
    file, and is due at once when it has never run.
    """
    result = ReconcileResult()
    fresh_by_name = {row[0]: row for row in fresh}
    live_names = {row[0] for row in jobs}

    for i, row in enumerate(list(jobs)):
        new = fresh_by_name.get(row[0])
        if new is None:
            misses[row[0]] = misses.get(row[0], 0) + 1
            continue
        misses.pop(row[0], None)
        if new != row:
            jobs[i] = new
            result.updated.append(row[0])

    for name in [n for n, count in misses.items() if count >= _REMOVE_AFTER_MISSES]:
        jobs[:] = [row for row in jobs if row[0] != name]
        del misses[name]
        result.removed.append(name)

    new_names = [row[0] for row in fresh if row[0] not in live_names]
    if new_names:
        unseen = {n for n in new_names if n not in last_run}
        if unseen:
            last_run.update(_load_last_run(unseen))
        for row in fresh:
            if row[0] in new_names:
                jobs.append(row)
                result.added.append(row[0])
    return result


def reconcile_tick(jobs: list, last_run: dict[str, "str | None"], state: _ReconcileState) -> ReconcileResult:
    """One reconcile: rebuild the rows and apply the diff, never raising.

    A failed ``build_jobs()`` leaves the list as it is and does not count as a
    miss; the failure is logged once per distinct message.
    """
    logger.addFilter(state.log_once)
    try:
        try:
            fresh = build_jobs()
        except Exception:
            logger.warning("scheduler: could not re-derive the job rows; keeping the current ones", exc_info=True)
            return ReconcileResult()
        result = reconcile_jobs(jobs, fresh, state.misses, last_run)
    finally:
        logger.removeFilter(state.log_once)
    for name in result.added:
        logger.info("scheduler: job added at runtime: %s", name)
    for name in result.updated:
        logger.info("scheduler: job schedule changed at runtime: %s", name)
    for name in result.removed:
        logger.info("scheduler: job removed at runtime: %s", name)
    return result


_running = True


def _signal_handler(sig, frame):
    global _running
    logger.info(f"Received signal {sig}, shutting down...")
    _running = False


def _call_api(
    endpoint: str,
    method: str,
    timeout_sec: int,
    json_body: dict | None = None,
) -> bool:
    """Call the main app API. Returns True on success.

    ``json_body`` is set for the jobs that enqueue via ``POST /api/jobs``
    instead of running synchronously (see ``_ENQUEUE_BODIES``); ``None``
    for every other job, which sends no request body exactly as before.
    """
    url = f"{API_URL}{endpoint}"
    headers = {}
    token = _get_auth_token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    _call_detail.value = None
    try:
        if method == "POST":
            resp = httpx.post(url, headers=headers, timeout=timeout_sec, json=json_body)
        else:
            resp = httpx.get(url, headers=headers, timeout=timeout_sec)
        if resp.status_code < 400:
            logger.info(f"Job {endpoint}: {resp.status_code}")
            _call_detail.value = (resp.status_code, None)
            return True
        else:
            logger.warning(f"Job {endpoint}: HTTP {resp.status_code} - {resp.text[:200]}")
            _call_detail.value = (resp.status_code, _short_error(f"HTTP {resp.status_code}: {resp.text[:200]}"))
            return False
    except Exception as e:
        _call_detail.value = (None, _short_error(f"{type(e).__name__}: {e}"))
        logger.error(
            "Job %s failed: %s",
            endpoint,
            e,
            exc_info=e,
            extra={"event": "component_error", "component": "scheduler", "job": endpoint, "method": method},
        )
        return False


# --- Admin-triggered restart (spec 2026-09-29) --------------------------------
#
# An admin asks for a scheduler restart through POST
# /api/admin/processes/restart (the /admin/server-config "Restart scheduler
# now" button, `agnes admin process restart scheduler`). The scheduler has no
# database, so it polls the app once per tick for a request newer than the
# baseline it read at start, acks it, lets in-flight job calls finish for a
# bounded moment, and exits; the container's restart policy starts it again,
# and the fresh process runs build_jobs() against the current config.

_RESTART_SIGNAL_ENDPOINT = "/api/admin/processes/restart-signal"
_RESTART_SIGNAL_TIMEOUT_SEC = 10
#: After the app answers that it has no restart feature (404, or 501 on the
#: DuckDB app-state backend), ask again only this many ticks later.
_RESTART_SIGNAL_BACKOFF_TICKS = 10

_restart_requested = False
#: Wall-clock start of this scheduler process — see _check_restart's
#: no-baseline branch.
_process_started_at: "datetime | None" = None
#: Clock skew tolerated between this container and the database when judging
#: whether a request is newer than this process.
_RESTART_CLOCK_SKEW_SECONDS = 120


class _RestartSignalUnsupported(Exception):
    """The app has no restart feature to ask (older image, or DuckDB state)."""


def _process_identity() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _auth_headers() -> dict:
    token = _get_auth_token()
    return {"Authorization": f"Bearer {token}"} if token else {}


def _poll_restart_signal(after: int) -> tuple[int, "dict | None"]:
    """``(latest_id, pending)`` from the app; ``pending`` is the newest
    scheduler restart request with an id above ``after``.

    Raises :class:`_RestartSignalUnsupported` on 404/501 and any other
    exception on a transport or HTTP failure (the caller keeps its baseline).
    """
    resp = httpx.get(
        f"{API_URL}{_RESTART_SIGNAL_ENDPOINT}",
        params={"target": TARGET_SCHEDULER, "after": after},
        headers=_auth_headers(),
        timeout=_RESTART_SIGNAL_TIMEOUT_SEC,
    )
    if resp.status_code in (404, 501):
        raise _RestartSignalUnsupported(resp.status_code)
    resp.raise_for_status()
    body = resp.json()
    return int(body.get("latest_id") or 0), body.get("pending")


def _ack_restart(request_id: int, outcome: str) -> None:
    """Best effort — the restart itself never waits on the ack."""
    try:
        httpx.post(
            f"{API_URL}/api/admin/processes/restarts/{int(request_id)}/ack",
            json={"process_id": _process_identity(), "roles": [TARGET_SCHEDULER], "lanes": [], "outcome": outcome},
            headers=_auth_headers(),
            timeout=_RESTART_SIGNAL_TIMEOUT_SEC,
        )
    except Exception:
        logger.warning("scheduler: could not ack restart request %s", request_id, exc_info=True)


def _restart_baseline() -> "int | None":
    """The newest restart request id at start — every older one is already
    satisfied by this process having started. ``None`` when the app cannot
    be asked yet; the first successful poll then sets it, honouring a request
    made in the meantime (see :func:`_check_restart`)."""
    try:
        latest, _pending = _poll_restart_signal(0)
        return latest
    except Exception:
        logger.info("scheduler: restart signal unavailable at start; will retry each tick", exc_info=True)
        return None


def _check_restart(baseline: "int | None") -> tuple["int | None", bool]:
    """One poll. Returns ``(new_baseline, restart_now)``.

    Raises :class:`_RestartSignalUnsupported` so the caller can back off.
    """
    if baseline is None:
        # The app was unreachable at start, so no baseline was read. A request
        # made since then must not be swallowed by taking today's newest id:
        # honour the newest scheduler request if no scheduler has answered it
        # and it is no older than this process.
        latest, pending = _poll_restart_signal(0)
        if not pending or pending.get("acks") or not _requested_since_start(pending):
            return latest, False
        baseline = latest
    else:
        _latest, pending = _poll_restart_signal(baseline)
        if not pending:
            return baseline, False
    request_id = int(pending["id"])
    if not supervisor_detected():
        logger.warning(
            "scheduler: restart request %s received, but this process is not the main process of a container, "
            "so nothing would start it again; not restarting",
            request_id,
        )
        _ack_restart(request_id, OUTCOME_SKIPPED_UNSUPERVISED)
        return request_id, False
    logger.warning("scheduler: restart request %s (by %s) — restarting", request_id, pending.get("requested_by"))
    _ack_restart(request_id, OUTCOME_RESTARTING)
    return request_id, True


def _requested_since_start(pending: dict) -> bool:
    if _process_started_at is None:
        return False
    try:
        requested = datetime.fromisoformat(str(pending.get("requested_at")))
    except ValueError:
        return False
    if requested.tzinfo is None:
        requested = requested.replace(tzinfo=UTC)
    return (requested - _process_started_at).total_seconds() >= -_RESTART_CLOCK_SKEW_SECONDS


def _drain_for_restart(
    in_flight: set[str],
    in_flight_lock: threading.Lock,
    in_flight_started: dict[str, str],
    last_run: dict[str, "str | None"],
    *,
    budget_s: float = SCHEDULER_DRAIN_SECONDS,
    poll_s: float = 0.5,
) -> list[str]:
    """Wait up to ``budget_s`` for in-flight job calls, then record the
    start time of any still running as its ``last_run``: the app is already
    executing it, and a restarted scheduler would otherwise fire it again on
    its first tick. Returns the names still in flight."""
    deadline = time.monotonic() + budget_s
    while time.monotonic() < deadline:
        with in_flight_lock:
            if not in_flight:
                break
        time.sleep(poll_s)
    with in_flight_lock:
        remaining = sorted(in_flight)
    if remaining:
        for name in remaining:
            started = in_flight_started.get(name)
            if started:
                last_run[name] = started
        _persist_last_run(last_run)
        logger.warning("scheduler: restarting with job calls still in flight (left to the app): %s", remaining)
    return remaining


def _exit_for_restart() -> None:
    for handler in logging.getLogger().handlers:
        try:
            handler.flush()
        except (OSError, ValueError):
            logger.debug("scheduler: log handler flush failed before restart exit")
    # os._exit, not a return: a job call still in flight is a non-daemon
    # executor thread the interpreter would join for up to its whole timeout.
    # Non-zero (EX_TEMPFAIL) so an `on-failure` restart policy restarts it too.
    os._exit(RESTART_EXIT_CODE)


def run():
    global _running, _restart_requested, _process_started_at
    _process_started_at = datetime.now(UTC)
    signal.signal(signal.SIGTERM, _signal_handler)
    signal.signal(signal.SIGINT, _signal_handler)

    # Read BEFORE build_jobs(): a config save followed by a restart request
    # then either precedes this baseline (and build_jobs() below sees the
    # save) or follows it (and the poll below restarts us).
    restart_baseline = _restart_baseline()
    restart_backoff = 0

    reconcile_state = _ReconcileState()
    logger.addFilter(reconcile_state.log_once)
    try:
        jobs = build_jobs()
    finally:
        logger.removeFilter(reconcile_state.log_once)
    tick = resolved_tick_seconds()
    grace = resolved_startup_grace_seconds()
    bqmeta_offset = resolved_bq_metadata_initial_offset_seconds()
    logger.info(
        "Scheduler started. API_URL=%s, %d jobs, tick=%ds, "
        "startup_grace=%ds, bq_metadata_initial_offset=%ds. Schedules: %s",
        API_URL,
        len(jobs),
        tick,
        grace,
        bqmeta_offset,
        {name: schedule for name, schedule, *_ in jobs},
    )

    # Startup grace — see ``resolved_startup_grace_seconds`` for why.
    # Honors SIGTERM by polling _running in short slices, so an operator
    # `docker compose stop` during grace doesn't hang for ~60s.
    grace_remaining = grace
    while grace_remaining > 0 and _running:
        time.sleep(min(grace_remaining, 5))
        grace_remaining -= 5
    if not _running:
        logger.info("Scheduler shutdown during startup grace; exiting.")
        return

    last_run: dict[str, str | None] = _load_last_run({name for name, *_ in jobs}, keep_others=True)
    _load_status()
    _report_rows(jobs)

    # Suppress the first ``bq-metadata-refresh`` fire by pretending the
    # job ran ``bqmeta_offset`` seconds ago at startup. ``is_table_due``
    # will then wait the remainder of the configured interval before
    # firing for the first time. Two scheduler containers that came up
    # within seconds of each other will pick different offsets and stop
    # synchronising their refresh ticks against one another.
    # Only synthesize the offset when there's no DURABLE last_run for this
    # job — a restored real timestamp already provides the anti-synchronize
    # suppression, and overwriting it would discard the persisted catch-up
    # state this fix exists to preserve.
    if bqmeta_offset > 0 and last_run.get("bq-metadata-refresh") is None:
        from datetime import timedelta as _td

        offset_ago = (datetime.now(UTC) - _td(seconds=bqmeta_offset)).isoformat()
        last_run["bq-metadata-refresh"] = offset_ago

    # Per-tick concurrency: one thread per job slot, so a 900s verification
    # run can't block the 60s health-check or the 30s data-refresh from
    # firing on their own cadences (PR #232 review fix). Pure I/O workload
    # (httpx) — GIL is irrelevant. `in_flight` prevents the same job being
    # re-launched on a subsequent tick while the previous invocation is
    # still running; otherwise a 10-min run during which 20 ticks fire
    # would queue 20 duplicate POSTs against the same processor (the
    # admin endpoint's per-processor lock would 409 most of them, but
    # they'd still be wasted requests + audit-log noise).
    in_flight: set[str] = set()
    in_flight_started: dict[str, str] = {}
    in_flight_lock = threading.Lock()
    executor = ThreadPoolExecutor(max_workers=max(4, len(jobs)) + _RECONCILE_WORKER_HEADROOM)

    next_reconcile = time.monotonic() + RECONCILE_INTERVAL_SECONDS
    while _running:
        now_iso = datetime.now(UTC).isoformat()
        for job in list(jobs):
            # Most rows are a 5-tuple; the four enqueue-migrated jobs
            # (see _ENQUEUE_BODIES) carry a 6th json_body element.
            name, schedule, endpoint, method, timeout_sec = job[:5]
            json_body = job[5] if len(job) > 5 else None
            if not is_table_due(schedule, last_run[name]):
                continue
            with in_flight_lock:
                if name in in_flight:
                    # Previous tick's invocation hasn't returned yet; skip.
                    continue
                in_flight.add(name)
                in_flight_started[name] = now_iso
            logger.info("Running job: %s (%s)", name, schedule)
            executor.submit(
                _run_job,
                name,
                endpoint,
                method,
                timeout_sec,
                now_iso,
                last_run,
                in_flight,
                in_flight_lock,
                json_body,
            )
        if restart_backoff > 0:
            restart_backoff -= 1
        else:
            try:
                restart_baseline, restart_now = _check_restart(restart_baseline)
            except _RestartSignalUnsupported:
                restart_backoff = _RESTART_SIGNAL_BACKOFF_TICKS
                restart_now = False
            except Exception:
                logger.debug("scheduler: restart signal poll failed; retrying next tick", exc_info=True)
                restart_now = False
            if restart_now:
                _restart_requested = True
                _running = False
                break
        if time.monotonic() >= next_reconcile:
            next_reconcile = time.monotonic() + RECONCILE_INTERVAL_SECONDS
            reconcile_tick(jobs, last_run, reconcile_state)
            _report_rows(jobs)
        time.sleep(tick)

    if _restart_requested:
        logger.info("Scheduler restarting; waiting up to %.0fs for in-flight jobs.", SCHEDULER_DRAIN_SECONDS)
        _drain_for_restart(in_flight, in_flight_lock, in_flight_started, last_run)
        executor.shutdown(wait=False, cancel_futures=True)
        logger.info("Scheduler exiting for restart.")
        _exit_for_restart()
        return

    logger.info("Scheduler stopping; waiting for in-flight jobs.")
    executor.shutdown(wait=True)
    logger.info("Scheduler stopped.")


def _autoscaling_schedule() -> str | None:
    from src.data_apps import autoscaling_run

    if not autoscaling_run.enabled():
        return None
    return _seconds_to_schedule(autoscaling_run.interval_minutes() * 60)


def _run_job(
    name: str,
    endpoint: str,
    method: str,
    timeout: int,
    now_iso: str,
    last_run: dict[str, "str | None"],
    in_flight: set[str],
    in_flight_lock: threading.Lock,
    json_body: dict | None = None,
) -> None:
    """Execute one scheduled job + bookkeeping. Lifted out of run() so it's
    unit-testable.

    Advances last_run on terminal state (success OR failure) so a permanently
    failing job retries on its cadence (e.g. 15 min), not on every scheduler
    tick (default 30s). Pre-fix behavior caused a hot-loop on persistent 5xx —
    30× more requests + LLM tokens than the operator configured. Errors still
    surface via _call_api's logging + audit_log on the receiving side.

    ``json_body`` (default None) is forwarded to ``_call_api`` unchanged —
    set only for the four enqueue-migrated jobs (see ``_ENQUEUE_BODIES``).
    """
    _call_detail.value = None
    ok = False
    try:
        ok = bool(_call_api(endpoint, method, timeout, json_body=json_body))
    except Exception as exc:
        _call_detail.value = (None, _short_error(f"{type(exc).__name__}: {exc}"))
        raise
    finally:
        last_run[name] = now_iso
        # Persist so this run survives a scheduler restart/recreate (see
        # _LAST_RUN_PATH). Best-effort — never blocks the tick loop's
        # bookkeeping on a disk error.
        _persist_last_run(last_run)
        detail = getattr(_call_detail, "value", None)
        status, error = detail if detail else (None, None if ok else "The call failed.")
        _record_outcome(name, now_iso, ok, status, error)
        with in_flight_lock:
            in_flight.discard(name)


if __name__ == "__main__":
    run()
