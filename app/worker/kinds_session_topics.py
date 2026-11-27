"""Assign and fit handlers for session-analysis clustering (design 2026-09-16).

Two handlers, one module, because they share every gate, every config read and
the same three-tier reasoning — splitting them would duplicate all of it.

Neither handler raises out to the runtime for an EXPECTED condition: the
feature being off, the extra being absent, or the corpus being too small are
all ``"skipped"`` results, matching ``app/worker/kinds_session_facets.py``.
Genuinely UNEXPECTED failures DO raise, on both handlers: ``run_assign``
raises when the embedder degrades at runtime (see ``EmbedderDegraded``), and
``run_fit`` re-raises whatever exception a fit attempt hit, after first
recording it as a ``failed`` run (FIX 2, Devin review PR #2746) — the worker
runtime (``app/worker/runtime.py``) only ever routes a RAISED handler to
``jobs_repo().fail()``; anything a handler merely RETURNS, including a dict
shaped like ``{"status": "failed"}``, is treated as a success and marked
``'done'`` regardless of its contents.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from app.instance_config import get_session_analysis_clustering_config, get_session_analysis_taxonomy_policy
from app.switches import switch_value
from src.ingest.embeddings import (
    BUILTIN_MODELS,
    embed_builtin_texts,
    builtin_available,
    embedding_extra_installed,
    builtin_model_name,
    serving_model_key,
    target_model_key,
    transition_enabled,
)
from src.repositories import (
    RequiresPostgresBackend,
    session_facet_embeddings_repo,
    session_facets_repo,
    session_topics_repo,
)
from src.session_analysis.facet_text import EMBEDDING_VERSION, compose_facet_text, text_sha256
from src.session_analysis.fit import (
    clustering_available,
    kmeans_fit,
    nearest_centroid,
    split_start_centres,
    warm_start_centres,
)
from src.session_analysis.topics import (
    MISC_TOPIC_ID,
    carry_topic_ids,
    choose_k,
    collapse_small_topics,
    summarize_topics,
)

logger = logging.getLogger(__name__)

#: FIXED, and shared with POST /api/admin/session-analysis/topics/refit.
#: The jobs table's partial unique index covers status IN ('queued','running'),
#: so one key means two overlapping assign ticks — or an operator clicking
#: "refit" during an automatic fit — dedup onto the SAME job row. That does
#: NOT prevent two concurrent KMeans runs by itself: the job queue is
#: at-least-once (a lease that expires while its handler is still running is
#: reclaimed and handed to a second worker, while the first keeps going — see
#: ``app/worker/runtime.py``), so the same job id can execute twice in
#: parallel. What stops two runs from both ending up 'active' is
#: ``SessionTopicsPgRepository.complete_run`` running at SERIALIZABLE
#: isolation with a retry, not this key.
FIT_IDEMPOTENCY_KEY = "session-topics-fit"
FIT_N_INIT = 10
EMBED_SLICE = 16
EMBED_SECONDS_PER_RUN = 300.0


class EmbedderDegraded(RuntimeError):
    """Raised by ``run_assign`` when ``embed_builtin_texts`` degrades at runtime.

    The message MUST begin with the exact marker ``"embedder_degraded:"`` —
    ``app/worker/runtime.py`` persists ``str(exc)`` into ``jobs.error`` on any
    handler exception (via ``JobsRepository.fail``), and that marker is the
    ONLY cross-process channel a reader in a different process (the api
    process rendering Task 9's page) has back to a fact that only ever
    happened inside a worker process. See ``last_degradation_from_jobs``.

    Raising here — rather than returning a ``"failed"`` dict, as every other
    expected condition in this module does — means the runtime marks THIS job
    failed and retries it (``session-topics-assign`` registers with
    ``retry_in_seconds=300``, per Task 8). That is intended: a degraded
    embedder is a real failure worth surfacing loudly, not a routine skip.
    """


#: Process-local record of an embedder that degraded at runtime. src/ingest/
#: embeddings.py flips its cached model to False permanently on ANY encode
#: failure AND on a model that will not load at all, so this state is sticky
#: until restart either way. Used ONLY as this worker's
#: own in-process short-circuit (see ``_gate``), so a tick after the first
#: degraded one reports "restart to recover" instead of misreading its own
#: past degradation as "the extra was never installed". It is NOT the
#: cross-process channel — a different process has a different copy of this
#: module and this global is always ``None`` there; that channel is
#: ``last_degradation_from_jobs`` below.
_DEGRADATION: dict[str, Any] | None = None


def degradation_state() -> dict[str, Any] | None:
    """This worker process's own degradation record, or ``None``.

    In-process only. A caller in a different process (e.g. the api process)
    must use :func:`last_degradation_from_jobs` instead — this always reads
    ``None`` there, regardless of what any worker has recorded.
    """
    return _DEGRADATION


def _record_degradation(reason: str, detail: str) -> None:
    global _DEGRADATION
    _DEGRADATION = {
        "reason": reason,
        "detail": detail[:500],
        "since": datetime.now(UTC).isoformat(),
    }


def last_degradation_from_jobs() -> dict[str, Any] | None:
    """Read the persisted degradation marker from the most recent assign job.

    The worker's in-process ``_DEGRADATION`` global cannot reach the api
    process, so ``jobs.error`` is the cross-process channel: the runtime
    persists a raising handler's message there (see ``EmbedderDegraded``),
    and ``jobs_repo().list()`` reads it back from anywhere. Returns ``None``
    on any lookup failure — this is an availability probe for a page, not a
    step that should ever be allowed to break one.
    """
    try:
        from src.repositories import jobs_repo

        recent = jobs_repo().list(kind="session-topics-assign", limit=1)
    except Exception:  # noqa: BLE001 - availability probe must never raise
        return None
    if not recent:
        return None
    row = recent[0]
    # FIX 4 (Devin review, PR #2746): `complete()` never clears `jobs.error`
    # on success — a job that failed once, was requeued (`fail(...,
    # retry_in_seconds=...)`, which also writes `error`), and then SUCCEEDED
    # on the retry still carries the stale marker from its earlier attempt.
    # A `done` row is not a live degradation signal; only a row CURRENTLY in
    # a failed state is, so a recovered retry stops reporting degradation
    # instead of waiting out the next hourly enqueue for a clean row to
    # finally push the stale marker out of view.
    # Reject only a job that SUCCEEDED. `JobsRepository.fail` requeues a
    # retryable job to 'queued' while KEEPING the error, so an `== "failed"`
    # test cleared the marker for the whole 5-minute retry window and the API
    # reported clustering healthy on a worker that was still degraded.
    if row.get("status") == "done":
        return None
    error = row.get("error") or ""
    if not error.startswith("embedder_degraded:"):
        return None
    return {"reason": "embedder_degraded", "detail": error, "at": row.get("finished_at")}


def _skip(reason: str) -> dict[str, Any]:
    return {"status": "skipped", "reason": reason}


def _gate(*, needs_embedder: bool) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """(config, skip_result) — exactly one is non-None, UNLESS this raises.

    ``needs_embedder`` is True for ``run_assign`` and False for ``run_fit``:
    the fit only reads ALREADY-stored vectors and needs scikit-learn, never
    the embedding model itself — gating it on ``builtin_available()`` would
    defeat the entire point of the tier split (the fit surviving a degraded
    embedder; see ``EmbedderDegraded``'s docstring).

    Two exceptions to "exactly one non-None", both raising
    ``EmbedderDegraded``: when this worker already recorded a degradation,
    and when the ``embeddings`` extra is installed but its model will not
    load (see that branch's own comment). The first: A skip here would complete the job cleanly
    (``jobs.error`` stays ``NULL``), and the next hourly enqueue creates a
    brand-new ``session-topics-assign`` row with no marker at all —
    ``last_degradation_from_jobs()`` (a different, api-process reader) orders
    by ``created_at DESC`` and would read that clean new row and report
    ``None``, i.e. HEALTHY, within one scheduler interval of a worker that is
    still permanently dead. Raising instead makes every tick fail and persist
    the marker afresh (``retry_in_seconds=300``, per Task 8), so the signal
    never goes stale before someone restarts the worker.
    """
    cfg = get_session_analysis_clustering_config()
    if cfg is None:
        return None, _skip("session-analysis clustering is not enabled")
    if needs_embedder and _DEGRADATION is not None:
        # Checked BEFORE the availability probe below, deliberately:
        # src/ingest/embeddings.py flips its cached model to False forever on
        # the first encode failure, so embedding_available() ALSO returns
        # False from here on — indistinguishable from "never installed"
        # unless this runs first. One fix is "restart the worker"; the other
        # is "rebuild the image" — conflating them sends an operator down the
        # wrong path.
        #
        # RAISE, not skip: see this function's docstring. A skip would let
        # the job complete "done" and erase the persisted marker within one
        # scheduler interval — the exact bug this branch exists to prevent.
        raise EmbedderDegraded(
            f"embedder_degraded: embedder degraded on this worker ({_DEGRADATION['detail']}); "
            "restart the worker to recover"
        )
    if needs_embedder and not builtin_available():
        if embedding_extra_installed():
            # THREE states, not two (Devin review PR #2746). `_load_model`
            # caches `_model = False` on a failed model CONSTRUCTION exactly
            # as it does on a missing import, so this branch used to report
            # an egress-restricted host that cannot fetch the weights as
            # "the extra is not installed" — and skip cleanly, forever. The
            # api process makes that worse rather than catching it: its own
            # `_model` is still None, so `embedding_capability()` falls
            # through to a package probe and answers True, and the page
            # reports the feature healthy while every tick silently does
            # nothing. Persist and raise, exactly as for an encode failure.
            detail = (
                f"the {builtin_model_name()} embedding model would not load on this worker "
                "(missing weights, or no egress to fetch them); fix the model cache or egress "
                "and restart the worker"
            )
            _record_degradation("embedder_unloadable", detail)
            logger.warning("session-topics: %s", detail)
            raise EmbedderDegraded(f"embedder_degraded: {detail}")
        return None, _skip("clustering requires the agnes[embeddings] extra (bge-small)")
    if not clustering_available():
        return None, _skip("clustering requires the agnes[embeddings] extra (scikit-learn)")
    return cfg, None


def run_assign(payload: dict[str, Any]) -> dict[str, Any]:
    """Embed new/changed facet text, assign it, and decide whether to refit."""
    cfg, skip = _gate(needs_embedder=True)
    if skip is not None:
        return skip
    assert cfg is not None  # narrows for mypy: _gate's contract is exactly-one-non-None

    try:
        facets = session_facets_repo()
        embeddings = session_facet_embeddings_repo()
        topics = session_topics_repo()
    except RequiresPostgresBackend as exc:
        return _skip(f"requires the Postgres app-state backend ({exc})")

    started = time.monotonic()
    embedded = _embed_pending(facets, embeddings, cfg)
    if embedded is None:
        assert _DEGRADATION is not None  # _embed_pending just set this before returning None
        raise EmbedderDegraded(f"embedder_degraded: {_DEGRADATION['detail']}")
    embedded_target = _embed_target(facets, embeddings, cfg, time.monotonic() - started)

    run = topics.active_run()
    # Retract the membership of anything `_embed_pending` just un-embedded —
    # and of anything a previous tick un-embedded but failed to finish
    # retracting. The sweep asks the assignment table which of ITS rows have
    # no embedding, so it is idempotent and self-healing rather than a
    # one-shot handoff; it is scoped to this run so superseded snapshots keep
    # their history (Devin review PR #2746). Unconditional on `refit_reason`:
    # a conversation with no embedding at all holds no valid membership in
    # any vector space, compatible or not.
    retracted = topics.delete_orphaned_assignments(run["id"]) if run is not None else 0
    refit_reason = _refit_reason(run, topics, cfg)
    assigned = 0
    # Suppress assignment ONLY when the stored centroids are in a vector
    # space the newly-embedded rows are no longer part of. Every other refit
    # reason still has an active run that is the best available answer —
    # suppressing assignment for those too would let a corpus growing behind
    # a stuck refit (e.g. an operator raised min_conversations above the
    # embedded corpus) go silently unassigned forever: `drift_for` counts
    # only rows that already HAVE an assignment, and `pending_count` counts
    # only rows with no embedding at all, so neither number would ever show
    # the stall.
    if run is not None and refit_reason not in _STALE_SPACE_REASONS:
        assigned = _assign_pending(topics, run)

    if refit_reason is not None:
        _enqueue_fit(refit_reason)

    return {
        "status": "ok",
        "reason": None,
        "embedded": embedded,
        "embedded_target": embedded_target,
        "assigned": assigned,
        "retracted": retracted,
        "refit_enqueued": refit_reason,
    }


def _embed_pending(
    facets: Any,
    embeddings: Any,
    cfg: dict[str, Any],
    model_key: str | None = None,
    seconds: float | None = None,
) -> int | None:
    """Embed every facet row that is missing, text-changed, version-, or model-stale.

    FOUR clauses in the cache-identity comparison, all load-bearing. Dropping
    the version clause is a silent failure: ``text_sha256`` does not move
    when only ``EMBEDDING_VERSION`` does, so those rows would stay embedded
    under the old model and the next fit would blend two vector spaces in one
    run. Dropping the MODEL clause (FIX 1, Devin review PR #2746) is the same
    failure through a different door: ``AGNES_EMBED_MODEL``
    (``src/ingest/embeddings.py``) lets an operator switch models WITHOUT
    touching ``EMBEDDING_VERSION`` at all, so a two-clause comparison would
    keep reading old-model rows as cache hits forever — valid floats,
    incomparable semantics, no error.

    Also deletes any embedding belonging to a row that used to have one but
    now composes to no text at all (FIX 6, same review): a re-extraction that
    wipes ``task_label``/``task_summary`` must retract the stale vector, not
    just skip re-embedding it — otherwise it keeps being loaded into every
    future fit under a corpus row that no longer has any text behind it.
    The topic membership that vector earned is retracted too, but by
    ``run_assign`` rather than here, and derived from the assignment table
    instead of from this key list — see
    ``SessionTopicsPgRepository.delete_orphaned_assignments``.
    """
    model = BUILTIN_MODELS[model_key][0] if model_key else builtin_model_name()
    states = embeddings.get_states(model)
    stored_keys: dict | None = None
    pending: list[tuple[tuple[str, str], str, str]] = []
    orphaned: list[tuple[str, str]] = []

    # Materialize BEFORE capping: `iter_text_facets()` is a generator backed
    # by an open connection (a `with self._engine.connect()` inside it), and
    # `break`-ing out of the loop below early would abandon that generator
    # mid-iteration instead of letting its `with` block close the connection
    # deterministically. `list(...)` fully drains it up front so the
    # connection is closed before any embedding work (up to
    # `max_embed_per_run` model encodes plus the upsert) even starts.
    for row in list(facets.iter_text_facets()):
        key = (row["source"], row["thread_id"])
        text = None if row.get("is_probe") else compose_facet_text(row.get("task_label"), row.get("task_summary"))
        if text is None:
            if stored_keys is None:
                stored_keys = embeddings.get_states()
            if key in stored_keys:
                orphaned.append(key)
            continue  # extraction produced nothing to cluster on
        sha = text_sha256(text)
        stored = states.get(key)
        if stored is not None and stored == (sha, EMBEDDING_VERSION, model):
            continue
        pending.append((key, text, sha))
        if len(pending) >= cfg["max_embed_per_run"]:
            break

    if orphaned:
        embeddings.delete_many(orphaned)
        # Their topic membership goes too, but NOT from here — `run_assign`
        # sweeps it run-scoped, from the assignment side. See
        # `delete_orphaned_assignments`: doing it here, from this key list,
        # made the cleanup one-shot, and a crash between the two commits
        # stranded the assignment for good.

    if not pending:
        return 0

    vectors: list[list[float]] = []
    embed = embed_builtin_texts if model_key is None else partial(embed_builtin_texts, model_key=model_key)
    deadline = time.monotonic() + (EMBED_SECONDS_PER_RUN if seconds is None else seconds)
    for start in range(0, len(pending), EMBED_SLICE):
        slice_started = time.monotonic()
        part = embed([text for _, text, _ in pending[start : start + EMBED_SLICE]])
        if part is None:
            if vectors:
                break
            if model_key is not None:
                logger.warning("session-topics: the target embedding model did not answer; serving model unaffected")
                return 0
            _record_degradation("embedder_degraded", "embed_builtin_texts returned None")
            logger.warning("session-topics: embedder degraded on this worker; restart to recover")
            return None
        vectors.extend(part)
        now = time.monotonic()
        if now + (now - slice_started) >= deadline:
            break
    pending = pending[: len(vectors)]

    now = datetime.now(UTC)
    embeddings.upsert_many(
        [
            {
                "source": key[0],
                "thread_id": key[1],
                "text_sha256": sha,
                "embedding_version": EMBEDDING_VERSION,
                "embedding_model": model,
                "embedding": vector,
                "embedded_at": now,
            }
            for (key, _, sha), vector in zip(pending, vectors, strict=True)
        ],
        keep_other_models=transition_enabled(),
    )
    return len(pending)


def _embed_target(facets: Any, embeddings: Any, cfg: dict[str, Any], used_seconds: float) -> int:
    if not transition_enabled():
        return 0
    target = target_model_key()
    if target == serving_model_key():
        embeddings.delete_other_models([builtin_model_name()])
        return 0
    seconds = EMBED_SECONDS_PER_RUN - used_seconds
    if seconds <= 0:
        return 0
    return _embed_pending(facets, embeddings, cfg, target, seconds) or 0


def _assign_pending(topics: Any, run: dict[str, Any]) -> int:
    """Place every row whose embedding is newer than its assignment."""
    # Captured BEFORE the reads below, for the reason `run_fit` captures its
    # own `now` before `load_for_version` — the same invariant, on the
    # incremental path, which this function was missing (Devin review PR
    # #2746). A concurrent re-embed between reading a vector here and
    # stamping its assignment would otherwise write an `assigned_at` LATER
    # than the fresh `embedded_at`, and `rows_needing_assignment`'s
    # `assigned_at < embedded_at` repair predicate reads a later stamp as
    # "already caught up" — so the row keeps the topic its OLD vector earned,
    # permanently. Capturing first can only make the stamp look earlier than
    # a concurrent write, never later, so the predicate stays sound.
    #
    # The scheduler enqueues `session-topics-assign` under a fixed
    # idempotency key, so two ticks cannot normally overlap — but a lease
    # that expires mid-run (this job embeds up to `max_embed_per_run` texts)
    # lets a second worker claim a requeued copy while the first is still
    # going, and correctness here should not rest on that not happening.
    now = datetime.now(UTC)

    existing = topics.topics_for(run["id"])
    centroids = [t["centroid"] for t in existing]
    topic_ids = [t["topic_id"] for t in existing]
    if not centroids:
        return 0

    pending = topics.rows_needing_assignment(run["id"], EMBEDDING_VERSION, run["embedding_model"])
    if not pending:
        return 0

    rows = []
    for row in pending:
        index, distance = nearest_centroid(row["embedding"], centroids)
        rows.append(
            {
                "source": row["source"],
                "thread_id": row["thread_id"],
                "topic_id": topic_ids[index],
                "distance": distance,
                "assigned_by": "nearest_centroid",
                "assigned_at": now,
            }
        )
    return topics.assign_many(run["id"], rows)


def _refit_reason(run: dict[str, Any] | None, topics: Any, cfg: dict[str, Any]) -> str | None:
    """Why a refit is due, or None. Order matters: cheapest, hardest first."""
    if run is None:
        return "no_active_run"
    if run.get("embedding_version") != EMBEDDING_VERSION:
        # The stored centroids are points in the OLD vector space. Assigning
        # against them is meaningless, not merely imprecise.
        return "embedding_version_changed"
    if _embedding_model_changed(run):
        return "embedding_model_changed"
    completed = run.get("completed_at")
    if completed is not None:
        age = datetime.now(UTC) - completed
        if age > timedelta(days=cfg["refit_interval_days"]):
            return "run_is_stale"
    if _cold_refit_due(topics, cfg):
        return "cold_refit_due"
    drift = topics.drift_for(run["id"])
    if drift["total"] and drift["incremental"] / drift["total"] > cfg["refit_drift_threshold"]:
        return "drift_threshold_exceeded"
    return None


_STALE_SPACE_REASONS = frozenset({"embedding_version_changed", "embedding_model_changed"})


def _embedding_model_changed(run: dict[str, Any]) -> bool:
    return run.get("embedding_model") is not None and run["embedding_model"] != builtin_model_name()


def _cold_refit_due(topics: Any, cfg: dict[str, Any]) -> bool:
    last_cold = topics.last_cold_completed_at()
    return last_cold is None or datetime.now(UTC) - last_cold > timedelta(days=cfg["cold_refit_interval_days"])


def _fit_mode(payload: dict[str, Any], run: dict[str, Any] | None, topics: Any, cfg: dict[str, Any]) -> str:
    if payload.get("mode") == "cold" or run is None:
        return "cold"
    if run.get("embedding_version") != EMBEDDING_VERSION or _embedding_model_changed(run):
        return "cold"
    if _cold_refit_due(topics, cfg):
        return "cold"
    return "warm"


def _previous_topics_by_live_size(topics: Any, run_id: str) -> list[dict[str, Any]]:
    live = {topic_id: sum(by_source.values()) for topic_id, by_source in topics.topic_source_breakdown(run_id).items()}
    previous = [t for t in topics.topics_for(run_id) if not t["is_misc"]]
    return sorted(previous, key=lambda t: (-live.get(t["topic_id"], 0), t["topic_id"]))


def _enqueue_fit(reason: str) -> None:
    """Best-effort enqueue under the FIXED key; log and swallow on failure.

    Mirrors ``_maybe_enqueue_distribution_mirror`` in ``app/worker/kinds.py``.
    """
    try:
        from src.repositories import jobs_repo

        jobs_repo().enqueue("session-topics-fit", {"reason": reason}, idempotency_key=FIT_IDEMPOTENCY_KEY)
    except Exception as exc:  # noqa: BLE001 - never fail the assign tick over this
        logger.warning("session-topics: could not enqueue fit (%s): %s", reason, exc)


def run_fit(payload: dict[str, Any]) -> dict[str, Any]:
    """One whole-corpus KMeans fit, landing as a new active run.

    Gated on ``clustering_available()`` only — never on ``embedding_
    available()``. The fit reads vectors already stored by ``run_assign``
    and never calls the embedder itself, so it must keep working on a
    process whose embedder has degraded; see ``_gate``'s docstring.
    """
    cfg, skip = _gate(needs_embedder=False)
    if skip is not None:
        return skip
    assert cfg is not None  # narrows for mypy: _gate's contract is exactly-one-non-None

    try:
        embeddings = session_facet_embeddings_repo()
        topics = session_topics_repo()
    except RequiresPostgresBackend as exc:
        return _skip(f"requires the Postgres app-state backend ({exc})")

    # Captured BEFORE load_for_version, and reused below for every
    # assignment row's `assigned_at` (FIX 3, Devin review PR #2746): a
    # concurrent assign job can re-embed a row between this fit reading its
    # (about-to-be-stale) vector and this fit finishing. If `now` were
    # captured AFTER the read instead, the assignment computed from that
    # STALE vector could be stamped LATER than the fresh `embedded_at` the
    # concurrent re-embed just wrote — permanently defeating
    # `rows_needing_assignment`'s `assigned_at < embedded_at` repair
    # predicate, since a later `assigned_at` reads as "already caught up".
    # Capturing `now` first can only make it look EARLIER than any
    # concurrent re-embed, never later, so the repair predicate stays sound.
    now = datetime.now(UTC)
    rows = embeddings.load_for_version(EMBEDDING_VERSION, builtin_model_name())
    if len(rows) < cfg["min_conversations"]:
        return _skip(f"not enough analysed conversations to cluster ({len(rows)} < {cfg['min_conversations']})")

    active = topics.active_run()
    previous = _previous_topics_by_live_size(topics, active["id"]) if active is not None else []
    fit_mode = _fit_mode(payload, active, topics, cfg) if previous else "cold"

    run_id = str(uuid.uuid4())
    topics.start_run(
        run_id,
        created_at=now,
        random_seed=cfg["random_seed"],
        n_init=FIT_N_INIT if fit_mode == "cold" else 1,
        embedding_model=builtin_model_name(),
        embedding_version=EMBEDDING_VERSION,
        fit_mode=fit_mode,
    )

    try:
        keys = [(r["source"], r["thread_id"]) for r in rows]
        vectors = [r["embedding"] for r in rows]
        k = choose_k(
            len(vectors),
            target_topic_size=cfg["target_topic_size"],
            max_topics=cfg["max_topics"],
        )
        if fit_mode == "warm":
            seed_centres = split_start_centres if switch_value("session_topic_name_fit_check") else warm_start_centres
            init = seed_centres([t["centroid"] for t in previous], vectors, k)
            result = kmeans_fit(vectors, k, seed=cfg["random_seed"], init=init)
            topic_ids = carry_topic_ids(
                result.labels,
                [t["topic_id"] for t in previous],
                min_topic_size=cfg["min_topic_size"],
            )
        else:
            result = kmeans_fit(vectors, k, seed=cfg["random_seed"], n_init=FIT_N_INIT)
            topic_ids = collapse_small_topics(result.labels, min_topic_size=cfg["min_topic_size"])
        summaries = summarize_topics(topic_ids, result.distances, keys)

        labels_by_key = dict(zip(keys, zip(topic_ids, result.distances, strict=True), strict=True))
        centroid_by_topic = _centroids_for(topic_ids, result.labels, vectors, result.centroids)
        provisional = _provisional_names(summaries)

        topic_rows = [
            {
                "topic_id": s.topic_id,
                "size": s.size,
                "centroid": centroid_by_topic[s.topic_id],
                "mean_distance": s.mean_distance,
                "medoid_source": s.medoid_key[0],
                "medoid_thread_id": s.medoid_key[1],
                "provisional_name": provisional[s.topic_id],
                "is_misc": s.is_misc,
            }
            for s in summaries
        ]
        assignment_rows = [
            {
                "source": key[0],
                "thread_id": key[1],
                "topic_id": topic_id,
                "distance": distance,
                "assigned_by": "fit",
                "assigned_at": now,
            }
            for key, (topic_id, distance) in labels_by_key.items()
        ]
        mean_distance = sum(result.distances) / len(result.distances)

        # Status flips LAST, immediately before the job completes: completing
        # the job first would release the idempotency key while the domain
        # still reads "no active run", so the next assign tick would enqueue a
        # second fit.
        topics.complete_run(
            run_id,
            topics=topic_rows,
            assignments=assignment_rows,
            k=k,
            n_conversations=len(vectors),
            mean_distance=mean_distance,
            completed_at=datetime.now(UTC),
            match_policy=get_session_analysis_taxonomy_policy(),
            seed_run_id=active["id"] if fit_mode == "warm" and active is not None else None,
        )
    except Exception as exc:
        # FIX 2 (Devin review, PR #2746): the domain state is written FIRST
        # (fail_run, so session_topic_runs correctly shows this run as
        # 'failed' regardless of what happens next), then the exception is
        # RE-RAISED rather than swallowed into a `{"status": "failed"}`
        # return value. `app/worker/runtime.py`'s `_run_one` calls
        # `jobs_repo().complete()` for ANY handler that returns normally —
        # it never inspects the returned dict's contents — so a returned
        # "failed" status previously still left the QUEUE row 'done' with
        # `jobs.error` NULL, and `dispatch_job`'s own audit row (`job.run`)
        # recorded `outcome: "success"`. Re-raising routes this job through
        # `_run_one`'s exception branch instead, which calls `jobs_repo().
        # fail()` — a real 'failed' queue row, a non-null `jobs.error`, and
        # an `outcome: "error"` audit row. `session-topics-fit` registers
        # with `retry_in_seconds=None` (the next assign tick re-enqueues a
        # fit anyway, since there is still no valid active run), so this
        # finalizes immediately rather than triggering a retry storm.
        logger.exception("session-topics: fit %s failed", run_id)
        topics.fail_run(run_id, error=str(exc), completed_at=datetime.now(UTC))
        raise

    from app.worker.kinds_session_taxonomy import enqueue_naming

    enqueue_naming(run_id)
    return {"status": "ok", "reason": None, "run_id": run_id, "k": k, "n": len(vectors), "fit_mode": fit_mode}


def _centroids_for(
    topic_ids: list[int],
    original_labels: list[int],
    vectors: list[list[float]],
    kmeans_centroids: list[list[float]],
) -> dict[int, list[float]]:
    """Centroid per POST-COLLAPSE topic id.

    The miscellaneous bucket has no KMeans centroid of its own — it is the
    union of several slivers that started under DIFFERENT original labels —
    so it alone gets the mean of its members, which is what nearest-centroid
    assignment needs in order to treat it like any other topic.
    """
    import numpy as np

    by_topic: dict[int, list[int]] = {}
    label_by_topic: dict[int, int] = {}
    for index, (topic_id, original_label) in enumerate(zip(topic_ids, original_labels, strict=True)):
        by_topic.setdefault(topic_id, []).append(index)
        label_by_topic.setdefault(topic_id, original_label)

    matrix = np.asarray(vectors, dtype=np.float32)
    centroids: dict[int, list[float]] = {}
    for topic_id, indexes in by_topic.items():
        if topic_id == MISC_TOPIC_ID:
            centroids[topic_id] = [float(x) for x in matrix[indexes].mean(axis=0)]
        else:
            centroids[topic_id] = [float(x) for x in kmeans_centroids[label_by_topic[topic_id]]]
    return centroids


def _provisional_names(summaries: list[Any]) -> dict[int, str | None]:
    """The medoid conversation's task_label, per topic.

    Zero LLM cost, and enough to make a topic actionable before the naming
    increment: "Debug a failing snapshot fetch (+212 similar)" reads as a
    finding where "Cluster 47 (213)" does not.
    """
    facets = session_facets_repo()
    names: dict[int, str | None] = {}
    for s in summaries:
        if s.is_misc:
            names[s.topic_id] = "Miscellaneous"
            continue
        row = facets.get(s.medoid_key[0], s.medoid_key[1])
        names[s.topic_id] = (row or {}).get("task_label")
    return names


__all__ = [
    "FIT_IDEMPOTENCY_KEY",
    "EmbedderDegraded",
    "degradation_state",
    "last_degradation_from_jobs",
    "run_assign",
    "run_fit",
]
