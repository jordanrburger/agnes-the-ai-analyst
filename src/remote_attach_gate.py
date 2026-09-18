"""``table_registry`` decides which extract sources may replay ``_remote_attach``.

An extract's ``_remote_attach`` row is a standing instruction to log into an
external warehouse with a stored credential. Until issue #2587 the rebuild
path, the legacy read-only query path and the startup extension prewarm all
obeyed that instruction on the strength of the *file* alone: they walked
``{DATA_DIR}/extracts/*/extract.duckdb`` and replayed whatever they found.

That is the wrong source of truth. An admin who unregisters every table of a
source and clears its ``data_source.<source>`` connection has disconnected it;
the extract directory is derived state that nothing cleans up. The observed
consequence on a real instance: weeks after "disconnecting" in the UI, every
``rebuild()`` and every app start still authenticated to the customer's
Snowflake account and ran ``information_schema`` discovery — visible in their
query history, billed as warehouse wake-ups.

So the rule this module enforces, already the rule on the DuckLake read plane
(:func:`src.ducklake_session._remote_registry_rows_by_source`): **the registry
is the source of truth for which sources need a remote attach, and files are
derived.** A ``_remote_attach`` row whose ``source_type`` has no registered
``query_mode='remote'`` table is an orphan and is not replayed.

Two deliberate asymmetries:

* **Fail closed when the registry cannot be read.** A gate that cannot prove a
  source is still registered must not send its credential anywhere. The cost
  of a false negative is a remote query that fails until the registry is
  readable again; the cost of a false positive is the egress this module
  exists to stop.
* **…except for a gate that arms no credential.** The startup prewarm only
  ``INSTALL``s a community extension — a local filesystem side effect with no
  network peer of the customer's. There, an unreadable registry falls back to
  the old permissive behaviour (``deny_when_registry_unreadable=False``), so a
  registry blip at boot cannot leave every remote row answering
  ``Catalog "<alias>" does not exist`` for the life of the process.

The registry read is **lazy** — it happens on the first :meth:`RemoteAttachGate.allows`
call, not at construction. An instance with no ``_remote_attach`` anywhere (the
overwhelming majority) therefore pays nothing, which is what keeps this usable
on :func:`src.db._reattach_remote_extensions`'s per-request path.
"""

from __future__ import annotations

import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

__all__ = [
    "RemoteAttachGate",
    "invalidate_registry_cache",
    "registered_remote_tables",
    "revalidate_seconds",
]

_cache_lock = threading.Lock()
_cached_tables: set[tuple[str, str]] | None = None
_cached_at: float = 0.0
#: Bumped by every :func:`invalidate_registry_cache`. A reader captures it
#: before it reads the registry and publishes its result only if it is
#: unchanged, so a read that started before a write cannot install its
#: pre-write rows as a fresh cache entry afterwards — which would hold the
#: stale answer for a whole TTL, denying a table that was just registered or,
#: worse, still allowing one that was just revoked.
_generation: int = 0


def revalidate_seconds() -> float:
    """How long a cached registry view may be reused on the query path.

    ``AGNES_REMOTE_ATTACH_REVALIDATE_SECONDS`` (default 30). It is the upper
    bound on how long a source that has just been disconnected can still be
    reached from a process that is not the one that disconnected it — set it
    to ``0`` to revalidate on every query, at the cost of a registry round
    trip per request.
    """
    try:
        return max(0.0, float(os.environ.get("AGNES_REMOTE_ATTACH_REVALIDATE_SECONDS", "30")))
    except ValueError:
        return 30.0


def invalidate_registry_cache() -> None:
    """Drop the cached registry view so the next gate reads it fresh.

    Called by every ``table_registry`` writer in this process
    (``TableRegistryRepository.register`` / ``unregister`` and friends, on both
    backends), so a write takes effect immediately here rather than waiting out
    :func:`revalidate_seconds`. Other processes still wait out the TTL; there is
    no cross-process invalidation bus for this yet.
    """
    global _cached_tables, _cached_at, _generation
    with _cache_lock:
        _cached_tables = None
        _cached_at = 0.0
        _generation += 1


