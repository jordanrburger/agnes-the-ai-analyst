"""Real job kinds for the worker runtime (wave-2B, spec §3.3 — Task 4;
``ducklake-maintenance`` added in wave-2G Task 5; ``analytics-migrate``
added in wave-2G Task 6; ``distribution-mirror`` added in wave-2H Task
WF-3 — see
``docs/superpowers/plans/2026-07-20-three-plane-wave2h-distribution.md``).

``register_all_kinds()`` registers the ten kinds the scheduler's
current HTTP-driven jobs (plus the analytics migrate command, the
distribution mirror, and the api-role write conversions) map onto:

- ``data-refresh``       (HEAVY) — wraps ``app.api.sync._run_sync``, the
  body behind ``POST /api/sync/trigger``.
- ``marketplaces-sync``  (LIGHT) — wraps ``src.marketplace.sync_marketplaces``,
  the body behind ``POST /api/marketplaces/sync-all``.
- ``session-collector``  (LIGHT) — wraps ``services.session_collector.collector.run``,
  the body behind ``POST /api/admin/run-session-collector``.
- ``jira-refresh``       (HEAVY) — wraps ``SyncOrchestrator().rebuild_source("jira")``,
  previously called inline from the Jira webhook's incremental-transform
  path (``connectors/jira/service.py:trigger_incremental_transform``).
- ``ducklake-maintenance`` (LIGHT) — runs the POC-verified DuckLake
  maintenance sequence (merge → expire snapshots → cleanup old files →
  catalog VACUUM) on the writer session. No-ops when
  ``analytics.backend`` is not ``ducklake`` — see
  ``_run_ducklake_maintenance`` below.
- ``analytics-migrate``  (HEAVY) — wraps
  ``SyncOrchestrator().migrate_to_backend(to)``, the body behind
  ``POST /api/admin/analytics/migrate``. Admin-triggered only (no
  scheduler row) — see ``_run_analytics_migrate`` below.
- ``distribution-mirror`` (LIGHT) — mirrors every downloadable local/
  materialized parquet whose ``sync_state.hash`` differs from the
  configured object store's stamped metadata, then writes a marker index
  of what's currently mirrored. No-ops (clean, no ``boto3`` import) when
  ``src.object_store.object_store()`` returns ``None`` — signed-URL
  distribution off or no store configured — see
  ``_run_distribution_mirror`` below. Enqueued automatically after a
  successful ``data-refresh`` (see ``_maybe_enqueue_distribution_mirror``);
  no scheduler row — event-chained, not cron.
- ``analytics-rebuild``  (HEAVY) — wraps ``app.api.admin._materialize_bigquery_extract``
  (BQ extract rebuild + master views); enqueued by admin register-table /
  registry-rebuild / BQ-row-update endpoints when the process lacks the
  worker role (three-plane §3.1: api plane is analytics-write-free).
- ``collections-purge``  (HEAVY) — wraps the derived-table purge helpers in
  ``app.api.collections`` (extract.duckdb surgery + ``rebuild_source``);
  enqueued by collection/file delete endpoints when the process lacks the
  worker role. Single-box ``all`` deployments never enqueue either kind —
  the original synchronous/BackgroundTask paths are unchanged there.
- ``agent_response``     (AGENT) — Task 9's background/sync-timeout-degrade
  path for ``POST /api/v1/agents/{slug}/responses``. Enqueued by
  ``app/api/agent_runtime.py``, and since v120 also by the agent-schedules
  sweep (``app/api/agent_schedules.py`` — scheduler-driven, always
  ``mode="fresh"`` under the agent owner's identity, with a backlog guard
  so a topology where this kind never registers can't stack queued jobs).
  Two ``payload["mode"]`` shapes:

  - ``"fresh"`` — ``background: true`` was requested up front. Runs
    ``app.chat.headless.run_one_shot`` (fresh session, sends the prompt).
  - ``"continue"`` — a SYNC call's wait hit ``timeout_s`` (the run itself
    was never killed — only the wait was bounded). Runs
    ``app.chat.headless.await_completion`` against the ALREADY-RUNNING
    ``payload["chat_id"]`` — no prompt is resent.

  Unlike every other kind here, the handler RETURNS a result dict
  (``{"answer", "session_id", "usage", "timed_out"}``) instead of
  ``None`` — ``app/worker/runtime.py``'s ``_run_one``/``_drain_in_flight``
  pass a handler's return value straight through to
  ``jobs_repo().complete(..., result=...)``, which merges it into
  ``payload_json["result"]`` (see that method's docstring for why: the
  ``jobs`` table has no dedicated result column, and adding one was judged
  out of scope for this task versus reusing the existing JSON payload
  field). ``GET /api/v1/jobs/{id}`` (``app/api/agent_runtime.py``) reads it
  from there.

  Runs on the SAME event loop the live ``ChatManager`` singleton
  (``app.chat.manager.get_current_chat_manager``) is bound to — via
  ``asyncio.run_coroutine_threadsafe`` against
  ``app.chat.manager.get_current_chat_loop()`` — because the worker
  runtime executes every handler synchronously in a thread
  (``asyncio.to_thread``, see ``app/worker/runtime.py``), and
  ``ChatManager``'s internal locks/tasks/sinks are asyncio primitives tied
  to whichever loop created them; calling its async methods from a
  DIFFERENT loop (e.g. one built fresh in the worker thread via
  ``asyncio.run``) would break those primitives across loops. No-ops
  (raises, so the job fails and retries) when chat is disabled on this
  process — see ``_run_agent_response`` below.
- ``webhook-deliver``     (LIGHT) — V1b Task 6's SSRF-hardened, HMAC-signed
  outbound webhook delivery. Enqueued by
  ``app.chat.webhook_delivery.enqueue_job_event_webhooks`` (called from
  ``app/worker/runtime.py`` when an ``agent_response`` job reaches
  ``completed``/``failed``), one job per active webhook subscribed to that
  event. The handler resolves the webhook row by id and calls
  ``app.chat.webhook_delivery.deliver`` — see that module's docstring for
  the resolve-and-pin SSRF guard and the notification-not-answer payload
  contract. Registered UNCONDITIONALLY (unlike ``agent_response`` above) —
  it's a plain outbound HTTP POST with no dependency on the live
  ``ChatManager``/chat event loop, so it runs fine on a worker-only,
  gateway-less process too.
- ``artifact-webhook-deliver`` (LIGHT) — wave 2 Task 5's sibling of
  ``webhook-deliver`` above, reusing the same SSRF-hardened transport for
  ``artifact_webhooks`` rows (change notifications:
  ``read``/``version``/``comment``/``proposal``). Enqueued by
  ``src.artifacts.service.ArtifactsService.notify_changed``. A separate
  kind rather than a branch inside ``_run_webhook_deliver`` because
  ``artifact_webhooks`` has its own row shape (``signing_key``) and is
  reached through its own repo factory — see
  ``_run_artifact_webhook_deliver``'s docstring. Registered
  UNCONDITIONALLY, same reasoning as ``webhook-deliver``.
- ``artifact-watch-deliver`` (LIGHT) — one digest of a reader's watch
  channel: the changes of the channel's window, filtered to the artifacts the
  user can still read, delivered as ONE signed POST or ONE run of the user's
  agent (an ``agent_response`` job under the user's identity). Enqueued by
  ``src.artifacts.watches.schedule_digest``. Registered UNCONDITIONALLY — it
  only POSTs or enqueues, it never needs the live chat manager itself.
- ``artifact-watch-relay`` (LIGHT) — hands a finished watch-agent run's
  answer to the channel's surface (in-app notification, Telegram, Slack).
  Enqueued from ``app/worker/runtime.py``'s ``agent_response`` completion
  seam. See ``app/artifacts/watch_delivery.py`` for both.
- ``artifacts-index`` (LIGHT) — rebuilds one artifact's full-text index row and
  its detected links, or sweeps every artifact whose index is stale.
- ``artifacts-summarize`` (LIGHT) — artifacts wave 3: one server-side LLM
  call that writes a summary + keywords for a version published without an
  author summary. Enqueued by
  ``src.artifacts.service.ArtifactsService._enqueue_summary`` only when
  ``artifacts.summaries.llm_enabled`` is on; the handler re-checks the switch
  and skips cleanly when it has been turned off since. Logic lives in
  ``src.artifacts.summaries.run_summarize_job``.
- ``artifacts-code-review`` (LIGHT) — the security review ``viewer``-mode
  live data waits for: a deterministic scan of one version's HTML/JS plus
  (at most a few) server-side LLM calls. Enqueued by
  ``src.artifacts.code_review.request_review`` (publish / head change /
  switch to viewer / a reader's first data call / re-run). Never retried:
  every failure is recorded on the version as ``error`` (fail closed) and
  re-run by its owner or an admin. Logic lives in
  ``src.artifacts.code_review.run_code_review_job``.
- ``corpus-extraction``    (EXTRACTION — its own lane, spec §7.5 / §16
  step 7 of docs/superpowers/specs/2026-08-27-fact-graph-over-collections-
  design.md) — document extraction for one SharePoint connection. Off by
  default (``sharepoint.enabled: false``, ``config/instance.yaml
  .example``). A thin delegate like every other handler here: the whole
  crawl -> convert -> (anonymize) -> ingest pipeline runs IN-PROCESS from
  ``connectors.sharepoint.crawler.run_builtin_crawl`` (owner decision
  2026-08-31 — the built-in pipeline is the ONLY pipeline; the external
  producer subprocess, its ``extraction.producer.*`` config, its curated
  child env and its Admin-grade callback credential were all removed with
  it). Credentials are resolved by the crawler through
  ``connectors.sharepoint.settings.resolve_sharepoint_settings`` — the
  SAME resolution path the SharePoint admin UI uses — and no secret is
  ever put on argv, because there is no argv.
  Registered UNCONDITIONALLY (its own no-op guard on
  ``sharepoint.enabled`` makes an accidental claim on a process that
  never opted into the ``extraction`` lane harmless, mirroring
  ``webhook-deliver``'s posture above) but only ever CLAIMED by a lane
  slot that opted into ``AGNES_WORKER_LANES=extraction`` — see
  ``app/worker/runtime.py``'s ``selected_lanes()``.
- ``sharepoint-acl-sync`` (LIGHT) — 2026-08-30 plan, Task 4. Mirrors
  SharePoint scope-root permissions into Agnes groups/memberships/collection
  grants (spec 2026-08-28-sharepoint-acl-mirroring-design.md §5) — network-
  bound Graph paging + a few hundred repo writes per connection, not a
  DuckDB rebuild, so LIGHT rather than HEAVY. The sync body (read →
  classify → resolve → diff → write, per-connection failure isolation, the
  must_not/should_not staleness fork) lives entirely in
  ``connectors.sharepoint.acl_sync.run_acl_sync`` — this kind's handler is a
  thin delegate, same posture as every OTHER kind here. Registered
  UNCONDITIONALLY: ``run_acl_sync``'s own ``sharepoint.enabled`` gate
  makes an accidental/scheduled claim on an instance that hasn't turned the
  feature on harmless, identical to ``ducklake-maintenance``'s and
  ``corpus-extraction``'s no-op postures above.
- ``sharepoint-facts-extraction`` (EXTRACTION — shares ``corpus-extraction``'s
  lane) — run one fact-extraction pass over a connection's ALREADY-INDEXED
  corpus, without a crawl. Before this kind existed, ``maybe_run_after_crawl``
  chained onto a crawl's tail was the ONLY way this pass ever ran — so an
  operator wanting to (re)build the graph over documents already sitting in
  ``corpus_files`` had no answer but "re-run the whole crawl", and a crawl
  that ran long could leave the chained pass with none of its own time
  (observed live: a 900s crawl left it an already-expired deadline, stopping
  it after 3 documents). This kind gives the pass its own trigger (``POST
  …/connections/{id}/facts-extract``, ``agnes admin sharepoint
  facts-extract``) and its own wall-clock budget
  (``extraction.facts.run_timeout_s``, independent of the crawl's
  ``extraction.timeout_s``). A thin delegate to
  ``connectors.sharepoint.facts_extraction.run_standalone_facts_extraction``
  — same posture as every other kind here: this handler owns only the
  ``sharepoint.enabled`` gate, the two facts-specific switches
  (``extraction.facts.enabled`` / ``graph.enabled``) are that function's own
  job. Registered UNCONDITIONALLY, same no-op posture as
  ``sharepoint-acl-sync`` above.

Every handler below is a THIN ADAPTER — it imports and calls the existing
function/method and does not reimplement any of its logic. Each import is
deferred (inside the handler, not at module import time) for the same
reason ``app/worker/runtime.py``'s ``_jobs_repo()`` and
``_sweep_stale_scratch()`` defer theirs: this module must not carry an
import-time dependency on heavyweight subsystems (LLM clients, the
DuckDB/BigQuery extractor stack, marketplace git plumbing) that may not
be configured on every process that imports ``app.worker.kinds`` (e.g. a
test importing just the registry), and so tests can monkeypatch the
target module attribute freely without this module having already bound
a stale reference to it at import time.

Called once from ``app/main.py``'s lifespan, before the worker loop task
is created (see the comment there) — registration is idempotent
(``register_kind`` replaces any existing entry by name), so calling it
more than once (e.g. across re-imports in a test process) is harmless.

Lease/retry tuning: a job kind's lease is a LIVENESS ceiling, not a
DURATION ceiling. ``app/worker/runtime.py``'s heartbeat renews it every
``lease_seconds/3`` for as long as the handler thread is alive, so the
lease only has to survive the GAP BETWEEN TWO HEARTBEAT TICKS, never the
whole run. ``data-refresh``, ``corpus-extraction`` and
``sharepoint-subtree-sweep`` used to be sized to their own expected
DURATION instead (900s / timeout_s+margin / 14400s respectively) — that
buys a live run nothing the heartbeat wasn't already doing, and costs a
dead one everything: a worker killed mid-job (observed live — a native
crash in a converter backend, twice in one afternoon) leaves its job
``status='running'`` with a dead ``leased_by`` until ``lease_expires_at``
passes, so a duration-sized lease is a duration-sized wait before
``claim_next()``'s crash-recovery reclaim can even see it. All three now
share ``_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S`` (300s, the same value the
LIGHT kinds below already run at) regardless of how long their own work
may legitimately take:

- ``data-refresh`` (``AGNES_DATA_REFRESH_LEASE_S``, default 300s — also
  the lease ``analytics-migrate``/``analytics-rebuild`` reuse via
  ``_data_refresh_lease_seconds()``) — a full Keboola extractor subprocess
  run + materialized pass + orchestrator rebuild can legitimately take
  much longer than 300s on a large registry; that's fine, the heartbeat
  is what keeps a genuinely running sync's lease alive, not the lease's
  own size.
- ``jira-refresh`` is also HEAVY (shares the lane with ``data-refresh``,
  and both run through ``_sweep_stale_scratch()`` before every HEAVY
  claim — see ``app/worker/runtime.py``) but is a plain orchestrator
  rebuild (re-ATTACH + view creation over already-written parquet), so a
  much shorter lease (300s) is plenty.
- The LIGHT kinds (``marketplaces-sync``, ``session-collector``,
  ``corporate-memory``) default to 300s — bulk git clones / LLM catalog
  refresh / filesystem walks, but bounded by their own internal
  timeouts, not multi-minute by design.
- ``corpus-extraction`` (``_DEFAULT_EXTRACTION_LEASE_S``, 300s, no env
  override) — the run's own wall-clock bound is ``extraction.timeout_s``
  (default 3600s), enforced INSIDE the crawl between files and between
  delta pages; the lease no longer tracks it at all (it used to, plus a
  margin — the exact "long job = long lease" mistake this note warns
  against: a crashed crawl's job stayed unreclaimable for up to an hour).
  No retry by default: a failed run (bad credentials, a crawl
  error, an exhausted throttle budget) usually needs an operator to look
  at it, not an automatic re-run against the same corpus a few minutes
  later — and a resumed run picks up from the persisted crawl state
  anyway.
- ``sharepoint-subtree-sweep`` (``AGNES_SP_SWEEP_LEASE_S``, default
  300s) — a full probe pass over a large library is multi-hour (spec
  §6.2), which used to size the lease itself (4h, i.e. the same mistake
  as ``corpus-extraction`` above); same fix, same no-retry rationale (an
  operator looks at a failed multi-hour sweep, not an unattended re-run).

Two kinds still size their lease off their own expected duration
(``jira-org-refresh``'s ``_DEFAULT_JIRA_ORG_REFRESH_LEASE_S`` and
``ducklake-maintenance``'s ``_DEFAULT_DUCKLAKE_MAINTENANCE_LEASE_S``) —
same shape of issue, deliberately left alone here rather than folded into
this fix (out of this change's declared scope; a good follow-up).
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import UTC
from typing import Any

from app.worker.registry import (
    AGENT_LANE,
    EXTRACTION_LANE,
    HEAVY_LANE,
    INTERACTIVE_LANE,
    JOB_KINDS,
    LIGHT_LANE,
    PERSON_LANE,
    WORKFLOW_LANE,
    ClaimContext,
    Deferred,
    JobKind,
    register_kind,
)
from src.anonymization_key import ANONYMIZATION_HMAC_KEY_ENV_DEFAULT
from src.anonymization_key import AnonymizationKeyError as _AnonymizationKeyError
from src.audit_helpers import log_safe
from src.issue_answer_hold import ROUTE_JOB_KIND as ANSWER_ROUTE_JOB_KIND
from src.issue_answer_hold import TIMEOUT_JOB_KIND as ANSWER_TIMEOUT_JOB_KIND
from src.models.issue_triage import TRIAGE_JOB_KIND, TRIAGE_RETRY_IN_SECONDS
from src.ops_export.settings import RUN_LEASE_S
from src.instance_mirror.settings import JOB_KIND as MIRROR_JOB_KIND, RUN_LEASE_S as MIRROR_LEASE_S

logger = logging.getLogger(__name__)

# Shared default for every kind whose OWN work can legitimately run long
# but is protected by the worker's heartbeat rather than by this lease's
# size — see the module docstring's "Lease/retry tuning" note for the full
# reasoning. 300s is not a new number: it's the value marketplaces-sync/
# session-collector/corporate-memory (_DEFAULT_LIGHT_LEASE_S below) already
# run at, so reusing it here is the conservative choice, not an invented
# one. A 300s lease gives a 100s heartbeat cadence (lease_seconds/3): a
# dead worker's job is reclaimable within minutes, and a live one has three
# full ticks of slack before the lease could ever lapse out from under it.
_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S = 300
_SP_DELTA_LEASE_S = 120
_DEFAULT_DATA_REFRESH_LEASE_S = _DEFAULT_HEARTBEAT_PROTECTED_LEASE_S
_DEFAULT_JIRA_REFRESH_LEASE_S = 300
# One API request per organization, gently paced — a few-hundred-organization site
# takes minutes, so the lease has to outlast the whole sweep or the job would be
# reclaimed mid-run and start over. At ~0.2s pacing plus request latency this covers
# roughly 3,500 organizations; an estate materially larger than that wants a
# size-derived lease rather than a bigger constant, or it will reclaim in a loop.
#
# NOTE: this sizing shares the same shape of issue _DEFAULT_HEARTBEAT_PROTECTED_LEASE_S
# above exists to fix (the heartbeat, not this constant, is what actually keeps a live
# sweep's lease alive) — left as-is here, out of this change's declared scope; a good
# follow-up.
_DEFAULT_JIRA_ORG_REFRESH_LEASE_S = 1800
_DEFAULT_LIGHT_LEASE_S = 300
_DIRECTORY_SWEEP_LEASE_S = 1800
_PRIVATE_BATCH_PURGE_LEASE_S = 1800
_WALLET_CATALOG_SYNC_LEASE_S = 1200
# merge_adjacent_files/expire_snapshots/cleanup_old_files/VACUUM can each
# take a while over a large lake — same shape of issue
# _DEFAULT_HEARTBEAT_PROTECTED_LEASE_S above exists to fix; left as-is here,
# out of this change's declared scope, same follow-up note as
# _DEFAULT_JIRA_ORG_REFRESH_LEASE_S above.
_DEFAULT_DUCKLAKE_MAINTENANCE_LEASE_S = 900
# Expected ceiling on one extraction run (extraction.timeout_s in
# instance.yaml overrides this) — a full crawl+convert+anonymize+ingest
# pass over a real SharePoint site can legitimately run for a while. This
# is the run's own wall-clock bound, enforced INSIDE the crawl (between
# files and between delta pages) — unrelated to the job's lease below.
_DEFAULT_EXTRACTION_TIMEOUT_S = 3600
# corpus-extraction's lease used to be _extraction_timeout_seconds() plus a
# margin — tying crash-recovery speed to the run's own expected duration,
# the defect the module docstring's "Lease/retry tuning" note describes.
# It is now the same heartbeat-protected default as every other
# long-running kind, entirely independent of extraction.timeout_s.
_DEFAULT_EXTRACTION_LEASE_S = _DEFAULT_HEARTBEAT_PROTECTED_LEASE_S
# TCRD-296 C.11 — the extraction kinds' JobKind.transient_retry_in_seconds:
# a raised handler exception that `src.db_transient.is_transient_db_error`
# classifies as a connection-pool/deadlock/serialization hiccup requeues
# after this delay instead of finalizing on its first attempt (see
# `app/worker/runtime.py::_run_one`). Short relative to `retry_in_seconds`
# elsewhere in this module (300s) on purpose: this is a DB-layer blip, not a
# tenant-throttle or an outage worth minutes of backoff — long enough for
# connection-pool pressure to plausibly subside before the whole run
# restarts from its persisted per-document/per-item state.
_TRANSIENT_INGEST_RETRY_S = 60
# 2026-08-30 plan, Task 7: a full sharepoint-subtree-sweep pass (probing
# hasUniqueRoleAssignments over every folder in a mirrored scope) is
# multi-hour on a large library (spec §6.2's ~98k-folder reference) — that
# used to size the lease itself (4h), same "long job = long lease" mistake
# as corpus-extraction's old formula above. The heartbeat, not this lease,
# is what keeps a genuinely multi-hour sweep's lease alive, so this now
# gets the same small heartbeat-protected default as every other
# long-running kind too.
_DEFAULT_SP_SWEEP_LEASE_S = _DEFAULT_HEARTBEAT_PROTECTED_LEASE_S


def _data_refresh_lease_seconds() -> int:
    raw = os.environ.get("AGNES_DATA_REFRESH_LEASE_S")
    if raw is None:
        return _DEFAULT_DATA_REFRESH_LEASE_S
    try:
        return max(int(raw), 1)
    except ValueError:
        return _DEFAULT_DATA_REFRESH_LEASE_S


def _sp_sweep_lease_seconds() -> int:
    raw = os.environ.get("AGNES_SP_SWEEP_LEASE_S")
    if raw is None:
        return _DEFAULT_SP_SWEEP_LEASE_S
    try:
        return max(int(raw), 1)
    except ValueError:
        return _DEFAULT_SP_SWEEP_LEASE_S


def _run_document_reader_refresh(payload: dict):
    from src.ingest.managed_document_sync import run_document_reader_refresh

    return run_document_reader_refresh(payload["connection_id"], payload["user_id"])


def _run_data_refresh(payload: dict) -> dict | None:
    """Wrap ``app.api.sync._run_sync`` — same defaults as the HTTP trigger
    path (``tables=None`` syncs every registered table). ``payload`` may
    carry ``tables`` (list[str]) and/or ``source`` (source_type filter),
    mirroring ``POST /api/sync/trigger``'s body/`` ?source=`` params, but
    an empty payload (the scheduler's normal enqueue) behaves identically
    to the old unfiltered trigger.

    ``_run_sync`` itself acquires the module-level ``_sync_lock`` and
    fast-returns if another sync is already in flight (see its
    docstring). That fast-fail is harmless here too: the worker's HEAVY
    lane already runs at concurrency 1, so within a single worker process
    two ``data-refresh`` jobs can never be mid-handler simultaneously.
    ``_sync_lock`` is a plain ``threading.Lock`` — it is invisible across
    processes, so it does NOT guard against the legacy HTTP trigger path
    running in a separate ``api`` process (or a second worker process)
    racing this one. Cross-process serialization of the actual rebuild
    critical section is handled independently, inside
    ``SyncOrchestrator.rebuild()``/``rebuild_source()``, via
    ``src.db_pg.rebuild_lease()`` (a Postgres advisory lock; no-op on the
    DuckDB backend, where a single-process startup guard already applies).

    Job-outcome honesty (wave-2B review carry-over, W2B-4/7): ``_run_sync``
    used to swallow every failure internally (log + best-effort webhook
    notify) and return nothing, so a ``data-refresh`` job always finalized
    ``'done'`` even when the underlying sync failed outright or partially
    — ``GET /api/jobs/{id}`` had no way to show it, and the job's
    retry-on-failure semantics (``retry_in_seconds=300`` below) never
    engaged. ``_run_sync`` now returns ``True`` (clean run), ``False``
    (fatal exception or any per-table failure), or ``None`` (this call
    was a no-op — another same-process invocation already held
    ``_sync_lock``, not a failure of this job). Only ``False`` raises —
    the worker's lane-slot handler (``app/worker/runtime.py``) turns an
    uncaught exception into ``jobs_repo().fail(..., retry_in_seconds=...)``,
    so this is the sole mechanism needed for the job to record `failed`
    and retry.

    Result exposure (#1620): passes a sink dict into ``_run_sync``'s
    ``result_sink`` kwarg and returns it (the ``JobKind.handler`` contract
    already supports an ``Optional[dict]`` return — see ``app/worker/
    registry.py``'s ``JobKind`` docstring; ``agent_response`` was the
    first kind to use it) so ``GET /api/jobs/{id}``'s stored
    ``payload_json["result"]`` shows exactly which tables were
    materialized/skipped (and why — e.g. ``due_check``, ``not_in_target``)
    vs. errored on THIS run. Only reaches ``JobsRepository.complete(...,
    result=...)`` on the success path below — a raised ``RuntimeError``
    (the ``ok is False`` branch) still fails the job via ``.fail(...)``,
    which has no equivalent result slot; the per-table detail for a
    failed run remains visible in server logs and ``sync_state`` as
    before this change.
    """
    from app.api.sync import _run_sync
    from app.worker.claim_cancel import current_claim_lost_event

    result: dict = {}
    ok = _run_sync(
        payload.get("tables"), payload.get("source"), result_sink=result, cancel_event=current_claim_lost_event()
    )
    if ok is False:
        # A failed job keeps no `result`, so carry the run's tally in the
        # error text — it is what /admin/sync shows in the failure banner.
        errors = result.get("errors") or []
        failed_names = ", ".join(sorted(str(e.get("table")) for e in errors if e.get("table"))) or "see server logs"
        raise RuntimeError(
            f"data-refresh sync failed — {len(result.get('synced_tables') or [])} refreshed, "
            f"{len(result.get('skipped_unchanged') or [])} unchanged upstream (skipped), "
            f"{len(errors)} failed: {failed_names}; per-table detail in sync_state"
        )
    if ok:
        # `ok is True` here (the `False` branch above already raised) — a
        # real sync just completed in THIS call, so the extracts tree is
        # settled and safe to mirror. `ok is None` (another same-process
        # `_run_sync` held the lock) is deliberately excluded: that means a
        # sync may still be in flight elsewhere, and mirroring now could
        # read a half-written parquet.
        _maybe_enqueue_distribution_mirror()
    return result or None


def _run_analytics_rebuild(payload: dict) -> None:
    """BQ extract + master-view rebuild, enqueued by api-role admin endpoints.

    Three-plane §3.1: the api plane must not write analytics in-process. On a
    role-split deployment `POST /api/admin/register-table` / `/registry/rebuild`
    (and BQ-row updates) enqueue this kind instead of running the rebuild in a
    FastAPI BackgroundTask; single-box ``all`` deployments keep the original
    synchronous/BackgroundTask path and never enqueue it. Payload is empty —
    the rebuild is registry-wide by design (same body as the BackgroundTask
    wrapper it replaces).

    Lazy import from ``app.api.admin`` mirrors ``_run_data_refresh``'s import
    of ``app.api.sync._run_sync`` — the handler bodies live next to their HTTP
    siblings so the two invocation paths can't drift.
    """
    from app.api.admin import _materialize_bigquery_extract

    result = _materialize_bigquery_extract() or {}
    errors = result.get("errors") or []
    if errors:
        raise RuntimeError(f"analytics-rebuild surfaced {len(errors)} error(s); first: {errors[:3]}")


def _run_data_app_tables_rebuild(payload: dict) -> None:
    from src.data_apps.tables_service import run_owed_rebuild

    run_owed_rebuild(payload["source"])


def _run_collections_purge(payload: dict) -> None:
    """Derived-table purge for a deleted/reingested collection/file
    (extract.duckdb surgery + ``rebuild_source``), enqueued by api-role
    collection deletes and reingests.

    ``payload``: ``corpus_id`` (required), ``file_id`` (optional — present for
    a single-file delete or reingest, absent for a whole-collection delete),
    ``reingest_after_purge`` (optional, only set alongside ``file_id`` by
    ``reingest_file``) — when true, ``ingest_file`` runs immediately after the
    purge, in this same job, so the purge always completes before the
    re-ingest starts. Decoupling them (enqueue purge, schedule ingest
    separately) would let the purge land *after* the re-ingest and delete the
    freshly rebuilt table — same §3.1 rationale and single-box behavior as
    ``_run_analytics_rebuild``.
    """
    from app.api.collections import (
        _purge_derived_tabular_row_for_file,
        _purge_derived_tabular_rows,
        _reingest_queued_file,
    )

    corpus_id = payload["corpus_id"]
    file_id = payload.get("file_id")
    content = payload.get("purge_content")
    if file_id and payload.get("reingest_after_purge"):
        _reingest_queued_file(corpus_id, file_id)
    elif file_id:
        _purge_derived_tabular_row_for_file(corpus_id, file_id)
    elif not content:
        _purge_derived_tabular_rows(corpus_id)

    if content:
        _purge_released_content(payload, content)


def _run_collections_rebuild(payload: dict) -> None:
    from src.ingest.collection_rebuild import rebuild_collection

    rebuild_collection(payload["corpus_id"])


def _purge_released_content(payload: dict[str, Any], content: str) -> None:
    from connectors.sharepoint.site_registration import _drop_drive_state, purge_collection_files
    from src.repositories import file_corpora_repo
    from src.sharepoint_access.connection_removal import collection_routed

    corpus_id = payload["corpus_id"]
    sharepoint_only = content == "sharepoint"

    def wanted() -> bool:
        if file_corpora_repo().get(corpus_id) is not None and not sharepoint_only:
            return False
        return not (
            sharepoint_only
            and collection_routed(corpus_id, excluding_connection_id=payload.get("exclude_connection_id"))
        )

    if not wanted():
        return
    purged = purge_collection_files(
        corpus_id, trigger="collection_purge", sharepoint_only=sharepoint_only, proceed=wanted
    )
    if purged and payload.get("connection_id") and payload.get("state_keys"):
        _drop_drive_state(payload["connection_id"], payload["state_keys"])
    if not sharepoint_only:
        from src.facts.collection_scope import drop_ledger

        drop_ledger(corpus_id)


def _maybe_enqueue_distribution_mirror() -> None:
    """Enqueue a ``distribution-mirror`` job after a successful
    ``data-refresh`` (wave-2H WF-3) — but only when signed-URL distribution
    is actually configured. Legacy/no-store instances must never accumulate
    ``distribution-mirror`` rows in the ``jobs`` table for nothing; checking
    ``object_store()`` here (not just relying on the handler's own no-op
    guard) keeps the queue clean on every sync for the common case.

    Mirrors the Jira webhook's enqueue-and-log-on-failure shape
    (``connectors/jira/service.py::trigger_incremental_transform``):
    best-effort, a failure to enqueue must never fail the ``data-refresh``
    job that already succeeded.
    """
    from src.object_store import object_store

    if object_store() is None:
        return
    try:
        from src.repositories import jobs_repo

        jobs_repo().enqueue("distribution-mirror", {}, idempotency_key="distribution-mirror")
    except Exception:
        logger.warning("distribution-mirror: failed to enqueue follow-up job", exc_info=True)


def _run_marketplaces_sync(payload: dict) -> None:
    """Wrap ``src.marketplace.sync_marketplaces`` — the body behind
    ``POST /api/marketplaces/sync-all``. No payload fields are consumed;
    it always syncs every registered (non-builtin) marketplace, same as
    the HTTP endpoint."""
    from src.marketplace import sync_marketplaces

    sync_marketplaces()


def _run_session_collector(payload: dict) -> None:
    """Wrap ``services.session_collector.collector.run`` — the body
    behind ``POST /api/admin/run-session-collector``. Called with the
    same ``dry_run=False, verbose=False`` defaults as that endpoint."""
    from services.session_collector import collector

    collector.run(dry_run=False, verbose=False)


def _run_jira_refresh(payload: dict) -> None:
    """Refresh Jira's ``_meta``, then rebuild the source's master views.

    Wraps ``SyncOrchestrator().rebuild_source("jira")`` — previously called
    inline from ``connectors/jira/service.py``'s
    ``trigger_incremental_transform`` after every webhook-driven incremental
    parquet transform. Now enqueued instead (see that module), deduped via the
    ``"jira-refresh"`` idempotency key so a burst of webhook events collapses
    into a single rebuild.

    The ``update_meta`` pass moved here from the per-event transform. Two
    reasons, one of them a live incident:

    * **Correctness.** ``update_meta`` opens ``extract.duckdb`` for writing while
      the rebuild ATTACHes the same file, and DuckDB is single-writer. Losing
      that ATTACH is only logged, and the rebuild then swaps in a freshly built
      analytics DB with no Jira views — so the tables disappear until some later
      rebuild wins. Running both here puts them in one sequential process
      instead of racing across a burst.
    * **Cost.** Per event it was a write-open plus a full count over every
      partition of all six tables. Per coalesced rebuild it is once.

    Doing it *before* the rebuild matters on a fresh install: ``update_meta``
    creates ``extract.duckdb`` when it is missing, and ``rebuild_source``
    returns early when there is no such file to attach.

    Data freshness does not depend on any of this — the views inside
    ``extract.duckdb`` glob the parquet per query, so a written partition is
    served immediately. ``_meta`` holds the catalog's row/size numbers only.
    """
    from connectors.jira.extract_init import JIRA_TABLES, get_default_output_dir, update_meta
    from src.orchestrator import SyncOrchestrator, rebuild_mutex

    try:
        extract_dir = get_default_output_dir()
        # Under the same mutex `rebuild()`/`rebuild_source()` take — the pattern
        # `_run_ducklake_maintenance` below already follows. Running in the HEAVY
        # lane (concurrency 1) serialises this against the rebuild on the next
        # line, but NOT against the other processes that rebuild: API startup,
        # the admin and sync endpoints, collections, tabular ingest. Those ATTACH
        # this same file, and DuckDB is single-writer, so without the mutex a
        # rebuild elsewhere can still collide with this loop.
        #
        # Held around the loop ONLY. `rebuild_source` acquires the same mutex
        # itself, so keeping it across that call would deadlock.
        with rebuild_mutex():
            for table_name in JIRA_TABLES:
                update_meta(extract_dir, table_name)
    except Exception as meta_err:
        # Non-fatal, exactly as it was on the per-event path: stale catalog
        # numbers must not cost us the rebuild that publishes the data.
        logger.warning(f"Could not update Jira extract.duckdb _meta: {meta_err}")

    SyncOrchestrator().rebuild_source("jira")


def _run_jira_org_refresh(payload: dict) -> None:
    """Rebuild the Jira ``organizations`` dimension from the organization API.

    Resolves the organization ids that ``issues.organization_ids`` carries to a
    current name plus whichever organization detail fields the operator configured
    (``JIRA_ORG_DETAIL_FIELDS``) — the join path from a ticket to whatever those
    details point at, without matching on organization names, which drift on rename.

    Enqueued by the scheduler on a daily cadence, not per webhook: organization
    membership and details change on a scale of weeks, and the refresh costs one API
    request per organization because the CSM API exposes no bulk read that returns
    detail *ids* (see ``JiraService.fetch_organization``). A day-stale name is
    immaterial; a per-event refresh would spend hundreds of requests to learn nothing.

    This handler triggers no rebuild itself, but ``refresh_organizations`` enqueues a
    coalesced ``jira-refresh`` after a successful write, and that enqueue is
    load-bearing rather than housekeeping: ``_attach_and_create_views`` skips any
    ``_meta`` row whose inner object did not exist when it ran, so on the first
    refresh the table would otherwise stay invisible in the master database. It also
    refreshes this table's ``_meta`` row (under ``rebuild_mutex()``) for the catalog's
    row/size numbers. Failures propagate so the job retries rather than silently
    leaving the dimension stale.
    """
    from connectors.jira.organizations import FAILURE_REASONS, refresh_organizations

    stats = refresh_organizations()
    reason = stats.get("skipped_reason")

    # A run that published nothing it should have must not finalize `done`. Raising puts
    # the refusal in job history and gets the job retried; returning quietly meant a
    # total outage — or the mass-removal guard, which deliberately never self-clears —
    # looked like a healthy nightly run indefinitely, with one ERROR log line as the only
    # signal (Devin Review on #1274). `FAILURE_REASONS` is shared with the CLI so the two
    # surfaces cannot drift on what counts as failure.
    if reason in FAILURE_REASONS:
        raise RuntimeError(
            f"Jira organization refresh did not publish: {reason} "
            f"({stats.get('written')} written, {stats.get('preserved')} preserved, "
            f"{stats.get('removed')} removed, {stats.get('failed')} failed)"
        )

    if reason:
        logger.info(f"Jira organization refresh skipped: {reason}")
        return

    logger.info(
        "Jira organization refresh: %s written, %s preserved, %s removed, %s failed",
        stats.get("written"),
        stats.get("preserved"),
        stats.get("removed"),
        stats.get("failed"),
    )


def _ducklake_expire_older_than_sql(retention_days: int) -> str:
    """Build the ``older_than => ...`` argument for ``ducklake_expire_snapshots``,
    enforcing :func:`src.analytics_backend.ducklake_min_retention_floor_seconds`
    as an absolute safety floor.

    ``ducklake_snapshot_retention_days()`` deliberately allows ``0`` ("no
    retention grace" — see its docstring), but ``0`` with no further
    guardrail would let this job expire a snapshot a live analyst query is
    still reading from: there is no hard statement timeout on local
    DuckLake queries (nothing in this codebase caps how long
    ``agnes query`` / ``/api/query`` can run), so a long-running query
    holding a reference to "the current snapshot at the time it started"
    must not have that snapshot pulled out from under it mid-query.

    ``retention_days * 86400`` is compared against the floor in seconds;
    whenever the configured retention is below the floor (in practice only
    ``retention_days == 0``, since any ``retention_days >= 1`` is already
    ``86400s >= `` the 3600s default floor), the clamped floor value is
    used instead — expressed in seconds (not days) so the clamp doesn't
    round down to zero days again. A warning is logged so an operator who
    intentionally configured aggressive reclamation knows why the actual
    cutoff differs from what they set.
    """
    from src.analytics_backend import ducklake_min_retention_floor_seconds

    floor_seconds = ducklake_min_retention_floor_seconds()
    retention_seconds = retention_days * 86400
    if retention_seconds < floor_seconds:
        logger.warning(
            "ducklake-maintenance: configured snapshot_retention_days=%d (%ds) is below the "
            "%ds safety floor (max plausible in-flight analytic query duration + margin) — "
            "clamping older_than to now() - %ds so an active reader's held snapshot is never "
            "expired out from under it",
            retention_days,
            retention_seconds,
            floor_seconds,
            floor_seconds,
        )
        return f"now() - INTERVAL '{floor_seconds} seconds'"
    # retention_days is always a non-negative int (validated by
    # ducklake_snapshot_retention_days()) — safe to interpolate directly
    # into the INTERVAL literal.
    return f"now() - INTERVAL '{retention_days} days'"


def _record_ducklake_snapshot_age(conn) -> None:
    """Populate ``agnes_ducklake_snapshot_age_seconds`` (spec §3.7) from
    the newest ``snapshot_time`` in ``ducklake_snapshots('lake')``, using
    the writer connection the maintenance CALLs just ran on.

    Best-effort: any failure (extension quirk, empty lake, a fake/spy
    connection in a test that doesn't implement ``fetchone``) is logged
    and swallowed — a metrics read must never fail the maintenance job.
    Naive timestamps (never observed against the real ``ducklake``
    extension, but defensive) are treated as UTC, mirroring
    ``_QueuedJobsCollector``'s same normalization in
    ``app/observability/metrics.py``.
    """
    try:
        from datetime import datetime

        from app.observability.metrics import record_ducklake_snapshot_age

        row = conn.execute("SELECT max(snapshot_time) FROM ducklake_snapshots('lake')").fetchone()
        if row is None or row[0] is None:
            return
        snapshot_time = row[0]
        if snapshot_time.tzinfo is None:
            snapshot_time = snapshot_time.replace(tzinfo=UTC)
        else:
            snapshot_time = snapshot_time.astimezone(UTC)
        age_seconds = max((datetime.now(UTC) - snapshot_time).total_seconds(), 0.0)
        record_ducklake_snapshot_age(age_seconds)
    except Exception:
        logger.exception("ducklake-maintenance: failed to record snapshot-age metric (non-fatal)")


def _run_ducklake_maintenance(payload: dict) -> None:
    """Run the POC-verified DuckLake maintenance sequence on the writer
    session, in order:

    1. ``CALL lake.merge_adjacent_files()`` — compacts small adjacent
       Parquet files written by successive copy-ingest rebuilds.
    2. ``CALL ducklake_expire_snapshots('lake', older_than => now() -
       INTERVAL '<N> days')`` — drops catalog snapshots older than the
       configured retention window (``src.analytics_backend
       .ducklake_snapshot_retention_days()``, default 7 days; floored by
       :func:`_ducklake_expire_older_than_sql`), freeing the files that
       only they referenced for step 3 to reclaim.
    3. ``CALL ducklake_cleanup_old_files('lake', cleanup_all => true)`` —
       physically deletes data files no longer referenced by any
       remaining snapshot.
    4. Catalog ``VACUUM`` (``src.ducklake_session.vacuum_ducklake_catalog``)
       — Postgres-catalog only; a no-op (logged, not an error) on a
       DuckDB-file catalog, which has no equivalent storage-compaction
       VACUUM.

    After the CALL sequence (still on the same writer connection, before
    it's closed) :func:`_record_ducklake_snapshot_age` populates
    ``agnes_ducklake_snapshot_age_seconds`` — this job's own (daily)
    cadence is the natural refresh point for that gauge (spec §3.7).

    Every CALL signature here was verified directly against the real
    ``ducklake`` extension (DuckDB 1.5.2) before being written — see the
    task 5 report for the scratch session that exercised each one
    (snapshot count dropping from N to 1 after
    ``ducklake_expire_snapshots`` + ``ducklake_cleanup_old_files``, and a
    direct ``psycopg`` ``VACUUM`` against a live pgserver-backed catalog).

    **No-op on the legacy backend.** A ``ducklake-maintenance`` job can
    only ever be enqueued by this instance's own scheduler row (daily,
    see ``services/scheduler/__main__.py::build_jobs``), but the backend
    could have been flipped back to ``legacy`` between the job being
    queued and a worker claiming it (or a stray manual enqueue via
    ``POST /api/jobs`` on a legacy instance) — checking here, not just
    trusting the scheduler's own gate, makes a stray/stale enqueue
    harmless instead of raising ``ducklake`` extension errors against a
    backend that was never attached.

    **Mutual exclusion with rebuild (wave-2G Task 5 review carry-over,
    finding 1-concurrency).** ``ducklake-maintenance`` (LIGHT lane) and
    ``SyncOrchestrator.rebuild()``/``rebuild_source()`` (HEAVY lane, via
    ``data-refresh``/``jira-refresh``) both write the lake through the
    same ``get_ducklake_write()`` singleton, and both lanes run in the
    same worker process on independent OS threads (see
    ``app/worker/runtime.py``) — so a long rebuild running past this job's
    schedule could otherwise race a catalog-wide expire/cleanup pass
    against an in-progress per-table ``CREATE OR REPLACE TABLE``. Wrapping
    the whole write section in ``src.orchestrator.rebuild_mutex()`` — the
    identical in-process lock + cross-process Postgres advisory lease pair
    ``rebuild()``/``rebuild_source()`` already take, in the same order —
    makes maintenance and rebuild mutually exclusive without introducing a
    second lock-acquisition order (which would risk deadlock).
    """
    from src.analytics_backend import analytics_backend, ducklake_snapshot_retention_days

    if analytics_backend() != "ducklake":
        logger.info("ducklake-maintenance: analytics.backend is not 'ducklake' — no-op")
        return

    from src.ducklake_session import get_ducklake_write, vacuum_ducklake_catalog
    from src.orchestrator import rebuild_mutex

    retention_days = ducklake_snapshot_retention_days()
    older_than_sql = _ducklake_expire_older_than_sql(retention_days)

    with rebuild_mutex():
        conn = get_ducklake_write()
        try:
            conn.execute("CALL lake.merge_adjacent_files()")
            conn.execute(f"CALL ducklake_expire_snapshots('lake', older_than => {older_than_sql})")
            conn.execute("CALL ducklake_cleanup_old_files('lake', cleanup_all => true)")
            _record_ducklake_snapshot_age(conn)
        finally:
            conn.close()

        vacuumed = vacuum_ducklake_catalog()

    logger.info(
        "ducklake-maintenance: merge/expire(retention=%dd, older_than=%s)/cleanup done; catalog VACUUM %s",
        retention_days,
        older_than_sql,
        "ran" if vacuumed else "skipped (file catalog)",
    )


def _run_analytics_migrate(payload: dict) -> None:
    """Wrap ``SyncOrchestrator().migrate_to_backend(to)`` — the body
    behind ``POST /api/admin/analytics/migrate`` (wave-2G Task 6).

    ``payload["to"]`` is ``"ducklake"`` or ``"legacy"``, already validated
    by the endpoint before enqueueing (an unknown value re-raises via
    ``migrate_to_backend``'s own ``ValueError``, which the worker turns
    into a failed job the same way any other handler exception does).
    Unlike ``data-refresh``/``jira-refresh``, this rebuilds into the
    EXPLICITLY named target backend regardless of the currently
    configured ``analytics.backend`` — see ``migrate_to_backend``'s
    docstring for why that distinction matters (config is boot-time
    cached, not hot-reloaded)."""
    from src.orchestrator import SyncOrchestrator

    SyncOrchestrator().migrate_to_backend(payload.get("to"))


def _run_distribution_mirror(payload: dict) -> None:
    """Mirror every downloadable local/materialized parquet to the
    configured object store, then write the marker index of what's
    currently mirrored (wave 2-H, WF-3 — see
    ``docs/superpowers/plans/2026-07-20-three-plane-wave2h-distribution.md``).

    **Clean no-op, no ``boto3`` import** when
    ``src.object_store.object_store()`` returns ``None`` (signed-URL
    distribution off, or no store configured) — the common case for
    every S/M-tier instance and any instance that never installed the
    ``distribution`` extra. This check happens before any other import in
    this function, so a legacy instance never even imports ``boto3``.

    Enumerates the same download set ``agnes pull`` computes
    (``cli/lib/pull.py``): ``sync_state`` rows whose registry
    ``query_mode`` is ``local`` or ``materialized``, excluding
    ``server_only`` rows (kept fresh server-side, never distributed as a
    parquet). Joined against ``table_registry`` by id first, name second
    (B1 — ``sync_state.table_id`` is the registry id when a matching row
    existed at write time, ``src.sync_state_key``); either way, the STEM
    used for the on-disk lookup and the object-store key is always
    ``table_registry.name`` — the extractor / materialize pass's filename
    contract, a separate convention this key migration does not touch —
    the same resolution ``app/api/sync.py::_build_manifest_for_user`` does
    for the manifest's flat ``tables{}`` dict.

    **Single-file tables only.** A partitioned table (``sync_state.parts`` set)
    is a directory of per-period parquets and has no single object to mirror or
    presign; ``agnes pull`` fetches its parts over the app-served
    ``/api/data/<id>/download?part=`` route, which never consults the mirror.
    See the skip below.

    The md5 compared/stamped is ``sync_state.hash`` — the SAME hash the
    manifest exposes to ``agnes pull`` (computed once, in
    ``src.orchestrator._update_sync_state`` / the materialized-pass
    equivalent) — so the marker index and the manifest never disagree about
    "is this the current content".

    That claim used to be merely ASSERTED — the value uploaded and stamped
    was ``sync_state.hash`` itself, read from the DB, never checked against
    the bytes ``put_file`` actually sent. Issue #1360: a concurrent sync
    landing between the ``head_md5`` network round trip above and the
    upload (no lock spans that window) could rewrite the on-disk parquet in
    between, producing an object whose stamped md5 permanently disagreed
    with its own content — undetectable afterwards, since every later run
    only ever compares that stamp (a label) against ``sync_state.hash``
    (another label). Now it is VERIFIED: immediately before a table's
    object would be uploaded, :func:`src.object_store.hash_file_md5`
    streams the on-disk parquet and the result is compared against
    ``sync_state.hash`` — the same "hash exactly what you are about to
    send, from one read, right before sending it" rule
    ``app/api/data.py::_serve_part_self_describing`` established for the
    app-served part-download response (``X-Agnes-Content-MD5`` /
    ``src.distribution.CONTENT_MD5_HEADER``). A disagreement means the
    parquet moved under the mirror since the ``sync_state`` read above; the
    table is SKIPPED this run rather than published under a stamp that no
    longer describes its bytes, and the next run reconciles once the race
    has settled. Only the about-to-upload path re-hashes — a table whose
    object is already stamped with ``sync_state.hash`` is still skipped on
    the label comparison alone (below), so an unchanged table costs exactly
    the one ``head_md5`` round trip it always has, never an extra local
    read of a potentially multi-GB parquet.

    Idempotent: a table whose object already carries the current md5
    (``head_md5(key) == current_md5``) is skipped, not re-uploaded. Per-file
    failures (network blip, permissions, a parquet that vanished or changed
    mid-race) are logged and do not abort the run — a partial mirror is
    safe, since the marker index below only lists tables that ARE currently
    mirrored AND whose content was just verified to match; WF-2's manifest
    presign reads that index and simply omits ``signed_url`` for anything
    not in it, so the client falls back to the app-served download path.
    """
    from src.object_store import object_store

    store = object_store()
    if store is None:
        logger.info("distribution mirror: no object store configured, skipping")
        return

    from app.utils import LocalParquetIndex, resolve_local_parquet
    from src.distribution import write_mirror_index
    from src.object_store import hash_file_md5
    from src.repositories import sync_state_repo, table_registry_repo
    from src.source_access.stored_results import distribution_withheld_ids
    from src.sync_state_key import is_orphan_sync_state_row, registry_row_for_sync_state_row

    all_tables = table_registry_repo().list_all()
    registry_by_id = {t["id"]: t for t in all_tables}
    registry_by_name = {t["name"]: t for t in all_tables}
    withheld_ids = distribution_withheld_ids(all_tables)

    uploaded = 0
    skipped = 0
    raced = 0
    failed = 0
    withdrawn = 0
    mirrored: dict[str, str] = {}
    parquet_index = LocalParquetIndex()

    for state in sync_state_repo().get_all_states():
        raw_table_id = state["table_id"]
        # B1: sync_state.table_id is the registry id when a matching row
        # existed at write time (src.sync_state_key); a legacy/unmatched
        # row is still name-keyed. Either way, the parquet actually on disk
        # is named after `table_registry.name` (the extractor / materialize
        # pass's own filename contract, unrelated to this key), so every
        # filesystem / object-store touch below resolves that STEM off the
        # registry row, never off the raw sync_state key.
        #
        # #2606: which of the two the key is comes off the row's own
        # `key_kind` through the shared resolver, so an orphan keyed by the
        # NAME of an unregistered table can no longer land, id-first, on an
        # unrelated live table and mirror ITS object under the orphan's hash.
        reg = registry_row_for_sync_state_row(state, registry_by_id, registry_by_name) or {}
        if is_orphan_sync_state_row(state, registry_by_id, registry_by_name):
            # Same decided policy as the manifest: a row that declares a
            # provenance no registry row answers to is an orphan, and an
            # orphan is not distributed — either kind, since an id-keyed row
            # whose id is gone is what a failed unregister cleanup leaves.
            # A legacy `'unknown'` row keeps falling through to the
            # local/materialized checks below exactly as before.
            logger.info(
                "distribution mirror: skipping %r — sync_state row whose declared provenance "
                "matches no table_registry row (see #2606)",
                raw_table_id,
            )
            continue
        stem = reg.get("name") or raw_table_id
        query_mode = reg.get("query_mode") or "local"
        if query_mode not in ("local", "materialized"):
            continue
        if reg.get("server_only"):
            continue
        if (reg.get("source_type") or "") == "bigquery" and (
            withheld_ids is None or str(reg.get("id")) in withheld_ids
        ):
            if withheld_ids is not None and _withdraw_mirrored_parquet(store, f"{stem}.parquet"):
                withdrawn += 1
            continue
        current_md5 = state.get("hash") or ""
        if not current_md5:
            # Never successfully synced yet — nothing on disk to mirror.
            continue
        if state.get("parts") is not None:
            # Partitioned table — its data is a DIRECTORY of per-period parquets,
            # while this mirror addresses exactly ONE `<table_id>.parquet` object
            # per table (and `_maybe_attach_signed_url` hands the client exactly
            # one presigned URL for it). Analysts still get the table: `agnes
            # pull` syncs it part-by-part over the app-served
            # `/api/data/<id>/download?part=` route, which never consults the
            # mirror. So this is a presign-acceleration gap, not a distribution
            # gap — mirroring per-part objects would have to change the manifest
            # and the CLI together, so it stays out of the read-surface fix.
            #
            # Skipped EXPLICITLY rather than by falling into the single-file
            # lookup below, whose "no on-disk parquet found" warning told
            # operators a healthy table's sync was broken.
            logger.debug(
                "distribution mirror: %s is partitioned, distributed via the app-served part route",
                stem,
            )
            continue
        parquet_path = resolve_local_parquet(stem, reg.get("source_type"), parquet_index=parquet_index)
        if parquet_path is None:
            logger.warning("distribution mirror: no on-disk parquet found for %s, skipping", stem)
            continue

        key = f"{stem}.parquet"
        try:
            existing_md5 = store.head_md5(key)
        except Exception:
            logger.exception("distribution mirror: head_md5 failed for %s", stem)
            failed += 1
            continue

        if existing_md5 == current_md5:
            skipped += 1
            mirrored[stem] = current_md5
            continue

        # About to publish — hash the bytes we are actually about to send
        # (streamed, one read) rather than trusting `current_md5` blindly.
        # `head_md5` disagreeing only means "this object needs a refresh";
        # it is not license to upload whatever happens to be on disk.
        try:
            actual_md5 = hash_file_md5(parquet_path)
        except Exception:
            logger.exception("distribution mirror: could not hash on-disk parquet for %s", stem)
            failed += 1
            continue

        if actual_md5 != current_md5:
            # The parquet moved under the mirror since `sync_state` was read
            # above — a concurrent sync landed in the window `head_md5`'s
            # network round trip sits in (issue #1360; no lock spans it).
            # Publishing now would stamp bytes that no longer match the
            # label, so leave whatever object is already there untouched
            # and let the next run reconcile once the race has settled.
            logger.info(
                "distribution mirror: %s changed on disk since sync_state was read, skipping this run "
                "(sync_state %s, on-disk %s)",
                stem,
                current_md5[:12],
                actual_md5[:12],
            )
            raced += 1
            continue

        try:
            store.put_file(parquet_path, key, md5=actual_md5)
        except Exception:
            logger.exception("distribution mirror: upload failed for %s", stem)
            failed += 1
            continue

        uploaded += 1
        mirrored[stem] = actual_md5

    write_mirror_index(store, mirrored)

    logger.info(
        "distribution mirror: uploaded=%d skipped=%d raced=%d failed=%d withdrawn=%d mirrored_total=%d",
        uploaded,
        skipped,
        raced,
        failed,
        withdrawn,
        len(mirrored),
    )


def _withdraw_mirrored_parquet(store: Any, key: str) -> bool:
    try:
        if store.head_md5(key) is None:
            return False
        store.delete_object(key)
    except Exception:
        logger.exception("distribution mirror: could not withdraw %s", key)
        return False
    return True


_DEFAULT_AGENT_RESPONSE_JOB_TIMEOUT_S = 1800
_AGENT_RUN_START_LEASE_S = 120

#: Prefix marking a `_run_agent_response` failure as a concurrency-cap hit —
#: see the handler's `except ConcurrencyCapHit` branch below. Duplicated
#: (not imported) into `app/api/agent_runtime.py::_serialize_job`, which
#: parses it back out of the persisted `jobs.error` string to surface a
#: structured `{"code": "concurrency_cap", ...}` — same
#: HEAVY_LANE/LIGHT_LANE-style duplication rationale as `app/worker/registry
#: .py`'s module docstring: the CONTRACT is the string value, not which
#: module owns the source of truth for it.
CONCURRENCY_CAP_ERROR_PREFIX = "concurrency_cap: "

UNDELIVERED_PROMPT_ERROR = (
    "Agnes could not confirm that the agent received the prompt. Check the agent's conversation before "
    "starting it again, so the work is not done twice."
)

#: Prefix marking a `_run_agent_response` failure as a `response_format`
#: schema-validation failure (V1b Task 7, C13). Duplicated (not imported)
#: into `app/api/agent_runtime.py::_serialize_error` — same rationale as
#: `CONCURRENCY_CAP_ERROR_PREFIX` above. Unlike that prefix, the remainder
#: of the string here is a JSON object (`code`/`message`/`session_id`/
#: `usage`/`raw_answer`) rather than a plain message, since the caller needs
#: more than a one-line hint to recover the paid-for answer.
SCHEMA_VALIDATION_ERROR_PREFIX = "schema_validation_failed: "

#: Prefix of the error a job fails with when its turn ended on an engine
#: `error` frame with no answer (refused, runner crashed, a budget cap). Same
#: JSON-body contract as `SCHEMA_VALIDATION_ERROR_PREFIX` (`code` = the
#: frame's kind, `message`, `session_id`, `usage`) so the job reads `failed`
#: everywhere — its status, the `job.failed` webhook, `agnes agent ask` — and
#: the run row still gets the session and the tokens the turn spent.
TURN_FAILED_ERROR_PREFIX = "turn_failed: "

#: Prefix of the error a job fails with when its answer could not be CHECKED against the
#: requested schema because the evaluator itself failed
#: (`app.chat.structured_output.EvaluatorUnavailable`): a service fault, not a verdict on the
#: schema. Same JSON-body contract as `SCHEMA_VALIDATION_ERROR_PREFIX` (`code`, `message`,
#: `session_id`, `usage`, `raw_answer`), so the paid answer survives on the job and the run row.
EVALUATOR_UNAVAILABLE_ERROR_PREFIX = "evaluator_unavailable: "

MANDATE_REFUSED_ERROR_PREFIX = "mandate_refused: "

JOB_CREATED_AT_PAYLOAD_KEY = "_job_created_at"

JOB_ID_PAYLOAD_KEY = "_job_id"


def _legacy_run_bind(payload: dict) -> dict:
    from src.repositories import use_pg

    if not use_pg():
        return {}
    from src.repositories import agent_runs_repo
    from src.repositories.agent_runs_pg import BIND_MISSING, RunDispatchRefused

    runs = agent_runs_repo()
    job_id = payload.get(JOB_ID_PAYLOAD_KEY)
    run_id = payload.get("run_id")
    if not run_id and job_id:
        row = runs.get_by_job_id(job_id)
        run_id = row["id"] if row else None
    if not run_id:
        raise RunDispatchRefused(BIND_MISSING)

    def bind(chat_id: str, turn_id: str) -> str:
        return runs.bind_dispatch(run_id, chat_id, turn_id, job_id=job_id)

    return {"bind_run": bind, "run_id": run_id}


def _dispatch_refused_error(exc: Any) -> str:
    return f"{TURN_FAILED_ERROR_PREFIX}{json.dumps({'code': exc.code, 'message': str(exc), 'session_id': None})}"


def _agent_run_minutes(agent_id: str | None) -> int | None:
    if not agent_id:
        return None
    from app.agent_execution_policy import load_effective_profile
    from app.switches import switch_value

    if not switch_value("scout_runtime"):
        return None
    minutes = (load_effective_profile(agent_id) or {}).get("max_run_minutes")
    return int(minutes) if minutes else None


def _agent_response_job_timeout_seconds(agent_id: str | None = None) -> int:
    minutes = _agent_run_minutes(agent_id)
    if minutes:
        return minutes * 60
    raw = os.environ.get("AGNES_AGENT_RESPONSE_JOB_TIMEOUT_S")
    if raw is None:
        return _DEFAULT_AGENT_RESPONSE_JOB_TIMEOUT_S
    try:
        return max(int(raw), 1)
    except ValueError:
        return _DEFAULT_AGENT_RESPONSE_JOB_TIMEOUT_S


def _run_agent_message_deliver(payload: dict) -> Any:
    from app.worker.kinds_agent_message import run_agent_message_deliver

    return run_agent_message_deliver(payload, _agent_response_job_timeout_seconds(payload.get("agent_id")))


def _agent_response_origin(payload: dict) -> str | None:
    from src.source_access.session_origin import stored_origin

    return stored_origin(payload.get("origin"))


def _run_agent_response(payload: dict) -> dict:
    """Task 9's ``agent_response`` handler — see the module docstring's
    ``agent_response`` entry for the ``"fresh"``/``"continue"`` mode split
    and the cross-loop dispatch rationale.

    Returns a result dict (NOT ``None``, unlike every other kind here) —
    ``app/worker/runtime.py`` passes it through to
    ``jobs_repo().complete(..., result=...)``.
    """
    import asyncio

    from src.workflows.agent_claims import assert_managed_session_allowed

    assert_managed_session_allowed(payload.get("agent_id"), payload.get("workflow_step"))
    if payload.get("mode") == "continue" and payload.get("chat_id"):
        from src.repositories import chat_session_repo
        from src.workflows.agent_claims import assert_session_may_use_agent

        assert_session_may_use_agent(chat_session_repo().get_session(payload["chat_id"]))

    from app.chat.manager import (
        ConcurrencyCapHit,
        UserMessagePersistedButUndelivered,
        get_current_chat_loop,
        get_current_chat_manager,
    )

    manager = get_current_chat_manager()
    loop = get_current_chat_loop()
    if manager is None or loop is None:
        # Defensive only — should be unreachable post-fix: `register_all_kinds()`
        # (this module's own caller-facing entry point) only registers
        # `agent_response` when `get_current_chat_manager()` is non-None at
        # registration time (see its docstring), so a process without a live
        # chat manager never has this kind in `JOB_KINDS` and therefore never
        # claims (or runs) one of these jobs in the first place. Kept as a
        # fail-closed guard in case that invariant is ever violated (e.g. a
        # future direct-dispatch caller that bypasses the registry).
        raise RuntimeError("agent_response: chat is disabled on this worker process")

    from app.chat.headless import await_completion, run_one_shot
    from src.repositories.agent_runs_pg import RunDispatchRefused
    from src.wallet.mandates import MandateRefused

    timeout_s = _agent_response_job_timeout_seconds(payload.get("agent_id"))
    mode = payload.get("mode", "fresh")
    if mode == "continue" and payload.get("runtime") == "tools":
        from app.chat import tool_runtime

        coro = tool_runtime.await_result(
            chat_id=payload["chat_id"], turn_id=payload.get("expected_turn_id"), timeout_s=timeout_s
        )
    elif mode == "continue":
        coro = await_completion(
            manager,
            chat_id=payload["chat_id"],
            timeout_s=timeout_s,
            agent_id=payload.get("agent_id"),
            owner_user_id=payload.get("owner_user_id"),
            expected_turn_id=payload.get("expected_turn_id"),
        )
    else:
        from app.chat.agent_start_deadline import start_deadline_guard

        mandate_kwargs: dict = {}
        if payload.get("mandate") is not None:
            from src.wallet.mandates import MandateSpec

            mandate_kwargs = {
                "mandate": MandateSpec(**payload["mandate"]),
                "mandate_id": payload.get("mandate_id"),
            }
        if payload.get("response_format") is not None:
            mandate_kwargs["response_format"] = payload["response_format"]
        if payload.get("workflow_step") is not None:
            from src.workflows.agent_steps import step_launch_kwargs

            mandate_kwargs.update(step_launch_kwargs(payload["workflow_step"]))
        try:
            bind_kwargs = _legacy_run_bind(payload)
        except RunDispatchRefused as exc:
            raise RuntimeError(_dispatch_refused_error(exc)) from exc
        coro = run_one_shot(
            manager,
            user_email=payload["owner_email"],
            agent_id=payload.get("agent_id"),
            prompt=payload["prompt"],
            timeout_s=timeout_s,
            owner_user_id=payload.get("owner_user_id"),
            origin=_agent_response_origin(payload),
            start_guard=start_deadline_guard(payload.get(JOB_CREATED_AT_PAYLOAD_KEY)),
            background=True,
            **mandate_kwargs,
            **bind_kwargs,
        )
    # `run_coroutine_threadsafe` schedules onto the loop the live
    # ChatManager actually runs on (this handler itself executes in a
    # worker THREAD, via `asyncio.to_thread` — see `app/worker/runtime.py`);
    # `.result(timeout=...)` blocks this thread until that coroutine
    # resolves, with a grace margin over the coroutine's own internal
    # wait so a same-duration race doesn't spuriously time out the OUTER
    # call before the inner `asyncio.wait_for` has a chance to return.
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    try:
        run_result = future.result(timeout=timeout_s + 60)
    except ConcurrencyCapHit as exc:
        # `run_one_shot`'s `create_session()` call hit the per-user
        # concurrency cap (`"fresh"` mode only — `await_completion`, the
        # `"continue"` mode, never creates a session). Re-raised with a
        # recognizable prefix (not the bare `ConcurrencyCapHit` message) so
        # `_run_one`'s generic `except Exception` -> `jobs_repo().fail(...,
        # str(exc), ...)` persists an `error` string
        # `app/api/agent_runtime.py::_serialize_job` can parse back into a
        # structured `{"code": "concurrency_cap", ...}` for `GET
        # /api/v1/jobs/{id}` — a clear signal instead of a raw traceback.
        # `retry_in_seconds=None` on this kind (see `register_all_kinds()`
        # below) means this finalizes straight to `'failed'`, no retry loop.
        raise RuntimeError(f"{CONCURRENCY_CAP_ERROR_PREFIX}{exc}") from exc
    except UserMessagePersistedButUndelivered as exc:
        if exc.reason == "concurrency_cap":
            raise RuntimeError(f"{CONCURRENCY_CAP_ERROR_PREFIX}{exc.__cause__}") from exc
        raise RuntimeError(UNDELIVERED_PROMPT_ERROR) from exc
    except MandateRefused as exc:
        from app.chat.agent_outcome import mandate_refused_error

        raise RuntimeError(mandate_refused_error(exc)) from exc
    except RunDispatchRefused as exc:
        raise RuntimeError(_dispatch_refused_error(exc)) from exc

    _flush_usage_accumulator()

    from app.chat import agent_outcome
    from app.chat.agent_usage import usage_for_session

    usage = usage_for_session(payload.get("agent_id"), run_result["chat_id"])
    response_format = payload.get("response_format")
    check = (
        agent_outcome.check_answer(run_result["answer"], response_format)
        if agent_outcome.needs_check(run_result, response_format)
        else None
    )
    status, result, error = agent_outcome.job_terms(agent_outcome.classify(run_result, usage, response_format, check))
    completion = run_result.get("completion")
    if status == "failed":
        raise agent_outcome.AgentRunFailed(str(error), answer=run_result.get("answer"), completion=completion)
    toolset = _toolset_for_run(payload, run_result["chat_id"])
    return agent_outcome.AgentRunResult({**(result or {}), **toolset}, completion=completion)


def _toolset_for_run(payload: dict, chat_id: str) -> dict:
    from app.chat.toolset_snapshot import snapshot_for_chat
    from src.agent_tool_preflight import failed_snapshot
    from src.repositories import agents_repo

    try:
        agent = (
            agents_repo().get_by_id(payload.get("agent_id"), include_managed=True) if payload.get("agent_id") else None
        )
        return snapshot_for_chat(chat_id, agent, payload.get("owner_user_id"), "api") or {}
    except Exception:
        logger.warning(
            "could not read the tool snapshot of the run of agent %s", payload.get("agent_id"), exc_info=True
        )
        return failed_snapshot("api")


def _flush_usage_accumulator() -> None:
    """Flush the broker's batched `llm_usage` ledger before summing usage
    (review carry-over, Task 9) — a just-finished turn's rows may still be
    sitting in the in-memory accumulator otherwise, undercounting the
    `usage` this handler returns. The sync path
    (`app/api/agent_runtime.py::usage_accumulator_flush`) already does this
    before its own `usage_for_session()` call; this worker path reads the
    exact same ledger and needs the identical flush — duplicated (not
    imported from that router module) because this module must stay
    independent of FastAPI routing (see `app/chat/agent_usage.py`'s module
    docstring for the same rationale, one level up the dependency chain).
    Deferred import + best-effort (never raises) for the same reasons as
    the router's copy."""
    try:
        from app.api.broker_agent_policy import usage_accumulator

        usage_accumulator.flush()
    except Exception:
        logger.exception("usage_accumulator.flush() failed — usage totals may undercount this response")


def _run_webhook_deliver(payload: dict) -> None:
    """V1b Task 6 — deliver one outbound webhook notification.

    ``payload`` is ``{"webhook_id": ..., "notification": {...}}``, built by
    ``app.chat.webhook_delivery.enqueue_job_event_webhooks``. Re-fetches the
    webhook row fresh (rather than trusting anything enqueue-time snapshot
    of it) so a webhook deleted or disabled between enqueue and this claim
    is a clean no-op instead of a wasted/misdirected send.

    Raises (so the worker's standard ``fail(..., retry_in_seconds=...)``
    path requeues it, bounded by the ``webhook-deliver`` kind's own retry
    config below) when ``app.chat.webhook_delivery.deliver`` returns
    ``False`` — the send itself already recorded the failure against the
    webhook row (consecutive-failure counter / auto-disable); this raise is
    purely what drives the JOB's own retry, a separate concern from the
    webhook's own failure bookkeeping.
    """
    webhook_id = payload.get("webhook_id")
    if not webhook_id:
        raise RuntimeError("webhook-deliver: payload missing webhook_id")

    from src.repositories import agent_webhooks_repo

    webhook = agent_webhooks_repo().get(webhook_id)
    if webhook is None or not webhook.get("active", True):
        logger.info("webhook-deliver: webhook %s no longer exists/active — skipping", webhook_id)
        return

    from app.chat.webhook_delivery import deliver

    notification = payload.get("notification") or {}
    if not deliver(webhook, notification):
        raise RuntimeError(f"webhook-deliver: POST to webhook {webhook_id} failed")


def _artifact_status_delivery_dropped(payload: dict) -> bool:
    from src.artifacts.lifecycle import STATUS_EVENTS, status_enabled

    kinds = set((payload.get("body") or {}).get("kinds") or [])
    if not payload.get("expiry") and not STATUS_EVENTS.intersection(kinds):
        return False
    return not status_enabled()


def _artifact_owner_deactivated(webhook: dict) -> bool:
    from src.artifacts.service import service as artifacts_service

    try:
        artifacts = artifacts_service()
        return artifacts.owner_deactivated(artifacts.repo.get(str(webhook.get("artifact_id") or "")))
    except Exception:
        logger.warning("artifact-webhook-deliver: owner lookup failed for webhook %s", webhook.get("id"), exc_info=True)
        return False


def _run_artifact_webhook_deliver(payload: dict) -> Deferred | None:
    """Artifacts wave 2 Task 5 — deliver one artifact change notification.

    Sibling of ``_run_webhook_deliver`` above, reusing the SAME hardened HTTP
    transport (``app.chat.webhook_delivery._post_to_pinned_ip`` via a small
    adapter — see below) rather than the ``agent_webhooks``-bound
    ``deliver()``: ``artifact_webhooks`` rows carry their own
    ``signing_key`` (see ``src/repositories/artifact_webhooks_pg.py``), and
    the row shape/repo factory differ from ``agent_webhooks`` entirely, so
    binding this kind to
    ``deliver()`` directly would mean threading an artifact-specific branch
    through an already agent-specific function.

    ``payload`` is ``{"webhook_id": ..., "body": {...}}``, built by
    ``src.artifacts.service.ArtifactsService.notify_changed``. Re-fetches
    the webhook row fresh — a row deleted or deactivated between enqueue and
    this claim is a clean no-op, exactly like ``webhook-deliver``.
    """
    if payload.get("watch_id"):
        from app.artifacts.watch_delivery import deliver_expiry

        deliver_expiry(payload)
        return
    webhook_id = payload.get("webhook_id")
    if not webhook_id:
        raise RuntimeError("artifact-webhook-deliver: payload missing webhook_id")

    from src.repositories import artifact_webhooks_repo

    repo = artifact_webhooks_repo()
    webhook = repo.get(webhook_id)
    if webhook is None or not webhook.get("active", True):
        logger.info("artifact-webhook-deliver: webhook %s no longer exists/active — skipping", webhook_id)
        return
    if _artifact_owner_deactivated(webhook):
        logger.info("artifact-webhook-deliver: webhook %s skipped, the artifact's owner is deactivated", webhook_id)
        return
    if "certification" in ((payload.get("body") or {}).get("kinds") or []):
        from app.worker.kinds_certified_query_notices import delivery_held

        if held := delivery_held():
            return held
    if _artifact_status_delivery_dropped(payload):
        logger.info("artifact-webhook-deliver %s: Draft/Final status is turned off — dropped", webhook_id)
        return None
    # An expiry reminder's delivery carries what it was queued for; if the
    # artifact's expiry settings changed since, it is dropped, never sent.
    expiry = payload.get("expiry")
    if expiry:
        from app.worker.kinds_artifact_expiry import expiry_webhook_is_stale

        if expiry_webhook_is_stale(expiry):
            logger.info(
                "artifact-webhook-deliver %s: expiry %s for artifact %s is stale — dropped",
                webhook_id,
                expiry.get("phase"),
                expiry.get("artifact_id"),
            )
            return

    engagement_body = None
    visit_id = payload.get("engagement_visit_id")
    if visit_id:
        from src.artifacts.engagement import delivery_body

        engagement_body = delivery_body(str(visit_id), str(payload.get("artifact_id")))
        if engagement_body is None:
            logger.info("artifact-webhook-deliver %s: engagement delivery cancelled", webhook_id)
            return

    from app.chat.webhook_delivery import _post_to_pinned_ip, validate_and_resolve, webhook_max_failures
    from src.artifacts import auth_header

    body = engagement_body or payload.get("body") or {}
    ok = False
    try:
        headers = auth_header.headers_for_send(auth_header.PURPOSE_WEBHOOK, webhook)
    except auth_header.AuthHeaderUnreadable:
        logger.warning("artifact-webhook-deliver %s: %s", webhook_id, auth_header.UNREADABLE_MESSAGE)
    else:
        try:
            pinned_ip = validate_and_resolve(webhook["url"])
        except ValueError:
            logger.warning("artifact-webhook-deliver %s: SSRF re-validation denied delivery at send time", webhook_id)
        else:
            try:
                ok = _post_to_pinned_ip(webhook["url"], webhook["signing_key"], pinned_ip, body, headers)
            except Exception as exc:
                if headers:
                    logger.warning(
                        "artifact-webhook-deliver %s: delivery request failed (%s)", webhook_id, type(exc).__name__
                    )
                else:
                    logger.warning("artifact-webhook-deliver %s: delivery request failed", webhook_id, exc_info=True)
                ok = False

    if ok:
        repo.record_success(webhook_id)
    else:
        failures = repo.record_failure(webhook_id)
        if failures >= webhook_max_failures():
            repo.disable(webhook_id)
            logger.warning(
                "artifact-webhook-deliver %s: disabled after %d consecutive delivery failures", webhook_id, failures
            )
        raise RuntimeError(f"artifact-webhook-deliver: POST to webhook {webhook_id} failed")


def _run_data_app_alert_deliver(payload: dict) -> None:
    from src.data_apps.alerts import run_deliver

    run_deliver(payload)


def _run_artifact_watch_deliver(payload: dict) -> None:
    """``artifact-watch-deliver`` — see ``app.artifacts.watch_delivery.deliver_digest``."""
    from app.artifacts.watch_delivery import deliver_digest

    deliver_digest(payload)


def _run_artifact_watch_relay(payload: dict) -> None:
    """``artifact-watch-relay`` — see ``app.artifacts.watch_delivery.relay_agent_result``."""
    from app.artifacts.watch_delivery import relay_agent_result

    relay_agent_result(payload)


def _run_artifacts_summarize(payload: dict) -> dict:
    """``artifacts-summarize`` — see ``src.artifacts.summaries.run_summarize_job``.
    Lazy import, same posture as ``_run_session_facets``."""
    from src.artifacts.summaries import run_summarize_job

    return run_summarize_job(payload)


def _run_artifacts_import(payload: dict) -> dict:
    from src.artifacts.transfer_import import run_import

    artifact_id = payload.get("artifact_id")
    if not isinstance(artifact_id, str) or not artifact_id:
        raise RuntimeError("artifacts-import: payload needs an artifact_id")
    result = run_import(artifact_id)
    if result.get("status") == "busy":
        from datetime import UTC, datetime, timedelta

        from app.worker.registry import Deferred
        from src.artifacts.transfer_import import BUSY_RETRY_SECONDS

        return Deferred(run_after=datetime.now(UTC) + timedelta(seconds=BUSY_RETRY_SECONDS))  # type: ignore[return-value]
    return result


def _run_artifacts_import_finalize(payload: dict) -> dict:
    from src.artifacts.transfer_import import run_finalize

    artifact_id = payload.get("artifact_id")
    if not isinstance(artifact_id, str) or not artifact_id:
        raise RuntimeError("artifacts-import-finalize: payload needs an artifact_id")
    return run_finalize(artifact_id)


def _run_knowledge_repository_capture(payload: dict) -> dict:
    from src.knowledge_repository.capture import run

    return run(payload)


def _run_knowledge_repository_index(payload: dict) -> dict:
    from src.knowledge_repository.indexer import run

    return run(payload)


def _run_knowledge_repository_relabel_sweep(payload: dict) -> dict:
    from src.knowledge_repository.indexer import run_relabel_sweep

    return run_relabel_sweep(payload)


def _run_knowledge_repository_share_writeback(payload: dict) -> dict:
    from datetime import UTC, datetime

    from app.worker.registry import Deferred
    from src.knowledge_repository.owner_shares import WRITE_BACK_RETRY, run_write_back

    result = run_write_back(payload)
    if result.get("retry"):
        return Deferred(run_after=datetime.now(UTC) + WRITE_BACK_RETRY)  # type: ignore[return-value]
    return result


def _run_artifacts_index(payload: dict) -> dict:
    """``artifacts-index`` — see ``src.artifacts.links.run_index_job``."""
    from src.artifacts.links import run_index_job

    return run_index_job(payload)


def _run_artifact_follow_backfill(payload: dict) -> dict:
    from src.artifacts.follows import run_backfill_job

    return run_backfill_job(payload)


def _run_personal_agent_provision(payload: dict) -> dict:
    from src.personal_agent.provisioning import run_provision_job

    return run_provision_job(payload)


def _run_personal_agent_wake(payload: dict, claim: ClaimContext) -> dict:
    from src.personal_agent.wake import run_wake

    return run_wake(payload, claim)


def _run_personal_agent_sweep(payload: dict) -> dict:
    from src.personal_agent.batches import run_sweep_job

    return run_sweep_job(payload)


def _run_agent_notify_sweep(payload: dict) -> dict:
    from app.chat.agent_notify import run_sweep_job

    return run_sweep_job(payload)


def _run_workflow_run(payload: dict, claim: ClaimContext) -> dict:
    from app.observability.metrics import record_workflow_tick
    from src.workflows.actions import install_action_executors
    from src.workflows.agent_steps import install_agent_executor
    from src.workflows.engine.jobs import run_workflow_job
    from src.workflows.human_tasks import install_human_executor

    install_action_executors()
    install_agent_executor()
    install_human_executor()
    started = time.monotonic()
    try:
        result = run_workflow_job(payload, claim)
    except Exception:
        record_workflow_tick("error", time.monotonic() - started)
        raise
    record_workflow_tick(_workflow_tick_result(result), time.monotonic() - started)
    return result


def _workflow_tick_result(result: Any) -> str:
    if not isinstance(result, dict):
        return "waiting"
    return "abandoned" if result.get("abandoned") else "done"


def _run_workflow_sweep(payload: dict) -> dict:
    from app.observability.metrics import record_workflow_sweep
    from src.workflows.engine.jobs import run_sweep_job

    started = time.monotonic()
    try:
        return run_sweep_job(payload)
    finally:
        record_workflow_sweep(time.monotonic() - started)


def _run_workflow_event_deliveries(payload: dict) -> dict:
    from app.worker.kinds_workflow_event_deliveries import run_workflow_event_deliveries

    return run_workflow_event_deliveries(payload)


def _run_workflow_watch(payload: dict) -> dict:
    from src.workflows.watcher import run_watch_job

    return run_watch_job(payload)


def _run_agent_task_sweep(payload: dict) -> dict:
    from src.agent_tasks.commands import run_sweep_job

    return run_sweep_job(payload)


def _run_personal_agent_digest(payload: dict, claim: ClaimContext) -> dict:
    from src.personal_agent.digest import run_digest_job

    return run_digest_job(payload, claim)


def _run_personal_agent_deliver(payload: dict) -> dict:
    from src.personal_agent.delivery import run_deliver_job

    return run_deliver_job(payload)


def _run_artifact_follow_maintenance(payload: dict) -> dict:
    from src.artifacts.follows import run_maintenance_job

    return run_maintenance_job(payload)


def _run_artifact_thumbs_fill(payload: dict) -> dict:
    from src.artifacts.thumbs import run_fill_job

    return run_fill_job(payload)


def _run_artifact_visits_close(payload: dict) -> dict:
    """``artifact-visits-close`` — see ``src.artifacts.engagement.run_close_tick``."""
    from app.artifacts.access import artifacts_enabled

    if not artifacts_enabled():
        return {"closed": 0, "dispatched": 0}
    from src.artifacts.engagement import run_close_tick
    from src.artifacts.service import service

    return run_close_tick(service())


def _run_knowledge_import_sweep(payload: dict) -> dict:
    from src.knowledge_import.service import run_sweep

    return run_sweep()


def _run_knowledge_import_inventory(payload: dict, claim: ClaimContext) -> Any:
    from src.knowledge_import.inventory import run_inventory

    return run_inventory(payload, claim)


def _run_knowledge_import_run(payload: dict, claim: ClaimContext) -> Any:
    from src.knowledge_import.run import run_import

    return run_import(payload, claim)


def _run_issue_connector_maintenance(payload: dict) -> dict:
    from src.issue_connector_feed import run_maintenance_job

    return run_maintenance_job(payload)


def _run_artifact_event_sequence(payload: dict) -> dict:
    from src.artifacts.events import run_sequence_job

    return run_sequence_job(payload)


def _run_artifacts_code_review(payload: dict) -> dict:
    """``artifacts-code-review`` — see ``src.artifacts.code_review.run_code_review_job``."""
    from src.artifacts.code_review import run_code_review_job

    return run_code_review_job(payload)


def _artifacts_grace_seconds(payload: dict) -> int:
    """Resolve the reserved-version/reconcile grace window (Task 8, spec
    §6): an explicit ``payload["grace_seconds"]`` override first (used by
    tests and any future manual re-run with a different window), else
    ``artifacts.upload_grace_seconds`` (default 900 —
    ``app.instance_config.artifacts_config``)."""
    override = payload.get("grace_seconds")
    if isinstance(override, (int, float)) and not isinstance(override, bool) and override >= 0:
        return int(override)
    from app.instance_config import artifacts_config

    return int(artifacts_config()["upload_grace_seconds"])


def _run_artifacts_blob_delete(payload: dict) -> dict:
    """``artifacts-blob-delete`` — drain the two-phase-delete outbox
    (Task 8, spec §6). See ``src.artifacts.gc.drain_blob_deletions``."""
    from src.artifacts.gc import drain_blob_deletions
    from src.artifacts.store import artifacts_object_store
    from src.repositories import artifacts_repo

    limit = payload.get("limit")
    kwargs = {"limit": int(limit)} if isinstance(limit, (int, float)) and not isinstance(limit, bool) else {}
    result = drain_blob_deletions(repo=artifacts_repo(), store=artifacts_object_store(), **kwargs)
    log_safe(
        user_id=None,
        action="artifact.gc",
        resource="job:artifacts-blob-delete",
        params=result,
        result="success",
        client_kind="scheduler",
    )
    return result


def _run_artifacts_reserved_expire(payload: dict) -> dict:
    """``artifacts-reserved-expire`` — drop ``'reserved'`` versions whose
    upload never landed (Task 8, spec §6), then delete quota-counter rows
    whose bucket closed long ago. The two database-only sweeps of the daily
    artifacts GC. See ``src.artifacts.gc.expire_reserved`` and
    ``.prune_counters``."""
    from src.artifacts.gc import expire_reserved, prune_counters
    from src.artifacts.store import artifacts_object_store
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    result = expire_reserved(
        repo=repo,
        store=artifacts_object_store(),
        grace_seconds=_artifacts_grace_seconds(payload),
    )
    try:
        result.update(prune_counters(repo=repo))
    except Exception:
        logger.warning("artifacts-reserved-expire: counter prune failed; retrying on the next run", exc_info=True)
        result["counters_error"] = True
    try:
        from app.instance_config import artifacts_limits
        from src.artifacts.gc import gc_assets
        from src.repositories import artifact_assets_repo

        result.update(
            gc_assets(
                assets=artifact_assets_repo(),
                store=artifacts_object_store(),
                grace_days=int(artifacts_limits()["asset_delete_grace_days"]),
            )
        )
    except Exception:
        logger.warning("artifacts-reserved-expire: asset cleanup failed; retrying on the next run", exc_info=True)
        result["assets_error"] = True
    try:
        from src.artifacts.reader_drafts import prune as prune_reader_drafts
        from src.repositories import use_pg

        if use_pg():
            result.update(prune_reader_drafts())
    except Exception:
        logger.warning(
            "artifacts-reserved-expire: kept form answer cleanup failed; retrying on the next run", exc_info=True
        )
        result["reader_drafts_error"] = True
    try:
        from src.artifacts.response_receipts import prune as prune_response_receipts
        from src.repositories import use_pg

        if use_pg():
            result.update(prune_response_receipts())
    except Exception:
        logger.warning(
            "artifacts-reserved-expire: form answer receipt cleanup failed; retrying on the next run", exc_info=True
        )
        result["response_receipts_error"] = True
    try:
        from src.artifacts.gc import remove_read_aloud_files

        result.update(remove_read_aloud_files())
    except Exception:
        logger.warning(
            "artifacts-reserved-expire: read aloud file cleanup failed; retrying on the next run", exc_info=True
        )
        result["read_aloud_error"] = True
    try:
        from src.artifacts.service import service
        from src.artifacts.transfer_import import sweep_imports

        result.update(sweep_imports(service()))
    except Exception:
        logger.warning("artifacts-reserved-expire: import recovery failed; retrying on the next run", exc_info=True)
        result["imports_error"] = True
    log_safe(
        user_id=None,
        action="artifact.gc",
        resource="job:artifacts-reserved-expire",
        params=result,
        result="success",
        client_kind="scheduler",
    )
    return result


def _run_artifacts_reconcile(payload: dict) -> dict:
    """``artifacts-reconcile`` — diff the bucket against the metadata
    database (Task 8, spec §6, §18). See ``src.artifacts.gc.reconcile``,
    including the ``artifacts-reconcile`` coordination lease it takes
    internally (a concurrent call is a clean skip, not a race)."""
    from app.instance_config import artifacts_limits
    from src.artifacts.gc import reconcile
    from src.artifacts.queries import MAX_QUERIES
    from src.artifacts.store import artifacts_object_store
    from src.repositories import artifacts_repo, design_systems_repo

    grace = _artifacts_grace_seconds(payload)
    result = reconcile(
        repo=artifacts_repo(),
        store=artifacts_object_store(),
        grace_seconds=grace,
        design_systems_repo=design_systems_repo(),
        # A live-data refresh uploads its objects before it commits and can
        # legally run every query of a full manifest to its timeout, so its
        # not-yet-committed objects are protected for that long plus the
        # upload grace, then swept as abandoned.
        data_grace_seconds=grace + MAX_QUERIES * int(artifacts_limits()["query_timeout_s"]),
    )
    log_safe(
        user_id=None,
        action="artifact.gc",
        resource="job:artifacts-reconcile",
        params=result,
        result="success",
        client_kind="scheduler",
    )
    return result


#: Headroom on top of the query budget for the uploads and the fenced commit.
_ARTIFACTS_REFRESH_LEASE_MARGIN_S = 300


def _artifacts_refresh_lease_ttl_s() -> int:
    """Coordination lease TTL for one ``artifacts-refresh`` run.

    Covers the worst case a run may legally take: every query of a full
    manifest (``MAX_QUERIES``) running sequentially to the configured
    ``query_timeout_s``, plus a margin — so the lease does not lapse mid-run
    and let a second run start alongside.

    Correctness does NOT depend on this: the commit in ``refresh_shared``
    runs under an advisory lock and a generation check, so an overlapping
    run that finishes second writes nothing. The lease only keeps overlap
    rare (no wasted warehouse spend); the same budget is what the reconcile
    pass grants an uncommitted run's objects (``data_grace_seconds``).
    """
    from app.instance_config import artifacts_limits
    from src.artifacts.queries import MAX_QUERIES

    return MAX_QUERIES * int(artifacts_limits()["query_timeout_s"]) + _ARTIFACTS_REFRESH_LEASE_MARGIN_S


def _run_artifacts_refresh(payload: dict) -> dict:
    """``artifacts-refresh`` (Task 4, spec §2.1/§2.3) — run a ``shared``
    artifact's queries under its data identity and store the results.

    Payload: ``{"artifact_id", "requested_by", "generation"}`` —
    ``generation`` is the target generation :meth:`src.artifacts.live_data.
    LiveDataService.enqueue_refresh` computed at enqueue time; it names WHAT
    this job was queued for but is not itself passed into
    ``refresh_shared``, which recomputes and fences its own generation at
    commit time (see that method's docstring). That fencing — write nothing
    when a newer run already landed — is what makes running this handler
    twice for the same artifact safe, so a coordination lease here is a
    cheap early-exit for the common case, not the correctness mechanism.

    A lease held by another run (or the artifact having vanished/been
    trashed) is a clean skip, never a retry-worthy failure — the dedup this
    job exists to provide already collapsed concurrent requests onto one
    queued row; a second one finding the lease held has nothing left to do.
    """
    artifact_id = payload.get("artifact_id")
    if not artifact_id:
        raise RuntimeError("artifacts-refresh: payload missing artifact_id")

    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from app.coordination.leases import default_holder_id
    from src.artifacts.live_data import _emit_refresh, live_data_service
    from src.repositories import artifacts_repo

    lease_name = f"artifacts-refresh:{artifact_id}"
    this_holder = default_holder_id()
    held_by_us: str | None = None
    try:
        if coordination().lease_acquire(lease_name, this_holder, ttl_s=_artifacts_refresh_lease_ttl_s()):
            held_by_us = this_holder
        else:
            logger.info("artifacts-refresh: lease for %s already held — skipping", artifact_id)
            return {"skipped": "lock_held"}
    except CoordinationUnavailable:
        logger.warning("artifacts-refresh: coordination backend unavailable; proceeding unserialized")

    try:
        artifact = artifacts_repo().get(artifact_id)
        if artifact is None or artifact.get("status") == "trashed":
            logger.info("artifacts-refresh: %s no longer exists/is trashed — skipping", artifact_id)
            return {"skipped": "not_found"}
        refresh_started = time.perf_counter()
        try:
            result = live_data_service().refresh_shared(
                artifact,
                actor_user_id=payload.get("requested_by"),
                by_principal=bool(payload.get("requested_by_principal")),
                only=payload.get("only"),
                auto=bool(payload.get("auto")),
            )
        except Exception as exc:
            _emit_refresh(
                artifact,
                "shared",
                {},
                actor=None,
                duration_ms=int((time.perf_counter() - refresh_started) * 1000),
                error_type=type(exc).__name__,
                auto=bool(payload.get("auto")),
            )
            raise
        log_safe(
            user_id=payload.get("requested_by"),
            action="artifact.data.refresh",
            resource=f"artifact:{artifact_id}",
            params={"generation": result.get("generation"), "refreshed": result.get("refreshed")},
            result="success",
            client_kind="scheduler",
        )
    finally:
        if held_by_us is not None:
            try:
                coordination().lease_release(lease_name, held_by_us)
            except CoordinationUnavailable:
                pass
    moved_to = result.get("head_moved_to") if isinstance(result, dict) else None
    if moved_to is not None:
        current = artifacts_repo().get(artifact_id)
        if current is not None and current.get("status") != "trashed":
            live_data_service().enqueue_initial_run(
                current,
                payload.get("requested_by"),
                by_principal=bool(payload.get("requested_by_principal")),
                for_head=int(moved_to),
            )
    return result


def _run_artifacts_filtered_run(payload: dict) -> dict:
    from src.artifacts.filtered_runs import filtered_runs

    return filtered_runs("reader_snapshot").run_job(payload)


#: Wall-clock budget for one ``knowledge-packaging`` run (TCRD-296 synthesis
#: C.15). A plain constant, not an env knob — the live incident this fixes
#: was an UNBOUNDED in-request run (the scheduler's 600s CLIENT timeout was
#: the only limit, and it didn't stop the server-side work), not a value
#: that needed tuning; ``run_packaging_pass``'s checkpoint-per-collection
#: means a run that hits this budget resumes cleanly next tick rather than
#: needing a bigger number. 20 minutes comfortably covers a full sweep of a
#: real instance's Collections while still leaving the LIGHT lane's other
#: kinds (``webhook-deliver``, ``agent_response``) a bounded wait behind it.
_DEFAULT_KNOWLEDGE_PACKAGING_TIMEOUT_S = 20 * 60


def _run_knowledge_packaging(payload: dict) -> dict:
    """``knowledge-packaging`` — rebuild per-collection ``knowledge.duckdb``
    artifacts whose chunk content changed (K3, #798; TCRD-296 synthesis
    C.15).

    Used to run INLINE inside ``POST /api/admin/run-knowledge-packaging``,
    HTTP-called by the scheduler on a 600s client timeout shorter than a
    real pass could take — a slow pass outlived that timeout, the next
    scheduler tick fired a SECOND overlapping call before the first
    finished, and the two collided (a shared per-corpus tmp DuckDB path —
    see ``src.knowledge_packaging``'s module docstring) hard enough to OOM
    the app process. This handler is now the only thing that runs the
    pass; the endpoint (``app/api/admin.py::run_knowledge_packaging``) is a
    thin enqueue.

    Single-run is enforced two ways: the idempotency-keyed enqueue (the
    endpoint's job) means a second scheduler tick while one run is still
    ``'queued'``/``'running'`` is a no-op, and — belt-and-braces, for a path
    that bypasses that dedupe (a manual ``POST /api/jobs``, or two workers
    racing to claim two different rows) — a non-blocking Postgres advisory
    lock (:func:`src.db_pg.knowledge_packaging_lease`). Skipping (not
    failing) when the lock is already held is the correct outcome: the
    other run is doing the exact same work.

    ``run_packaging_pass``'s own ``deadline`` argument bounds this run's
    wall-clock cost at :data:`_DEFAULT_KNOWLEDGE_PACKAGING_TIMEOUT_S` —
    see that function's docstring for the checkpoint-per-collection
    contract that makes a mid-sweep interruption resumable rather than a
    lost pass. Returns the pass's summary dict (built/skipped/pruned/
    errors/interrupted_reason/duration_s/collections_total/
    collections_processed) as the job's result
    (``GET /api/jobs/{id}``'s ``payload_json["result"]``) — this is what
    makes ``GET /api/admin/knowledge-packaging/status`` a measurement of
    the last real run rather than a guess.
    """
    from src.db_pg import knowledge_packaging_lease
    from src.knowledge_packaging import run_packaging_pass

    with knowledge_packaging_lease() as acquired:
        if not acquired:
            logger.info(
                "knowledge-packaging: advisory lock already held by another run — skipping "
                "(belt-and-braces on top of the idempotency-key dedupe; the other run covers this work)"
            )
            return {"skipped": "lock_held"}
        deadline = time.monotonic() + _DEFAULT_KNOWLEDGE_PACKAGING_TIMEOUT_S
        return run_packaging_pass(deadline=deadline)


def _extraction_timeout_seconds() -> int:
    from app.instance_config import get_value

    raw = get_value("extraction", "timeout_s", default=_DEFAULT_EXTRACTION_TIMEOUT_S)
    try:
        return max(int(raw), 1)
    except (TypeError, ValueError):
        return _DEFAULT_EXTRACTION_TIMEOUT_S


# The per-instance anonymization HMAC key (spec §9.2) is resolved — and, as
# of owner decision 2026-09-01, PROVISIONED — by ``src/anonymization_key.py``.
# The error type and the default env NAME are re-exported here because this
# module is where both have always been imported from
# (``connectors/sharepoint/crawler.py``, the worker tests); moving the
# implementation must not move the import path out from under those callers.
AnonymizationKeyError = _AnonymizationKeyError
_ANONYMIZATION_HMAC_KEY_ENV_DEFAULT = ANONYMIZATION_HMAC_KEY_ENV_DEFAULT


def _resolve_anonymization_key() -> str:
    """Resolve this instance's per-instance anonymization HMAC key (spec §9.2).

    A thin delegate to :func:`src.anonymization_key.resolve_or_provision_key`
    — the single owner of that resolution, including the allowlist gate on
    the admin-writable env var NAME (a security control that must have
    exactly one implementation) and, when no operator key is configured, the
    write-once generate-and-store path that makes the key zero-ops.

    Precedence, unchanged at the top and extended below it: an
    operator-minted env key (``extraction.anonymization.hmac_key_env``,
    allowlist-checked) always wins; otherwise the vault-stored instance key;
    otherwise one is generated and stored; otherwise
    :class:`AnonymizationKeyError`, never a fallback or empty key.

    Kept as a module-level function with this exact name/signature because
    ``connectors/sharepoint/crawler.py`` imports it by name.
    """
    from src.anonymization_key import resolve_or_provision_key

    return resolve_or_provision_key().decode("utf-8")


def _run_corpus_extraction(payload: dict) -> dict:
    """``corpus-extraction`` — run the built-in document pipeline for one
    SharePoint connection (spec §7.5 / §16 step 7).

    A thin delegate, exactly like ``_run_sharepoint_acl_sync`` /
    ``_run_sharepoint_subtree_sweep`` below: the crawl -> convert ->
    (anonymize) -> ingest body, its Graph transport hardening, its resumable
    crawl state, its per-scope -> per-collection routing, its fail-closed
    anonymization and its oversize/permission/convert-failure accounting all
    live in ``connectors.sharepoint.crawler``. This handler owns exactly one
    thing the crawler does not: the ``sharepoint.enabled`` gate.

    Owner decision 2026-08-31: the built-in pipeline is the ONLY pipeline.
    The external-producer subprocess this handler used to shell out to — and
    with it ``extraction.producer.*``, the curated child-env allowlist, the
    ``AGNES_EXTRACTION_*``/``AGNES_SP_EXCLUDED_SUBTREE_IDS`` handoff vars and
    the Admin-grade ``AGNES_API_TOKEN`` callback over-grant — is gone. There
    is no argv, so no secret can reach one; credentials are resolved inside
    the crawler through ``connectors.sharepoint.settings
    .resolve_sharepoint_settings``, the SAME path the SharePoint admin UI
    uses (security playbook F7).

    ``payload``:
      - ``connection_id`` (required) — a ``source_connections`` row,
        ``source_type='sharepoint'``. Validated by the crawler, which raises
        a named ``CrawlError`` rather than a bare traceback.
      - ``scopes`` (optional) — ``source_scope_id``s to narrow the run to;
        every confirmed scope otherwise.
      - ``timeout_s`` (optional) — overrides ``extraction.timeout_s`` for
        this one run (0 = unbounded). The crawl enforces it itself, between
        files and between delta pages; this handler's own lease is a fixed,
        heartbeat-protected constant (``_DEFAULT_EXTRACTION_LEASE_S`` — see
        the module docstring's lease/retry tuning note) that does not track
        ``extraction.timeout_s`` at all, so a payload override — in either
        direction — has no bearing on how quickly a crashed run's job is
        reclaimed.
      - ``concurrency`` (optional) — overrides
        ``extraction.crawler.concurrency`` for this one run, clamped to
        ``[1, 16]``: how many files of ONE delta page the crawl pipelines at
        a time (``1`` = the sequential pre-parallel behaviour). NOT the same
        knob as ``extraction.concurrency``, which sizes how many extraction
        JOBS this worker runs at once — the two multiply against one tenant.
      - ``resync`` (optional, truthy) — drops this connection's persisted
        deltaLinks and item-failure queue before crawling, so every drive
        re-enumerates from scratch (cTags are kept, so unchanged files are
        not re-downloaded). The supported recovery path for a connection
        whose delta cursor ran past documents it never actually ingested —
        see ``connectors.sharepoint.crawler._apply_resync``.
      - ``force_reprocess`` (optional, truthy) — ignores BOTH the persisted
        deltaLinks and cTags for this one run, so every item is
        re-downloaded, re-converted and re-ingested even when it looks
        unchanged. The operator control for "re-process everything" — e.g.
        a converter or anonymizer setting changed and the content on disk
        did not. Unlike ``resync``, never written to the state file up
        front: a run interrupted mid-way leaves the connection exactly as
        resumable as it was before — see
        ``connectors.sharepoint.crawler._crawl_drive``.

    Returns the crawl report (the same dict persisted as ``last_run`` in the
    connection's crawl state, so the job result and the state file can never
    disagree about what a run did).

    No-op guard: raises (so the job fails cleanly) when ``sharepoint.enabled``
    is false — the same "off unless explicitly turned on" posture as
    ``ducklake-maintenance``'s backend check, just failing instead of
    silently returning, since a ``corpus-extraction`` job only ever exists
    because something explicitly enqueued it.
    """
    from app.instance_config import feature_enabled

    if not feature_enabled("sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False):
        raise RuntimeError("corpus-extraction: sharepoint.enabled is false — refusing to run")

    from connectors.sharepoint.crawler import run_builtin_crawl

    return run_builtin_crawl(payload)


def _run_corpus_extraction_shard(payload: dict) -> dict:
    """``corpus-extraction-shard`` (2026-09-03 auto-parallel-crawl design
    §4.3) — one shard child's own crawl, enqueued by a ``corpus-extraction``
    run that decided to plan rather than crawl inline
    (``connectors.sharepoint.crawler._plan_or_run_inline``).

    A thin delegate, exactly like ``_run_corpus_extraction`` above: the
    shard's own targets, its per-delta-unit state rows, its own
    ``extraction_runs`` row, and the finalize-on-last-child coordination all
    live in ``connectors.sharepoint.crawler.run_shard_crawl``. This handler
    owns exactly the same one thing ``_run_corpus_extraction`` does: the
    ``sharepoint.enabled`` gate.

    ``payload``: ``connection_id``, ``parent_run_id``, ``shard_index``,
    ``shard`` — see ``run_shard_crawl``'s own docstring for the full shape.
    """
    from app.instance_config import feature_enabled

    if not feature_enabled("sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False):
        raise RuntimeError("corpus-extraction-shard: sharepoint.enabled is false — refusing to run")

    from connectors.sharepoint.crawler import run_shard_crawl

    return run_shard_crawl(payload)


def _run_sharepoint_folder_reindex(payload: dict) -> dict:
    from app.instance_config import feature_enabled

    if not feature_enabled("sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False):
        raise RuntimeError("sharepoint-folder-reindex: sharepoint.enabled is false — refusing to run")

    from app.auth.access import can_user_access_collection
    from connectors.sharepoint.folder_reindex import (
        FolderReindexFailed,
        ReindexFailure,
        read_scope_for_job,
        run_folder_reindex,
    )
    from src.agent_scope_intersection import resolve_caller_authority

    scope = read_scope_for_job(payload)
    if scope is None:
        raise FolderReindexFailed(ReindexFailure.ACCESS_REVOKED)
    agent_id = payload.get("requested_by_agent")
    if agent_id:
        authority = dict(resolve_caller_authority(str(agent_id), payload.get("requested_by_caller")))
        if payload.get("requested_in_channel"):
            from src.source_access.channel_reach import narrow_to_channel

            authority = narrow_to_channel(authority)
        allowed = authority.get("collection", frozenset())
        return run_folder_reindex(payload, can_access=lambda collection_id: collection_id in allowed, read_scope=scope)
    requester = {"id": str(payload["requested_by"]), "credential_surface": payload.get("credential_surface") or "all"}
    return run_folder_reindex(
        payload, can_access=lambda collection_id: can_user_access_collection(requester, collection_id), read_scope=scope
    )


def _run_sharepoint_acl_sync(payload: dict) -> dict:
    """Thin delegate to ``connectors.sharepoint.acl_sync.run_acl_sync`` — the
    sync body (read → classify → resolve → diff → write, per-connection
    failure isolation, the must_not/should_not staleness fork) lives entirely
    in that module (2026-08-30 plan, Task 4); this handler imports and calls
    it and does not reimplement any of its logic, same as every other kind
    in this file."""
    from connectors.sharepoint.acl_sync import run_acl_sync

    return run_acl_sync(payload)


def _run_sharepoint_subtree_sweep(payload: dict) -> dict:
    logger.info("sharepoint-subtree-sweep job skipped: the subtree sweep is retired")
    return {"skipped": "subtree_sweep_retired"}


def _run_artifact_read_aloud_render(payload: dict) -> dict:
    logger.info("artifact-read-aloud-render job skipped: read aloud is removed")
    return {"skipped": "read_aloud_removed"}


def _run_chat_upload_pdf_convert(payload: dict) -> dict:
    logger.info("chat-upload-pdf-convert job skipped: chat upload PDF conversion is removed")
    return {"skipped": "pdf_conversion_removed"}


def _run_sharepoint_facts_extraction(payload: dict) -> dict:
    """``sharepoint-facts-extraction`` — run ONE fact-extraction pass over a
    SharePoint connection's ALREADY-INDEXED corpus, without running a crawl
    first. The operator's own trigger — "how do we get the fact graph
    populated with what we already have?" required re-running an entire
    crawl before this kind existed, which is absurd for a corpus already
    sitting in ``corpus_files``.

    A thin delegate, exactly like ``_run_corpus_extraction`` above: the
    walk, the model calls, the verbatim gate, the ingest batching and the
    per-document state all live in
    ``connectors.sharepoint.facts_extraction.run_standalone_facts_extraction``
    — which ALSO enforces the stage's own two cost/surface gates
    (``extraction.facts.enabled`` / ``graph.enabled``), loudly, via
    ``FactsExtractionDisabled``, rather than this handler duplicating that
    check. This handler owns exactly one thing that function does not: the
    ``sharepoint.enabled`` gate, same posture as ``corpus-extraction``.

    ``payload``:
      - ``connection_id`` (required)
      - ``doc_ids`` (optional list[str]) — narrow the pass to specific
        documents (``corpus_file_sources.source_doc_id``) — the "test one
        document" path already supported by ``run_facts_extraction`` and
        threaded straight through here.
      - ``timeout_s`` (optional) — overrides ``extraction.facts.run_timeout_s``
        for this one run (0 = unbounded). Its OWN budget, never the crawl's
        ``extraction.timeout_s`` — see
        ``run_standalone_facts_extraction``'s docstring for why a
        crawl-chained pass sharing the crawl's own deadline is exactly the
        problem a standalone trigger with its own budget avoids (observed
        live: a 900s crawl left the chained pass an already-expired
        deadline, stopping it after 3 documents).
      - ``partition`` (optional ``{"index": int, "count": int}``, TCRD-296
        gap #67) — this job is one PARTITION of a fanned-out pass
        (``connectors.sharepoint.facts_extraction
        .enqueue_facts_extraction_passes``); absent (every job enqueued
        before this feature existed, or a fan-out that resolved to a
        single partition) runs exactly today's whole-connection pass.
      - ``reread`` (optional bool) — an admin-started re-read of documents
        extracted under an older model or prompt.
      - ``max_documents`` (optional int) — this pass's document limit, in
        place of ``extraction.facts.max_documents_per_pass``.

    Returns the pass report (see
    ``connectors.sharepoint.facts_extraction._Report.render``). When this
    report says ``interrupted: timeout`` and the connection's ledger still
    has documents pending, the worker automatically chains the next pass
    onto this one (TCRD-296 gap #61) — that decision runs from ``app/
    worker/runtime.py``'s post-``complete()`` hook
    (``_maybe_continue_facts_extraction`` ->
    ``connectors.sharepoint.facts_extraction.maybe_continue_pass``), NEVER
    from inside this handler: the continuation reuses this job's own
    idempotency key, and enqueuing it before THIS job leaves ``'running'``
    would self-collide against its own still-live row.

    No-op guard: raises (so the job fails cleanly) when ``sharepoint.enabled``
    is false — same "this job only ever exists because something explicitly
    enqueued it" rationale as ``corpus-extraction`` above.
    """
    from app.instance_config import feature_enabled
    from src.facts.collection_scope import collection_id_of

    connection_id = str(payload["connection_id"])
    if collection_id_of(connection_id) is None and not feature_enabled(
        "sharepoint", "enabled", env_var="AGNES_SHAREPOINT_ENABLED", default=False
    ):
        raise RuntimeError("sharepoint-facts-extraction: sharepoint.enabled is false — refusing to run")

    from connectors.sharepoint.facts_extraction import run_standalone_facts_extraction
    from src.graph_extraction_sweep import may_run

    if payload.get("sweep") and not may_run(connection_id):
        return {"skipped": "collection_not_eligible"}

    doc_ids = payload.get("doc_ids")
    timeout_s = payload.get("timeout_s")
    partition_field = payload.get("partition") or {}
    partition = (
        (int(partition_field.get("index") or 0), int(partition_field["count"]))
        if partition_field.get("count")
        else None
    )
    return run_standalone_facts_extraction(
        connection_id,
        doc_ids=doc_ids,
        timeout_s=timeout_s,
        partition=partition,
        reread=bool(payload.get("reread")),
        max_documents=payload.get("max_documents"),
    )


def _run_conversation_export(payload: dict) -> dict:
    """``conversation-export`` — push the conversation-corpus export to
    ``observability.conversation_export.endpoint`` (design 2026-09-08
    §3.12, Task 11).

    A thin delegate, exactly like every other kind here: the config/policy
    checks, the watermark read/advance, the batching, retry and delivery
    all live in ``app.worker.kinds_conversation_export
    .run_conversation_export`` — which ALSO wraps the actual work in the
    module's own advisory-lease belt-and-braces
    (``src.db_pg.conversation_export_lease``), same two-layer shape as
    ``_run_knowledge_packaging`` above. No payload fields are consumed —
    the scheduler enqueues an empty payload, mirroring
    ``_run_marketplaces_sync``/``_run_session_collector`` above.
    """
    from app.worker.kinds_conversation_export import run_conversation_export

    return run_conversation_export(payload)


def _run_client_session_projection(payload: dict) -> dict:
    from app.worker.kinds_client_session_projection import run_client_session_projection

    return run_client_session_projection(payload)


def _run_client_session_reprojection(payload: dict) -> dict | Deferred:
    from app.worker.kinds_client_session_projection import run_client_session_reprojection

    return run_client_session_reprojection(payload)


def _run_private_batch_purge(payload: dict) -> dict:
    from app.worker.kinds_private_batch_purge import run_private_batch_purge

    return run_private_batch_purge(payload)


def _run_session_facets(payload: dict) -> dict:
    """``session-facets`` — extract conversation facets for the chat corpus
    (design 2026-09-14). All logic lives in
    ``app.worker.kinds_session_facets.run_session_facets``; this shim keeps
    the import lazy so a worker on an instance without the feature never
    pays for it."""
    from app.worker.kinds_session_facets import run_session_facets

    return run_session_facets(payload)


def _run_brain_fast_path(payload: dict) -> dict | Deferred:
    from app.worker.kinds_brain_fast_path import run_brain_fast_path

    return run_brain_fast_path(payload)


def _run_corporate_memory_improve(payload: dict) -> dict | Deferred:
    from app.worker.kinds_corporate_memory import run_corporate_memory_improve

    return run_corporate_memory_improve(payload)


def _run_brain_pages_sync(payload: dict) -> dict:
    from src.brain_pages.sync import run_sync_job

    return run_sync_job(payload)


def _run_brain_pages_settle(payload: dict) -> dict:
    from src.brain_pages.settle import run_settle_job

    return run_settle_job(payload)


def _run_brain_pages_audit(payload: dict) -> dict:
    from src.brain_pages.audit import run_audit_job

    return run_audit_job(payload)


def _run_corporate_memory_checks(payload: dict) -> dict | Deferred:
    from app.worker.kinds_memory_checks import run_corporate_memory_checks

    return run_corporate_memory_checks(payload)


def _run_brain_score(payload: dict, claim: ClaimContext) -> dict:
    from app.worker.kinds_brain_score import run_brain_score_job

    return run_brain_score_job(payload, claim)


def _run_corporate_memory_rechecks(payload: dict) -> dict:
    from app.worker.kinds_memory_rechecks import run_corporate_memory_rechecks

    return run_corporate_memory_rechecks(payload)


def _run_session_topics_assign(payload: dict) -> dict:
    """``session-topics-assign`` — embed pending facet text, assign it to the
    nearest centroid of the active clustering run, and decide whether a
    refit is due (design 2026-09-16). All logic lives in
    ``app.worker.kinds_session_topics.run_assign``; this shim keeps the
    import lazy, same rationale as ``_run_session_facets`` above. Note this
    one CAN raise (``EmbedderDegraded``) — see ``register_all_kinds()``'s
    comment on this kind's retry policy for why that's intended, not a bug
    to swallow here."""
    from app.worker.kinds_session_topics import run_assign

    return run_assign(payload)


def _run_corpus_chunks_embed(payload: dict) -> dict:
    from src.ingest.embedding_backfill import backfill_missing_embeddings

    return backfill_missing_embeddings(after_id=(payload or {}).get("after_id") or None)


def _run_corpus_chunks_pages(payload: dict) -> dict:
    from src.ingest.page_backfill import backfill_missing_pages

    payload = payload or {}
    return backfill_missing_pages(
        after_file_id=payload.get("after_file_id") or None,
        scan_ocr_never_used=payload.get("scan_ocr_never_used") is True,
    )


def _run_collections_search_mirror(payload: dict) -> dict:
    from src.ingest.search_mirror_job import run_mirror_job

    return run_mirror_job(payload)


def _run_graph_extraction_sweep(payload: dict) -> dict:
    from src.graph_extraction_sweep import run

    return run()


def _run_graph_record_reconcile(payload: dict) -> dict:
    from src.record_route import run_reconcile_job

    return run_reconcile_job(payload)


def _run_ontology_auto_proposal(payload: dict) -> dict:
    from src.ontology_auto import run

    return run(payload)


def _run_session_topics_fit(payload: dict) -> dict:
    """``session-topics-fit`` — one whole-corpus KMeans fit over already-
    embedded facet rows, landing as a new active clustering run (design
    2026-09-16). All logic lives in
    ``app.worker.kinds_session_topics.run_fit``; same lazy-import rationale
    as ``_run_session_facets`` above."""
    from app.worker.kinds_session_topics import run_fit

    return run_fit(payload)


def _run_session_taxonomy_name(payload: dict) -> dict:
    from app.worker.kinds_session_taxonomy import run_name

    return run_name(payload)


def _run_session_failure_issues(payload: dict) -> dict:
    from app.worker.kinds_session_failure_issues import run

    return run()


def _run_session_data_requests(payload: dict) -> dict:
    from app.worker.kinds_session_data_requests import run

    return run()


def _run_session_failure_signatures_backfill(payload: dict) -> dict:
    from app.worker.kinds_session_failure_signatures import run

    return run(payload)


def _run_issue_triage(payload: dict) -> dict:
    from app.worker.kinds_issue_triage import run

    return run(payload)


def _run_issue_triage_sweep(payload: dict) -> dict:
    from app.worker.kinds_issue_triage import sweep

    return sweep(payload)


def _run_issue_answer_route(payload: dict) -> dict:
    from app.worker.kinds_issue_triage import route

    return route(payload)


def _run_issue_answer_timeout(payload: dict) -> dict:
    from app.worker.kinds_issue_triage import time_out

    return time_out(payload)


def _run_session_topic_findings(payload: dict) -> dict:
    from app.worker.kinds_session_topic_findings import run

    return run()


def _run_skill_draft(payload: dict) -> dict:
    from app.worker.kinds_skill_draft import run

    return run()


def _run_route_compare(payload: dict) -> dict:
    from app.worker.kinds_route_compare import run_route_compare

    return run_route_compare(payload)


def _run_memory_use_judge(payload: dict) -> dict:
    from app.worker.kinds_memory_use_judge import run_memory_use_judge

    return run_memory_use_judge(payload)


#: Kinds whose payload gets this claimed job's own ``id`` merged in before
#: the handler runs — see :func:`_payload_for_handler`. A plain set, not a
#: per-kind flag on ``JobKind``: ``corpus-extraction`` and
#: ``corpus-extraction-shard`` (2026-09-03 auto-parallel-crawl design §4.3)
#: are the only two with anywhere to put it (``extraction_runs.job_id``,
#: on the run each one opens for itself), and a third consumer can add
#: itself here without a registry shape change.
_INJECT_JOB_ID_KINDS = frozenset({"corpus-extraction", "corpus-extraction-shard", "document-source-sync"})


def _payload_for_handler(job: dict) -> dict:
    """The payload a handler runs with — ``job["payload_json"]`` unchanged,
    except for :data:`_INJECT_JOB_ID_KINDS`, which get this claimed job's own
    ``id`` merged in as ``job_id`` when the payload does not already carry
    one.

    ``kind.handler`` (the ``JobKind`` contract, ``app/worker/registry.py``)
    only ever receives the payload dict — never the job row — so this is the
    one seam that can hand a handler its own job's id without widening that
    contract for every kind. ``connectors.sharepoint.crawler.run_builtin_
    crawl`` records it on the ``extraction_runs`` row it opens
    (``job_id``), which is what makes a run traceable back to the job that
    spawned it; before this it was always null, because nothing upstream of
    here ever supplied it (see that function's own docstring).

    Never mutates ``job["payload_json"]`` in place: a copy, so a payload
    that started with no ``job_id`` does not gain one behind the caller's
    back if it is inspected again after dispatch.
    """
    payload = job.get("payload_json") or {}
    if job.get("kind") in _INJECT_JOB_ID_KINDS and isinstance(payload, dict) and not payload.get("job_id"):
        return {**payload, "job_id": job.get("id")}
    if job.get("kind") in ("agent_response", "agent_run") and isinstance(payload, dict):
        enriched = {**payload}
        if job.get("created_at") is not None:
            enriched[JOB_CREATED_AT_PAYLOAD_KEY] = job["created_at"]
        if job.get("kind") == "agent_response" and job.get("id"):
            enriched[JOB_ID_PAYLOAD_KEY] = job["id"]
        return enriched
    return payload


def dispatch_job(job: dict) -> Any:
    """THE single dispatch-level entry point for running one claimed job's
    handler (F2b — audit-full-coverage plan, Task 4). Looks ``job["kind"]``
    up in the process-wide ``JOB_KINDS`` registry, runs its handler, and
    writes exactly one ``job.run`` audit row regardless of outcome — no
    individual ``_run_*`` handler above calls ``log_safe`` itself, so a
    future kind gets audit coverage for free just by registering through
    ``register_kind``.

    ``app/worker/runtime.py``'s ``_run_one`` calls this (via
    ``asyncio.to_thread``) INSTEAD OF ``kind.handler(job["payload_json"])``
    directly — the one place in the whole worker that actually executes a
    claimed job, so this is also the one place audit coverage needs to
    live (one dispatch-level wrapper, not one per kind), and (see
    :func:`_payload_for_handler`) the one place a handler's payload can be
    enriched with the job's own id without widening ``JobKind.handler``'s
    contract for every kind.

    Runs outside any HTTP request — there is no ASGI scope for
    ``src.audit_context``'s autofill to read, so ``duration_ms`` is
    measured explicitly here and ``client_kind="scheduler"`` is always
    passed. ``user_id=None``: a scheduled/worker job has no human caller to
    attribute the row to.
    """
    kind = JOB_KINDS[job["kind"]]
    t0 = time.monotonic()
    try:
        if kind.takes_claim:
            result = kind.handler(_payload_for_handler(job), ClaimContext(job["id"], job["lease_token"]))
        else:
            result = kind.handler(_payload_for_handler(job))
    except Exception as exc:
        log_safe(
            user_id=None,
            action="job.run",
            resource=f"job:{job['kind']}",
            params={"kind": job["kind"], "outcome": "error", "job_id": job.get("id")},
            result=f"error:{type(exc).__name__}",
            duration_ms=int((time.monotonic() - t0) * 1000),
            client_kind="scheduler",
        )
        raise
    log_safe(
        user_id=None,
        action="job.run",
        resource=f"job:{job['kind']}",
        params={"kind": job["kind"], "outcome": "success", "job_id": job.get("id")},
        result="success",
        duration_ms=int((time.monotonic() - t0) * 1000),
        client_kind="scheduler",
    )
    return result


def _run_artifact_mention_deliver(payload: dict) -> None:
    from app.worker.kinds_artifact_mentions import run_mention_delivery

    run_mention_delivery(payload)


def _run_artifact_reply_deliver(payload: dict) -> None:
    from app.worker.kinds_artifact_replies import run_reply_delivery

    run_reply_delivery(payload)


def _run_artifacts_expiry_reminders(payload: dict) -> dict:
    """``artifacts-expiry-reminders`` — see ``app.worker.kinds_artifact_expiry``."""
    from app.worker.kinds_artifact_expiry import run_expiry_reminders

    return run_expiry_reminders(payload)


def _run_artifacts_prepare(payload: dict) -> dict:
    from app.worker.kinds_artifact_prepare import run_prepare

    return run_prepare(payload)


def _run_artifacts_prepare_pair(payload: dict) -> Any:
    from app.worker.kinds_artifact_prepare import run_prepare_pair

    return run_prepare_pair(payload)


def _run_capability_evidence(payload: dict) -> dict:
    from app.worker.kinds_capability_evidence import run_capability_evidence

    return run_capability_evidence(payload)


def _run_directory_sweep(payload: dict) -> dict:
    from app.worker.kinds_directory_sweep import run_directory_sweep

    return run_directory_sweep(payload)


def _run_computers_idle_sweep(payload: dict) -> dict:
    from app.worker.kinds_computers_sweep import run_computers_idle_sweep

    return run_computers_idle_sweep(payload)


def _run_render_sweep(payload: dict) -> dict:
    from app.render import app_screenshots, previews
    from app.render.service import sweep

    return {**sweep(), "previews": previews.sweep(), "app_screenshots": app_screenshots.sweep()}


def _run_sharepoint_origin_classify(payload: dict):
    from app.worker.kinds_sharepoint_origin import run_sharepoint_origin_classify

    return run_sharepoint_origin_classify(payload)


def _run_sp_acl_walk(payload: dict):
    from app.worker.kinds_sharepoint_access import run_sp_acl_walk
    from connectors.sharepoint.access.jobs import run_one_at_a_time

    return run_one_at_a_time(run_sp_acl_walk, payload)


def _run_sp_membership_refresh(payload: dict):
    from app.worker.kinds_sharepoint_access import run_sp_membership_refresh
    from connectors.sharepoint.access.jobs import run_one_at_a_time

    return run_one_at_a_time(run_sp_membership_refresh, payload)


def _run_sp_delta(payload: dict):
    from app.worker.kinds_sharepoint_access import run_sp_delta

    return run_sp_delta(payload)


def _run_sp_content_delta(payload: dict):
    from app.worker.kinds_sharepoint_access import run_sp_content_delta

    return run_sp_content_delta(payload)


def _run_sp_acl_refresh(payload: dict):
    from app.worker.kinds_sharepoint_access import run_sp_acl_refresh
    from connectors.sharepoint.access.jobs import run_one_at_a_time

    return run_one_at_a_time(run_sp_acl_refresh, payload)


def _run_sp_reconcile(payload: dict):
    from app.worker.kinds_sharepoint_access import run_sp_reconcile

    return run_sp_reconcile(payload)


def _run_sp_directory_delta(payload: dict):
    from app.worker.kinds_sharepoint_access import run_sp_directory_delta

    return run_sp_directory_delta(payload)


def _run_sp_freshness_dispatch(payload: dict):
    from app.worker.kinds_sharepoint_access import run_sp_freshness_dispatch

    return run_sp_freshness_dispatch(payload)


def _run_sp_membership_part(payload: dict):
    from app.worker.kinds_sharepoint_access import run_sp_membership_part
    from connectors.sharepoint.access.jobs import LONG_WORK_SLOT, membership_users_slot, run_one_at_a_time

    users = (payload.get("part") or {}).get("kind") == "users"
    slot = membership_users_slot(str(payload["connection_id"])) if users else LONG_WORK_SLOT
    return run_one_at_a_time(run_sp_membership_part, payload, slot=slot)


def _run_certified_queries_check(payload: dict) -> dict:
    from app.worker.kinds_certified_query_checks import run_certified_queries_check

    return run_certified_queries_check(payload)


def _run_certified_query_recertified(payload: dict) -> dict:
    from app.worker.kinds_certified_query_notices import run_certified_query_recertified

    return run_certified_query_recertified(payload)


def _run_wallet_reconcile(payload: dict) -> dict:
    from app.worker.kinds_wallet_reconcile import run_wallet_reconcile

    return run_wallet_reconcile(payload)


def _run_push_maintenance(payload: dict) -> dict:
    from src.push.maintenance import run_push_maintenance

    return run_push_maintenance(payload)


def _run_push_inbox_drain(payload: dict) -> dict:
    from src.push.inbox import run_inbox_drain

    return run_inbox_drain(payload)


def _run_push_deliver(payload: dict):
    from src.push.delivery import run_push_deliver

    return run_push_deliver(payload)


def _run_admin_queue_notifications(payload: dict) -> dict:
    from app.services.admin_queue_notify import run_admin_queue_notifications

    return run_admin_queue_notifications(payload)


def _run_activity_prewarm(payload: dict) -> dict:
    from app.services.activity_summary import prewarm_activity_cache

    return prewarm_activity_cache()


def _run_memory_question_asks(payload: dict) -> dict:
    from src.corporate_memory.owner_digest import run_owner_digest
    from src.corporate_memory.question_inbox import run_asks

    return {**run_asks(), "digest": run_owner_digest()}


def _run_new_agent_cleanup(payload: dict) -> dict:
    from app.services.new_agent_cleanup import remove_untouched_new_agents

    return {"removed": len(remove_untouched_new_agents())}


def _run_sharepoint_crawl_watch(payload: dict) -> dict:
    from app.services.sharepoint_crawl_watch import run_sharepoint_crawl_watch

    return run_sharepoint_crawl_watch(payload)


def _run_document_source_sync(payload: dict) -> dict:
    from src.ingest.scheduled_document_sync import run_due

    return run_due(payload)


def _run_telemetry_identity_watch(payload: dict) -> dict:
    from app.services.telemetry_identity_watch import run_telemetry_identity_watch

    return run_telemetry_identity_watch(payload)


def _run_artifacts_access_ends(payload: dict) -> dict:
    from app.worker.kinds_artifact_access_ends import run_access_ends

    return run_access_ends(payload)


def _run_service_account_token_expiry(payload: dict) -> dict:
    from app.services.service_account_token_expiry import run_service_account_token_expiry

    return run_service_account_token_expiry(payload)


def _run_data_app_jobs_due(payload: dict) -> dict:
    from app.services.data_app_jobs import run_data_app_jobs_due

    return run_data_app_jobs_due(payload)


def _run_agent_job_deliveries(payload: dict) -> dict:
    from app.worker.kinds_agent_job_deliveries import run_agent_job_deliveries

    return run_agent_job_deliveries(payload)


def _run_service_problem_posts(payload: dict) -> dict:
    from app.worker.kinds_service_problem_posts import run_service_problem_posts

    return run_service_problem_posts(payload)


def _run_agent_schedule_result_post(payload: dict) -> Any:
    from app.worker.kinds_agent_schedule_result_post import run_agent_schedule_result_post

    return run_agent_schedule_result_post(payload)


def _run_agent_run(payload: dict, claim: ClaimContext) -> Any:
    from app.worker.kinds_agent_run import start_agent_run

    return start_agent_run(payload, claim)


def _run_agent_job_sweep(payload: dict) -> dict:
    from app.worker.kinds_agent_run import run_agent_job_sweep

    return run_agent_job_sweep(payload)


def _run_voice_call_post(payload: dict) -> dict:
    from app.worker.kinds_voice import run_voice_call_post

    return run_voice_call_post(payload)


def _run_phone_call_result(payload: dict) -> Any:
    from app.worker.kinds_voice import run_phone_call_result

    return run_phone_call_result(payload)


def _run_voice_call_sweep(payload: dict) -> dict:
    from app.worker.kinds_voice import run_voice_call_sweep

    return run_voice_call_sweep(payload)


def _run_wallet_catalog_sync(payload: dict) -> dict:
    from app.worker.kinds_wallet_catalog_sync import run_wallet_catalog_sync

    return run_wallet_catalog_sync(payload)


def _run_artifacts_usage_telemetry_flush(payload: dict) -> dict:
    """``artifacts-usage-telemetry-flush`` — see ``src.artifacts.usage_telemetry.flush``."""
    from src.artifacts.usage_telemetry import flush

    return flush()


def _run_artifacts_usage_daily(payload: dict) -> dict:
    """``artifacts-usage-daily`` — see ``src.artifacts.usage_telemetry.run_daily``."""
    from src.artifacts.usage_telemetry import run_daily

    return run_daily()


_PRODUCT_EVENTS_BACKFILL_LEASE_S = 3600


def _run_product_events_flush(payload: dict) -> dict:
    from src.product_events.sink import flush

    return flush()


def _run_ops_export(payload: dict) -> dict:
    from src.ops_export.runner import tick

    days = payload.get("days")
    return tick(
        force=bool(payload.get("force")),
        days=int(days) if days else None,
        trigger=str(payload.get("trigger") or "scheduler"),
    )


def _run_instance_mirror(payload: dict) -> dict | Deferred:
    from datetime import datetime, timedelta

    from src.instance_mirror.sync import tick

    reconcile = payload.get("reconcile")
    result = tick(
        trigger=str(payload.get("trigger") or "scheduler"),
        reconcile=bool(reconcile) if reconcile is not None else None,
        reset=bool(payload.get("reset")),
    )
    if result.get("status") == "busy" and (payload.get("reset") or reconcile):
        return Deferred(run_after=datetime.now(UTC) + timedelta(minutes=2), payload=payload)
    return result


def _run_brain_test_cleanup(payload: dict) -> dict:
    from app.worker.kinds_brain_test_cleanup import run_brain_test_cleanup

    return run_brain_test_cleanup(payload)


def _run_extraction_runs_prune(payload: dict) -> dict:
    from app.worker.kinds_extraction_runs_prune import run_extraction_runs_prune

    return run_extraction_runs_prune(payload)


def _run_usage_turn_days_check(payload: dict) -> dict:
    from app.worker.kinds_usage_turn_days_check import run_usage_turn_days_check

    return run_usage_turn_days_check(payload)


def _run_usage_days_apply(payload: dict) -> dict:
    from app.worker.kinds_usage_days import run_usage_days_apply

    return run_usage_days_apply(payload)


def _run_usage_days_build(payload: dict) -> dict:
    from app.worker.kinds_usage_days import run_usage_days_build

    return run_usage_days_build(payload)


def _run_usage_days_check(payload: dict) -> dict:
    from app.worker.kinds_usage_days import run_usage_days_check

    return run_usage_days_check(payload)


def _run_jobs_prune(payload: dict) -> dict:
    from app.worker.kinds_jobs_prune import run_jobs_prune

    return run_jobs_prune(payload)


def _run_session_sensitivity(payload: dict) -> Any:
    from app.worker.kinds_session_sensitivity import run_session_sensitivity

    return run_session_sensitivity(payload)


def _run_product_events_prune(payload: dict) -> dict:
    from src.product_events.sink import prune

    return prune()


def _run_product_events_unfinished_turns(payload: dict) -> dict:
    from src.product_events.unfinished_turns import run

    return run()


def _run_product_events_backfill(payload: dict) -> dict:
    from datetime import datetime

    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from app.coordination.leases import default_holder_id
    from src.product_events import backfill

    lease_name = "product-events-backfill"
    holder = default_holder_id()
    held = False
    try:
        if not coordination().lease_acquire(lease_name, holder, ttl_s=_PRODUCT_EVENTS_BACKFILL_LEASE_S):
            return {"skipped": "lock_held"}
        held = True
    except CoordinationUnavailable:
        logger.warning("product-events-backfill: coordination backend unavailable; proceeding unserialized")
    try:
        until = payload.get("until")
        return backfill.run(datetime.fromisoformat(payload["since"]), datetime.fromisoformat(until) if until else None)
    finally:
        if held:
            try:
                coordination().lease_release(lease_name, holder)
            except CoordinationUnavailable:
                pass


def _run_support_sync(payload: dict) -> dict | Deferred | None:
    """Retry half of the outbound support mirror.

    No-ops when no tracker is configured; the scheduler omits the row
    entirely on such an instance, so this only catches a stale enqueue.
    """
    from app.worker.kinds_support_sync import run_support_sync

    return run_support_sync(payload)


def _run_support_pull(payload: dict) -> dict | None:
    from app.worker.kinds_support_pull import run_support_pull

    return run_support_pull(payload)


def _run_report_action_start(payload: dict) -> dict:
    from src.artifacts.action_runs import retire_queued_start

    return {"outcome": retire_queued_start(payload["run_id"]) or "skipped"}


def _run_monitoring(payload: dict, claim: Any) -> dict:
    from app.worker.kinds_monitoring import run_monitoring

    return run_monitoring(payload, claim)


def _run_monitoring_sweep(payload: dict) -> dict:
    from src.monitoring.runtime import sweep_due

    return sweep_due()


def register_all_kinds() -> None:
    """Register the real job kinds. Idempotent — safe to call more than
    once (e.g. across test re-imports); ``register_kind`` replaces any
    existing entry of the same name rather than erroring.

    **``agent_response`` is registered CONDITIONALLY** (role-split review
    carry-over, Task 9) — every other kind here always registers
    unconditionally, since ``app/worker/runtime.py``'s lane slots only ever
    claim kinds present in the process-wide ``JOB_KINDS`` registry (see
    ``_kinds_for_lane``). ``agent_response``'s handler
    (``_run_agent_response`` above) needs the live ``ChatManager`` singleton
    (``app.chat.manager.get_current_chat_manager``/``get_current_chat_loop``)
    to actually run a turn — and in the role-split deployment topology
    (``Role.GATEWAY`` owns chat; ``Role.WORKER`` may run in a SEPARATE
    process/replica with no chat manager at all — see ``app/main.py``'s
    CHAT-INIT block), a worker-only process has neither. Before this fix,
    every process registered the kind unconditionally regardless of role,
    so a worker-only process would claim an ``agent_response`` job, find
    ``get_current_chat_manager()`` is ``None``, raise, and permanently fail
    the job (``retry_in_seconds=None`` — see below): background/degraded
    agent runs were silently unrunnable on that topology.

    Gating registration on ``get_current_chat_manager() is not None``
    instead makes a worker-only process simply never add ``agent_response``
    to its ``JOB_KINDS`` — ``_kinds_for_lane(LIGHT_LANE)`` then never
    includes it, so that process's LIGHT lane slots never claim one of
    these jobs; the job stays ``'queued'``, visible via ``GET
    /api/v1/jobs/{id}``, until a process that DOES host a chat manager
    (gateway-colocated worker — i.e. ``Role.GATEWAY`` and ``Role.WORKER``
    both enabled, which is what the default ``all``/single-container
    topology already gives you) claims it instead.

    Ordering requirement this relies on: ``app/main.py``'s lifespan calls
    ``set_current_chat_manager(app.state.chat_manager)`` (CHAT-INIT settling
    to a real manager or ``None``) BEFORE calling ``register_all_kinds()`` —
    see the comment at that call site. Calling this function before CHAT-INIT
    has run would see a stale/no manager even on a real gateway process.
    """
    register_kind(
        JobKind(
            name="document-reader-refresh",
            handler=_run_document_reader_refresh,
            lane=HEAVY_LANE,
            lease_seconds=360,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="data-refresh",
            handler=_run_data_refresh,
            lane=HEAVY_LANE,
            lease_seconds=_data_refresh_lease_seconds(),
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            # LIGHT: network-bound, one request per queued item, no DuckDB
            # rebuild. A tick's budget can exceed this lease; the worker's
            # heartbeat is what renews it mid-run, not the handler's own
            # deadline.
            name="support-sync",
            handler=_run_support_sync,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="support-pull",
            handler=_run_support_pull,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="marketplaces-sync",
            handler=_run_marketplaces_sync,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="session-collector",
            handler=_run_session_collector,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="jira-refresh",
            handler=_run_jira_refresh,
            lane=HEAVY_LANE,
            lease_seconds=_DEFAULT_JIRA_REFRESH_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            # LIGHT lane: this is network-bound (one request per organization), not a
            # DuckDB rebuild. It touches extract.duckdb only for the brief `_meta`
            # update, which takes `rebuild_mutex()` itself, so it does not need the
            # HEAVY lane's concurrency-1 serialisation.
            name="jira-org-refresh",
            handler=_run_jira_org_refresh,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_JIRA_ORG_REFRESH_LEASE_S,
            retry_in_seconds=3600,
        )
    )
    register_kind(
        JobKind(
            name="ducklake-maintenance",
            handler=_run_ducklake_maintenance,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_DUCKLAKE_MAINTENANCE_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="analytics-migrate",
            handler=_run_analytics_migrate,
            lane=HEAVY_LANE,
            # Same cost class as data-refresh (a full extracts-tree rebuild,
            # just into a different target backend) — reuse the same
            # generous lease default/override knob rather than inventing a
            # second one.
            lease_seconds=_data_refresh_lease_seconds(),
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="distribution-mirror",
            handler=_run_distribution_mirror,
            lane=LIGHT_LANE,
            # Same LIGHT-lane default as marketplaces-sync/session-collector/
            # corporate-memory: bounded by the number of tables + their
            # individual upload times, not multi-minute by design. No
            # dedicated env override — a mirror run is bounded work, unlike
            # the ducklake catalog operations that justified their own knob.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="webhook-deliver",
            handler=_run_webhook_deliver,
            lane=LIGHT_LANE,
            # Plain outbound HTTP POST bounded by
            # AGNES_WEBHOOK_DELIVERY_TIMEOUT_S (app.chat.webhook_delivery,
            # default 10s) — the LIGHT-lane default lease is comfortably
            # generous over that.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            # Short, bounded backoff — a transient outage on the receiving
            # end should recover in a minute or two; agent_webhooks' own
            # consecutive_failures/webhook_max_failures counter (not this
            # job's attempts) is what ultimately disables a permanently-dead
            # endpoint (see app.chat.webhook_delivery.deliver).
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="artifact-webhook-deliver",
            handler=_run_artifact_webhook_deliver,
            lane=LIGHT_LANE,
            # Same cost class as `webhook-deliver` above — a plain outbound
            # HTTP POST bounded by the same delivery timeout.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            # Same short, bounded backoff — `artifact_webhooks.failures` (not
            # this job's attempts) is what ultimately disables a
            # permanently-dead endpoint.
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="data-app-alert-deliver",
            handler=_run_data_app_alert_deliver,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="artifact-watch-deliver",
            handler=_run_artifact_watch_deliver,
            lane=LIGHT_LANE,
            # One signed POST or one enqueue per digest — same cost class as
            # `artifact-webhook-deliver`.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            # Only a failed URL delivery raises (its changes are put back
            # first); the channel's own failure counter, not this job's
            # attempts, is what disables a dead receiver.
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="artifact-watch-relay",
            handler=_run_artifact_watch_relay,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            # A relay records its own failure on the channel and never
            # raises for a refused send; a retry would double-post.
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-summarize",
            handler=_run_artifacts_summarize,
            lane=LIGHT_LANE,
            # One bounded LLM call (at most ~20 KB of input, a few hundred
            # output tokens) — well inside the LIGHT-lane default lease.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            # A provider hiccup clears in minutes; the job's max_attempts
            # (not an ever-growing backoff) is what gives up on a version.
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-index",
            handler=_run_artifacts_index,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="knowledge-repository-index",
            handler=_run_knowledge_repository_index,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=120,
        )
    )
    register_kind(
        JobKind(
            name="knowledge-repository-capture",
            handler=_run_knowledge_repository_capture,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=600,
        )
    )
    register_kind(
        JobKind(
            name="artifact-follow-backfill",
            handler=_run_artifact_follow_backfill,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="personal-agent-provision",
            handler=_run_personal_agent_provision,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="personal-agent-wake",
            handler=_run_personal_agent_wake,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
            takes_claim=True,
        )
    )
    register_kind(
        JobKind(
            name="personal-agent-sweep",
            handler=_run_personal_agent_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="agent-notify-sweep",
            handler=_run_agent_notify_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="workflow-run",
            handler=_run_workflow_run,
            lane=WORKFLOW_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
            takes_claim=True,
        )
    )
    register_kind(
        JobKind(
            name="workflow-sweep",
            handler=_run_workflow_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="workflow-event-deliveries",
            handler=_run_workflow_event_deliveries,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="workflow-watch",
            handler=_run_workflow_watch,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="knowledge-repository-share-writeback",
            handler=_run_knowledge_repository_share_writeback,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=120,
        )
    )
    register_kind(
        JobKind(
            name="knowledge-repository-relabel-sweep",
            handler=_run_knowledge_repository_relabel_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="agent-task-sweep",
            handler=_run_agent_task_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="personal-agent-digest",
            handler=_run_personal_agent_digest,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
            takes_claim=True,
        )
    )
    register_kind(
        JobKind(
            name="personal-agent-deliver",
            handler=_run_personal_agent_deliver,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="artifact-follow-maintenance",
            handler=_run_artifact_follow_maintenance,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifact-thumbs-fill",
            handler=_run_artifact_thumbs_fill,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifact-visits-close",
            handler=_run_artifact_visits_close,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="knowledge-import-sweep",
            handler=_run_knowledge_import_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="issue-connector-maintenance",
            handler=_run_issue_connector_maintenance,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="knowledge-import-inventory",
            handler=_run_knowledge_import_inventory,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
            transient_retry_in_seconds=60,
            takes_claim=True,
        )
    )
    register_kind(
        JobKind(
            name="knowledge-import-run",
            handler=_run_knowledge_import_run,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
            transient_retry_in_seconds=60,
            takes_claim=True,
        )
    )
    register_kind(
        JobKind(
            name="artifact-event-sequence",
            handler=_run_artifact_event_sequence,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-code-review",
            handler=_run_artifacts_code_review,
            lane=LIGHT_LANE,
            # A scan plus a few bounded LLM calls whose whole budget is
            # ``artifacts.code_review.timeout_seconds`` (default 120 s).
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            # No automatic retry: a failed review is recorded as ``error``
            # (data held) and re-run on purpose, never looped on a provider.
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-blob-delete",
            handler=_run_artifacts_blob_delete,
            lane=LIGHT_LANE,
            # A bounded page of DELETEs against the artifacts bucket —
            # same cost class as the other LIGHT-lane outbox/sweep kinds.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=600,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-reserved-expire",
            handler=_run_artifacts_reserved_expire,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=600,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-import",
            handler=_run_artifacts_import,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S * 2,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-import-finalize",
            handler=_run_artifacts_import_finalize,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-reconcile",
            handler=_run_artifacts_reconcile,
            lane=LIGHT_LANE,
            # A full bucket listing under two prefixes — still bounded, but
            # generous relative to its siblings above since it is the one
            # kind that talks to the object store beyond a handful of
            # DELETEs; the coordination lease inside
            # `src.artifacts.gc.reconcile` is what actually prevents two
            # of these overlapping, not this lease (that one just bounds
            # how long THIS worker holds the job claim).
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=600,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-refresh",
            handler=_run_artifacts_refresh,
            lane=LIGHT_LANE,
            # Bounded by ``artifacts.limits.query_timeout_s`` per query times
            # a manifest's query count — comfortably under the LIGHT-lane
            # default; the per-artifact coordination lease inside the
            # handler (not this job-claim lease) is what stops two runs for
            # the same artifact overlapping.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-filtered-run",
            handler=_run_artifacts_filtered_run,
            lane=PERSON_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="artifact-mention-deliver",
            handler=_run_artifact_mention_deliver,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="artifact-reply-deliver",
            handler=_run_artifact_reply_deliver,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="capability-evidence",
            handler=_run_capability_evidence,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="directory-sweep",
            handler=_run_directory_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DIRECTORY_SWEEP_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="computers-idle-sweep",
            handler=_run_computers_idle_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="render-sweep",
            handler=_run_render_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-access-ends",
            handler=_run_artifacts_access_ends,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-prepare",
            handler=_run_artifacts_prepare,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-prepare-pair",
            handler=_run_artifacts_prepare_pair,
            lane=LIGHT_LANE,
            lease_seconds=900,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-expiry-reminders",
            handler=_run_artifacts_expiry_reminders,
            lane=LIGHT_LANE,
            # A scan query plus a bounded batch of sends (email, chat, job
            # enqueues) — the same cost class as the other artifacts sweeps.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            # No retry: the next 15-minute tick picks up whatever is still
            # pending, and a notice is claimed once whatever happens here.
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="certified-queries-check",
            handler=_run_certified_queries_check,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="certified-query-recertified",
            handler=_run_certified_query_recertified,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="wallet-reconcile",
            handler=_run_wallet_reconcile,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="push-maintenance",
            handler=_run_push_maintenance,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="push-inbox-drain",
            handler=_run_push_inbox_drain,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="push-deliver",
            handler=_run_push_deliver,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="admin-queue-notifications",
            handler=_run_admin_queue_notifications,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="activity-prewarm",
            handler=_run_activity_prewarm,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="memory-question-asks",
            handler=_run_memory_question_asks,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="new-agent-cleanup",
            handler=_run_new_agent_cleanup,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sharepoint-origin-classify",
            handler=_run_sharepoint_origin_classify,
            lane=EXTRACTION_LANE,
            lease_seconds=_DEFAULT_EXTRACTION_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sp-acl-walk",
            handler=_run_sp_acl_walk,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sp-membership-refresh",
            handler=_run_sp_membership_refresh,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sp-membership-part",
            handler=_run_sp_membership_part,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sp-delta",
            handler=_run_sp_delta,
            lane=LIGHT_LANE,
            lease_seconds=_SP_DELTA_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sp-content-delta",
            handler=_run_sp_content_delta,
            lane=EXTRACTION_LANE,
            lease_seconds=_DEFAULT_EXTRACTION_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sp-acl-refresh",
            handler=_run_sp_acl_refresh,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sp-reconcile",
            handler=_run_sp_reconcile,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sp-directory-delta",
            handler=_run_sp_directory_delta,
            lane=LIGHT_LANE,
            lease_seconds=_SP_DELTA_LEASE_S,
            retry_in_seconds=10,
        )
    )
    register_kind(
        JobKind(
            name="sp-freshness-dispatch",
            handler=_run_sp_freshness_dispatch,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sharepoint-crawl-watch",
            handler=_run_sharepoint_crawl_watch,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="document-source-sync",
            handler=_run_document_source_sync,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="telemetry-identity-watch",
            handler=_run_telemetry_identity_watch,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="service-account-token-expiry",
            handler=_run_service_account_token_expiry,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="data-app-jobs-due",
            handler=_run_data_app_jobs_due,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="agent-job-deliveries",
            handler=_run_agent_job_deliveries,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="service-problem-posts",
            handler=_run_service_problem_posts,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="agent-schedule-result-post",
            handler=_run_agent_schedule_result_post,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=60,
            transient_retry_in_seconds=30,
        )
    )
    register_kind(
        JobKind(
            name="agent-job-sweep",
            handler=_run_agent_job_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="voice-call-post",
            handler=_run_voice_call_post,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="workflow-phone-call-result",
            handler=_run_phone_call_result,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=30,
        )
    )
    register_kind(
        JobKind(
            name="voice-call-sweep",
            handler=_run_voice_call_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="wallet-catalog-sync",
            handler=_run_wallet_catalog_sync,
            lane=LIGHT_LANE,
            lease_seconds=_WALLET_CATALOG_SYNC_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-usage-telemetry-flush",
            handler=_run_artifacts_usage_telemetry_flush,
            lane=LIGHT_LANE,
            # One bounded HTTP POST (<= 100 records) plus outbox updates.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            # No job-level retry: the per-event backoff lives in the outbox,
            # and the next one-minute tick picks up whatever is due.
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="artifacts-usage-daily",
            handler=_run_artifacts_usage_daily,
            lane=LIGHT_LANE,
            # One aggregate query, one insert per active artifact, one prune.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="product-events-flush",
            handler=_run_product_events_flush,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="ops-export",
            handler=_run_ops_export,
            lane=LIGHT_LANE,
            lease_seconds=RUN_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name=MIRROR_JOB_KIND,
            handler=_run_instance_mirror,
            lane=LIGHT_LANE,
            lease_seconds=MIRROR_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="extraction-runs-prune",
            handler=_run_extraction_runs_prune,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="brain-test-cleanup",
            handler=_run_brain_test_cleanup,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="usage-turn-days-check",
            handler=_run_usage_turn_days_check,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="usage-days-apply",
            handler=_run_usage_days_apply,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="usage-days-build",
            handler=_run_usage_days_build,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="usage-days-check",
            handler=_run_usage_days_check,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="jobs-prune",
            handler=_run_jobs_prune,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    from app.worker.kinds_session_sensitivity import LEASE_SECONDS as SESSION_SENSITIVITY_LEASE_S

    register_kind(
        JobKind(
            name="session-sensitivity-rate",
            handler=_run_session_sensitivity,
            lane=LIGHT_LANE,
            lease_seconds=SESSION_SENSITIVITY_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="product-events-prune",
            handler=_run_product_events_prune,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="product-events-unfinished-turns",
            handler=_run_product_events_unfinished_turns,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="product-events-backfill",
            handler=_run_product_events_backfill,
            lane=LIGHT_LANE,
            lease_seconds=_PRODUCT_EVENTS_BACKFILL_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="knowledge-packaging",
            handler=_run_knowledge_packaging,
            lane=LIGHT_LANE,
            # Heartbeat-protected, same default as the other LIGHT kinds —
            # NOT sized to the pass's own duration (bounded separately, by
            # _DEFAULT_KNOWLEDGE_PACKAGING_TIMEOUT_S, enforced inside
            # run_packaging_pass via `deadline`). See the module docstring's
            # lease/retry tuning note.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="analytics-rebuild",
            handler=_run_analytics_rebuild,
            lane=HEAVY_LANE,
            # Same cost class as data-refresh (BQ extract rebuild + master
            # views) — reuse its lease knob.
            lease_seconds=_data_refresh_lease_seconds(),
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="data-app-tables-rebuild",
            handler=_run_data_app_tables_rebuild,
            lane=HEAVY_LANE,
            lease_seconds=_data_refresh_lease_seconds(),
            retry_in_seconds=60,
        )
    )
    register_kind(
        JobKind(
            name="collections-purge",
            handler=_run_collections_purge,
            lane=HEAVY_LANE,
            # extract.duckdb surgery + rebuild_source — same serialization
            # class as the other analytics writers, so HEAVY (concurrency 1).
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="collections-rebuild",
            handler=_run_collections_rebuild,
            lane=HEAVY_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="corpus-extraction",
            handler=_run_corpus_extraction,
            lane=EXTRACTION_LANE,
            # Heartbeat-protected, NOT tied to extraction.timeout_s (the
            # crawl's own wall-clock bound, enforced separately, inside the
            # crawl) — see the module docstring's lease/retry tuning note.
            lease_seconds=_DEFAULT_EXTRACTION_LEASE_S,
            # No automatic retry: a failed run (bad credentials, a crawl
            # error, an exhausted throttle budget) needs an operator to look
            # at it, not an unattended re-run a few minutes later.
            retry_in_seconds=None,
            # ...UNLESS the raised exception is a TRANSIENT infrastructure
            # fault (TCRD-296 C.11) — see `_TRANSIENT_INGEST_RETRY_S`.
            transient_retry_in_seconds=_TRANSIENT_INGEST_RETRY_S,
        )
    )
    register_kind(
        JobKind(
            name="sharepoint-folder-reindex",
            handler=_run_sharepoint_folder_reindex,
            lane=INTERACTIVE_LANE,
            lease_seconds=_DEFAULT_EXTRACTION_LEASE_S,
            retry_in_seconds=None,
            transient_retry_in_seconds=_TRANSIENT_INGEST_RETRY_S,
        )
    )
    register_kind(
        JobKind(
            name="corpus-extraction-shard",
            handler=_run_corpus_extraction_shard,
            # Same lane as corpus-extraction — a shard child IS a crawl,
            # just over a narrower set of targets.
            lane=EXTRACTION_LANE,
            # Same lease shape as corpus-extraction above.
            lease_seconds=_DEFAULT_EXTRACTION_LEASE_S,
            # No automatic retry — same rationale as corpus-extraction: a
            # failed shard needs an operator to look at it, not an
            # unattended re-run. (Re-running just this shard is still
            # possible via `POST …/extract` with `shards: [index]` —
            # app/api/admin_sharepoint.py, Task 5.)
            retry_in_seconds=None,
            # Same TCRD-296 C.11 opt-in as corpus-extraction above.
            transient_retry_in_seconds=_TRANSIENT_INGEST_RETRY_S,
        )
    )
    register_kind(
        JobKind(
            name="sharepoint-acl-sync",
            handler=_run_sharepoint_acl_sync,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="artifact-read-aloud-render",
            handler=_run_artifact_read_aloud_render,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sharepoint-subtree-sweep",
            handler=_run_sharepoint_subtree_sweep,
            lane=LIGHT_LANE,
            # Heartbeat-protected, same default LIGHT-kind lease as every
            # other kind here — NOT sized to the probe pass's own multi-hour
            # duration (spec §6.2). See the module docstring's lease/retry
            # tuning note.
            lease_seconds=_sp_sweep_lease_seconds(),
            # No automatic retry — same rationale as corpus-extraction: a
            # failed multi-hour sweep (throttling, a Graph outage mid-walk)
            # needs an operator to look at it, not an unattended re-run.
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="sharepoint-facts-extraction",
            handler=_run_sharepoint_facts_extraction,
            # Same lane as corpus-extraction: an LLM-calling document-
            # processing stage, the same cost/resource class — shares its
            # concurrency ceiling rather than getting its own.
            lane=EXTRACTION_LANE,
            # Heartbeat-protected, NOT tied to the pass's own
            # extraction.facts.run_timeout_s (its wall-clock bound, enforced
            # separately inside run_standalone_facts_extraction, between
            # documents) — same shape as corpus-extraction's own lease
            # above. See the module docstring's lease/retry tuning note.
            lease_seconds=_DEFAULT_EXTRACTION_LEASE_S,
            # No automatic retry: a failed pass (no model credential, an
            # exhausted retry budget) needs an operator to look at it, not
            # an unattended re-run — and a resumed run already picks up
            # from the persisted per-document state anyway, same rationale
            # as corpus-extraction above.
            retry_in_seconds=None,
            # Same TCRD-296 C.11 opt-in as corpus-extraction above.
            transient_retry_in_seconds=_TRANSIENT_INGEST_RETRY_S,
        )
    )
    register_kind(
        JobKind(
            # design 2026-09-08 §3.12, Task 11: conversation-corpus export
            # push sink. Registered UNCONDITIONALLY, same no-op posture as
            # distribution-mirror/ducklake-maintenance above — the handler
            # itself (app/worker/kinds_conversation_export.py) no-ops when
            # observability.conversation_export.endpoint is unset, when the
            # content-export policy excludes workload chat, or on a
            # DuckDB-backed instance (swallows RequiresPostgresBackend), so
            # a stray/manual enqueue on an instance that never turned this
            # on is harmless.
            name="conversation-export",
            handler=_run_conversation_export,
            lane=LIGHT_LANE,
            # Heartbeat-protected, same default as the other LIGHT kinds —
            # bounded by the destination endpoint's own responsiveness plus
            # a fixed number of retries, not multi-minute by design.
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            # design 2026-09-14: chat-corpus facet extraction. Registered
            # UNCONDITIONALLY, same no-op posture as conversation-export above
            # — the handler returns a skipped result when the feature is off,
            # when the chat corpus is excluded, or on a DuckDB-backed instance.
            name="session-facets",
            handler=_run_session_facets,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="chat-upload-pdf-convert",
            handler=_run_chat_upload_pdf_convert,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="client-session-projection",
            handler=_run_client_session_projection,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="client-session-reprojection",
            handler=_run_client_session_reprojection,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="private-session-batch-purge",
            handler=_run_private_batch_purge,
            lane=LIGHT_LANE,
            lease_seconds=_PRIVATE_BATCH_PURGE_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="brain-fast-path",
            handler=_run_brain_fast_path,
            lane=LIGHT_LANE,
            lease_seconds=420,
            retry_in_seconds=120,
        )
    )
    register_kind(
        JobKind(
            name="corporate-memory-improve",
            handler=_run_corporate_memory_improve,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )
    register_kind(
        JobKind(
            name="brain-pages-sync",
            handler=_run_brain_pages_sync,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="brain-pages-settle",
            handler=_run_brain_pages_settle,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="brain-pages-audit",
            handler=_run_brain_pages_audit,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            # design 2026-09-16: conversation-topic clustering, assign half.
            # Registered UNCONDITIONALLY, same no-op posture as session-facets
            # above — both this and session-topics-fit below (see
            # app/worker/kinds_session_topics.py) return a clean "skipped"
            # result when the feature is off, the embeddings extra is absent,
            # or the instance is DuckDB-backed.
            #
            # retry_in_seconds=300 (matches session-facets above): a raised
            # EmbedderDegraded is a real failure and should surface loudly
            # via jobs.error on every retry, not be swallowed — see that
            # exception's own docstring.
            name="session-topics-assign",
            handler=_run_session_topics_assign,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=300,
        )
    )

    register_kind(
        JobKind(
            name="corpus-chunks-embed",
            handler=_run_corpus_chunks_embed,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )

    register_kind(
        JobKind(
            name="corpus-chunks-pages",
            handler=_run_corpus_chunks_pages,
            lane=EXTRACTION_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )

    register_kind(
        JobKind(
            name="collections-search-mirror",
            handler=_run_collections_search_mirror,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )

    register_kind(
        JobKind(
            name="ontology-auto-proposal",
            handler=_run_ontology_auto_proposal,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )

    register_kind(
        JobKind(
            name="graph-extraction-sweep",
            handler=_run_graph_extraction_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )

    register_kind(
        JobKind(
            name="graph-record-reconcile",
            handler=_run_graph_record_reconcile,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )

    register_kind(
        JobKind(
            name="session-topics-fit",
            handler=_run_session_topics_fit,
            lane=LIGHT_LANE,
            # Sized to the heartbeat, never to expected duration — see the
            # module docstring's "Lease/retry tuning" note.
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            # Deliberately no auto-retry: the next assign tick re-enqueues a
            # fit anyway (there is still no valid active run), and the
            # previous active run stays intact meanwhile, for an operator to
            # look at the failure.
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="session-taxonomy-name",
            handler=_run_session_taxonomy_name,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="session-failure-issues",
            handler=_run_session_failure_issues,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=3600,
        )
    )
    register_kind(
        JobKind(
            name="session-data-requests",
            handler=_run_session_data_requests,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=3600,
        )
    )
    register_kind(
        JobKind(
            name="session-failure-signatures-backfill",
            handler=_run_session_failure_signatures_backfill,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name=TRIAGE_JOB_KIND,
            handler=_run_issue_triage,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=TRIAGE_RETRY_IN_SECONDS,
        )
    )
    register_kind(
        JobKind(
            name="issue-triage-sweep",
            handler=_run_issue_triage_sweep,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name=ANSWER_ROUTE_JOB_KIND,
            handler=_run_issue_answer_route,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=TRIAGE_RETRY_IN_SECONDS,
        )
    )
    register_kind(
        JobKind(
            name=ANSWER_TIMEOUT_JOB_KIND,
            handler=_run_issue_answer_timeout,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=TRIAGE_RETRY_IN_SECONDS,
        )
    )
    register_kind(
        JobKind(
            name="session-topic-findings",
            handler=_run_session_topic_findings,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_LIGHT_LEASE_S,
            retry_in_seconds=3600,
        )
    )
    register_kind(
        JobKind(
            name="skill-draft",
            handler=_run_skill_draft,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=3600,
        )
    )
    register_kind(
        JobKind(
            name="route-compare",
            handler=_run_route_compare,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="memory-use-judge",
            handler=_run_memory_use_judge,
            lane=LIGHT_LANE,
            lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="report-action-start",
            handler=_run_report_action_start,
            lane=AGENT_LANE,
            lease_seconds=60,
            retry_in_seconds=None,
        )
    )
    register_kind(
        JobKind(
            name="monitoring-evaluate",
            handler=_run_monitoring,
            lane=AGENT_LANE,
            lease_seconds=360,
            retry_in_seconds=None,
            takes_claim=True,
        )
    )
    register_kind(
        JobKind(
            name="monitoring-sweep",
            handler=_run_monitoring_sweep,
            lane=LIGHT_LANE,
            lease_seconds=60,
            retry_in_seconds=None,
        )
    )
    from app.chat.manager import get_current_chat_manager

    if get_current_chat_manager() is not None:
        register_kind(
            JobKind(
                name="agent_response",
                handler=_run_agent_response,
                lane=AGENT_LANE,
                # Lease covers the job's own internal wait (default 1800s,
                # AGNES_AGENT_RESPONSE_JOB_TIMEOUT_S) plus this margin — the
                # heartbeat renews well before either expires, so this is a
                # ceiling on "how long before a crashed/stuck run is
                # reclaimed", not a hard timeout on the underlying chat turn.
                lease_seconds=_agent_response_job_timeout_seconds() + 120,
                # No retry: a fresh retry would re-run `run_one_shot` and
                # re-send the user's prompt a second time (or, for `"continue"`,
                # re-attach to a `chat_id` that may have already produced and
                # lost its only answer) — neither is a safe automatic retry
                # target. A failed job stays `'failed'`; the caller sees that
                # via `GET /api/v1/jobs/{id}` and can re-POST if they want a
                # fresh attempt.
                retry_in_seconds=None,
            )
        )
        register_kind(
            JobKind(
                name="agent-message-deliver",
                handler=_run_agent_message_deliver,
                lane=AGENT_LANE,
                lease_seconds=_agent_response_job_timeout_seconds() + 120,
                retry_in_seconds=60,
            )
        )
        register_kind(
            JobKind(
                name="agent_run",
                handler=_run_agent_run,
                lane=AGENT_LANE,
                lease_seconds=_AGENT_RUN_START_LEASE_S,
                retry_in_seconds=None,
                takes_claim=True,
            )
        )
        register_kind(
            JobKind(
                name="corporate-memory-check",
                handler=_run_corporate_memory_checks,
                lane=AGENT_LANE,
                lease_seconds=900,
                retry_in_seconds=600,
            )
        )
        register_kind(
            JobKind(
                name="corporate-memory-recheck",
                handler=_run_corporate_memory_rechecks,
                lane=AGENT_LANE,
                lease_seconds=900,
                retry_in_seconds=600,
            )
        )
        register_kind(
            JobKind(
                name="brain-score-run",
                handler=_run_brain_score,
                lane=AGENT_LANE,
                lease_seconds=_DEFAULT_HEARTBEAT_PROTECTED_LEASE_S,
                retry_in_seconds=None,
                transient_retry_in_seconds=60,
                takes_claim=True,
            )
        )
    else:
        # This process has no live ChatManager (role-split topology, chat
        # disabled/misconfigured, or `set_current_chat_manager()` hasn't run
        # yet — see the docstring above). Leaving the kind unregistered here
        # means a worker-only process's lane slots never claim an
        # `agent_response` job — see `_kinds_for_lane` in
        # `app/worker/runtime.py` — so it stays `'queued'` for a
        # gateway-colocated worker to pick up instead of being claimed and
        # failed outright.
        logger.info(
            "agent_response job kind NOT registered on this process (no live "
            "ChatManager) — background agent-response jobs will only be "
            "claimed by a gateway-colocated worker"
        )
