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

logger = logging.getLogger(__name__)

__all__ = ["RemoteAttachGate", "registered_remote_sources"]


def registered_remote_sources() -> set[str] | None:
    """``source_type``s with at least one registered ``query_mode='remote'`` row.

    Returns ``None`` — distinct from an empty set — when ``table_registry``
    could not be read at all, so callers can tell "nothing is registered" apart
    from "we do not know".

    ``source_type`` is the extract directory name under
    ``{DATA_DIR}/extracts``: every connector writes its extract to
    ``extracts/<source_type>/``, one directory per connector (see
    ``app/api/sync.py``'s ``bq_output_dir`` / ``sf_output_dir`` constants and
    :func:`src.ducklake_session._remote_registry_rows_by_source`, which groups
    the same rows the same way).
    """
    from src.repositories import table_registry_repo

    try:
        rows = table_registry_repo().list_all()
    except Exception as exc:  # noqa: BLE001 - the caller decides what an unknown registry means
        logger.warning("remote-attach gate: could not read table_registry (%s)", exc)
        return None

    sources: set[str] = set()
    for row in rows:
        if (row.get("query_mode") or "") != "remote":
            continue
        source_type = str(row.get("source_type") or "")
        if source_type:
            sources.add(source_type)
    return sources


class RemoteAttachGate:
    """One registry read, reused across every extract directory of one pass.

    Construct one per rebuild / per connection open / per prewarm and ask it
    about each source; it reads the registry at most once and warns at most
    once per source, so an orphan that survives on disk produces one clear log
    line per pass instead of one per row.
    """

    def __init__(self, *, context: str, deny_when_registry_unreadable: bool = True) -> None:
        self._context = context
        self._deny_when_unreadable = deny_when_registry_unreadable
        self._sources: set[str] | None = None
        self._loaded = False
        self._warned: set[str] = set()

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
        if not self._loaded:
            self._sources = registered_remote_sources()
            self._loaded = True
        return self._sources is not None

    def allows(self, source_name: str) -> bool:
        """True iff *source_name* still has a registered remote table.

        Logs once per source when it does not, naming the orphan directory so
        an operator can remove it (or let ``DELETE /api/admin/registry/{id}``
        do it — see ``app/api/admin.py::unregister_table``).
        """
        if not self._loaded:
            self._sources = registered_remote_sources()
            self._loaded = True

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