def registered_remote_tables(max_age_seconds: float = 0.0) -> set[tuple[str, str]] | None:
    """``(source_type, name)`` of every registered ``query_mode='remote'`` row.

    Returns ``None`` — distinct from an empty set — when ``table_registry``
    could not be read at all, so callers can tell "nothing is registered" apart
    from "we do not know".

    ``max_age_seconds`` > 0 allows reusing a process-wide cached view that
    recent. The query path passes it (see :func:`revalidate_seconds`) because
    it runs per request; the rebuild, the pre-scan and the prewarm pass ``0``
    and always read fresh, so registering a table still takes effect on the
    very next rebuild. A failed read is never cached.

    A result is published only if no :func:`invalidate_registry_cache` happened
    while it was being read. Without that check a reader that had already
    fetched the pre-write rows could install them as a fresh entry *after* the
    write invalidated the cache, freezing the stale answer for a whole TTL —
    denying a just-registered table, or still allowing a just-revoked one. The
    racing caller is still handed the rows it actually read; it is only the
    caching of them that is skipped.

    ``source_type`` is the extract directory name under
    ``{DATA_DIR}/extracts``: every connector writes its extract to
    ``extracts/<source_type>/``, one directory per connector (see
    ``app/api/sync.py``'s ``bq_output_dir`` / ``sf_output_dir`` constants and
    :func:`src.ducklake_session._remote_registry_rows_by_source`, which groups
    the same rows the same way).

    ``name`` is what the connectors put in ``_meta.table_name``: each builds
    its extract from the registry rows themselves (``init_extract(…,
    table_configs=rows)`` with ``name=row["name"]``), so the two are the same
    string by construction for every connector that emits a remote row.
    """
    global _cached_tables, _cached_at
    from src.repositories import table_registry_repo

    with _cache_lock:
        if max_age_seconds > 0 and _cached_tables is not None and (time.monotonic() - _cached_at) <= max_age_seconds:
            return set(_cached_tables)
        generation_at_read = _generation

    try:
        rows = table_registry_repo().list_all()
    except Exception as exc:  # noqa: BLE001 - the caller decides what an unknown registry means
        logger.warning("remote-attach gate: could not read table_registry (%s)", exc)
        return None

    tables: set[tuple[str, str]] = set()
    for row in rows:
        if (row.get("query_mode") or "") != "remote":
            continue
        source_type = str(row.get("source_type") or "")
        name = str(row.get("name") or "")
        if source_type and name:
            tables.add((source_type, name))

    with _cache_lock:
        if _generation == generation_at_read:
            _cached_tables = set(tables)
            _cached_at = time.monotonic()
        else:
            logger.debug(
                "remote-attach gate: a registry write landed while this view was being read — "
                "handing it to this caller but not caching it"
            )
    return tables


class RemoteAttachGate:
    """One registry read, reused across every extract directory of one pass.

    Construct one per rebuild / per connection open / per prewarm and ask it
    about each source; it reads the registry at most once and warns at most
    once per source, so an orphan that survives on disk produces one clear log
    line per pass instead of one per row.
    """

    def __init__(
        self,
        *,
        context: str,
        deny_when_registry_unreadable: bool = True,
        max_age_seconds: float = 0.0,
    ) -> None:
        self._context = context
        self._deny_when_unreadable = deny_when_registry_unreadable
        self._max_age_seconds = max_age_seconds
        self._tables: set[tuple[str, str]] | None = None
        self._sources: set[str] | None = None
        self._loaded = False
        self._warned: set[str] = set()

    def _load(self) -> None:
        if self._loaded:
            return
        self._tables = registered_remote_tables(self._max_age_seconds)
        self._sources = None if self._tables is None else {source for source, _ in self._tables}
        self._loaded = True

    def registry_known(self) -> bool:
        """Whether the registry read succeeded (forcing it if it has not run).

        Callers that must distinguish "the registry says this source has
        nothing remote" from "the registry could not be read" use this
        alongside :meth:`allows`. Both are refusals, but they call for
        opposite handling wherever the refusal would *release* state rather
        than withhold it — dropping a view-ownership claim on a transient
        registry failure would let another source steal the name (see
        :meth:`src.orchestrator.SyncOrchestrator._scan_meta_pairs`).
        """
        self._load()
        return self._tables is not None

    def allows(self, source_name: str) -> bool:
        """True iff *source_name* still has a registered remote table.

        Logs once per source when it does not, naming the orphan directory so
        an operator can remove it (or let ``DELETE /api/admin/registry/{id}``
        do it — see ``app/api/admin.py::unregister_table``).
        """
        self._load()

        if self._sources is None:
            if not self._deny_when_unreadable:
                return True
            if source_name not in self._warned:
                self._warned.add(source_name)
                logger.warning(
                    "%s: refusing to replay _remote_attach for extracts/%s — table_registry "
                    "is unreadable and this path would send a stored credential to an "
                    "external host. Remote queries against %s will fail until the registry "
                    "is readable again.",
                    self._context,
                    source_name,
                    source_name,
                )
            return False

        if source_name in self._sources:
            return True

        if source_name not in self._warned:
            self._warned.add(source_name)
            logger.warning(
                "%s: extracts/%s declares remote content but no table_registry row for "
                "source_type=%r has query_mode='remote' — refusing its remote attach and "
                "its remote views. This extract directory is an orphan left by "
                "unregistering the source's tables; delete extracts/%s (and any vault "
                "secret it names) to stop it re-appearing.",
                self._context,
                source_name,
                source_name,
                source_name,
            )
        return False

    def allows_table(self, source_name: str, table_name: str) -> bool:
        """True iff *table_name* is still a registered remote table of *source_name*.

        The finer grain :meth:`allows` cannot express. ``allows`` answers
        "should this source be ATTACHed", which is per-source because the
        ATTACH is; this answers "should this `_meta` row still produce a
        master view, a sync_state row and an ownership claim", which is per
        table.

        They come apart whenever a source is *partially* unregistered: drop
        one of two Snowflake remote tables and ``allows("snowflake")`` stays
        true for the survivor, while the dropped table's `_meta` row and inner
        view sit in the extract until something rebuilds it — and nothing
        does, since ``unregister_table`` only schedules a BigQuery rebuild
        (Devin review on PR #2600). Gating per row makes the rebuild correct
        on its own rather than depending on a connector having re-run.

        Warnings stay at :meth:`allows`'s source granularity: a whole orphaned
        directory is worth one line per pass, one row of it is not, so the
        caller logs those at info.
        """
        self._load()
        if self._tables is None:
            return not self._deny_when_unreadable
        return (source_name, table_name) in self._tables
