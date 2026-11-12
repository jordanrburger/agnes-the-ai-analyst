"""Canonical key resolution for ``sync_state.table_id`` (remediation B1).

Before this module existed, every ``sync_state`` writer keyed rows by the
table's raw name (``_meta.table_name`` for connector syncs, ``table_registry.
name`` for the materialized pass) while several admin-facing readers joined
``sync_state`` against ``table_registry`` on the ``id`` column instead. The
two agree only when a table's registry id happens to equal its display name
(the common case — a name already shaped like ``lower_snake_case``); a table
registered as ``"Web Sessions"`` (id ``web_sessions``) showed healthy sync
status on one admin surface and "never synced" on another, from the exact
same underlying data.

``resolve_sync_state_key`` is the single place a writer decides what to
persist in ``sync_state.table_id`` / ``sync_history.table_id``: the matching
``table_registry.id`` when the name resolves to a registered row, otherwise
the name unchanged (an unregistered or since-renamed table still gets a
sync_state row rather than losing its bookkeeping) — logged, since that row
will not agree with an id-keyed reader until the registry catches up.

The parquet artifact on disk is a SEPARATE, unrelated convention — the
extractor / materialize pass names files after the table's registry `name`,
not its `id` — so a reader that needs the actual bytes (the manifest builder,
the distribution mirror job) must resolve the registry row itself and use its
`name` field for the filename, never `sync_state.table_id` directly. This
module intentionally does not touch that; see `app/api/sync.py::_build_
manifest_for_user` and `app/worker/kinds.py::_run_distribution_mirror` for
the read-side half.

Provenance (#2606)
------------------

The persisted value alone does not say WHICH branch produced it, and the two
meanings collide: a row keyed ``sales`` is either the id-keyed row of a
registry table ``id='sales', name='Sales Report'`` or the name-fallback row
of an unregistered table literally named ``sales``. An id-first reader
resolves the second as the first, so the manifest advertises `Sales Report`
carrying the orphan's hash and a parquet stem that does not exist.

``sync_state.key_kind`` records the branch the writer took — ``'id'`` or
``'name'`` — so no reader has to guess. ``'unknown'`` is the legacy value: a
row written before the column existed, and every row on the frozen DuckDB
app-state backend, where the column does not exist at all (it is
Postgres-only, per ``docs/migrations.md`` -> "Extending an EXISTING (frozen
pre-A3) pair"). An ``'unknown'`` row keeps the historical
id-first/name-second resolution, so nothing changes for it until its next
sync rewrites it authoritatively.

Every read-side resolution of a ``sync_state`` row against ``table_registry``
goes through :func:`registry_row_for_sync_state_row` — the only place that
policy lives.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Optional

logger = logging.getLogger(__name__)


#: ``sync_state.key_kind`` — the row's key IS a ``table_registry.id``.
KEY_KIND_ID = "id"
#: ``sync_state.key_kind`` — the row's key is a bare table NAME (the
#: name-fallback branch: no registry row carried that name at write time).
KEY_KIND_NAME = "name"
#: ``sync_state.key_kind`` — provenance not recorded. A row written before
#: the column existed, or any row on the frozen DuckDB app-state backend,
#: which does not have the column. Readers fall back to the historical
#: id-first/name-second resolution for these.
KEY_KIND_UNKNOWN = "unknown"


def resolve_sync_state_key_and_kind(name: str, registry_row: Optional[dict[str, Any]]) -> tuple[str, str]:
    """Pure resolver: given a table's name and its (possibly ``None``,
    already-looked-up) ``table_registry`` row, return the ``(value, key_kind)``
    a writer should persist as ``sync_state.table_id`` +
    ``sync_state.key_kind``.

    Split out from :func:`resolve_sync_state_key` for callers that already
    hold the registry row (avoids a redundant lookup) — e.g. the
    materialized-sync loop iterates ``table_registry_repo().list_all()``
    directly, and the filesystem-fallback publish path already fetches the
    row to decide whether the table is materialized.

    The ``key_kind`` half is the provenance the row could not carry before
    #2606 — see this module's docstring. It is a pure function of WHICH
    branch ran here, which is exactly why no later reader can recompute it
    from the stored value: both branches can produce the same string.
    """
    if registry_row and registry_row.get("id"):
        return registry_row["id"], KEY_KIND_ID
    logger.warning(
        "sync_state: no table_registry row named %r; writing sync_state.table_id "
        "under the name instead of the registry id (legacy fallback — this row "
        "will not agree with an id-keyed reader until it is registered)",
        name,
    )
    return name, KEY_KIND_NAME


def resolve_sync_state_key_for_row(name: str, registry_row: Optional[dict[str, Any]]) -> str:
    """The key half of :func:`resolve_sync_state_key_and_kind`, for callers
    that need only the value — a reader doing a keyed lookup (the scheduler's
    ``get_last_sync``, the access-policy mapping probe), where the row being
    looked up already dictates the branch."""
    return resolve_sync_state_key_and_kind(name, registry_row)[0]


def registry_row_for_sync_state_row(
    state: dict[str, Any],
    registry_by_id: dict[str, dict[str, Any]],
    registry_by_name: dict[str, dict[str, Any]],
) -> Optional[dict[str, Any]]:
    """The single read-side resolution of one ``sync_state`` row onto its
    ``table_registry`` row. Returns that row, or ``None`` when the sync_state
    row has no owner — an orphan, whose table is not (or is no longer)
    registered.

    ``key_kind`` decides which index is consulted, and a row that HAS
    provenance is never resolved through the other one:

    ``'id'``      -> ``registry_by_id`` only.
    ``'name'``    -> ``registry_by_name`` only.
    ``'unknown'`` -> id first, name second (the pre-#2606 behaviour), for a
    legacy row and for every row on the DuckDB app-state backend, which has
    no ``key_kind`` column.

    The narrowing is the whole point. An orphan keyed by the NAME of a table
    nobody registered used to resolve, id-first, onto an unrelated live
    registry row whose ``id`` happened to equal that name — serving that
    table's identity with the orphan's hash and a parquet stem that does not
    exist (#2606). With ``key_kind='name'`` the same row resolves to ``None``
    and each reader treats it as the orphan it is.
    """
    key = state.get("table_id") or ""
    kind = state.get("key_kind") or KEY_KIND_UNKNOWN
    if kind == KEY_KIND_ID:
        return registry_by_id.get(key)
    if kind == KEY_KIND_NAME:
        return registry_by_name.get(key)
    return registry_by_id.get(key) or registry_by_name.get(key)


#: The ``sync_state`` snapshot columns — everything on the row that describes
#: a table's DATA rather than its identity or its current status. They travel
#: together: they are all written by one sync, and on a reassignment they are
#: all equally foreign. ``parts`` needs the JSONB cast PG demands of a NULL
#: literal in a CASE arm.
REASSIGNED_SNAPSHOT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("last_sync", "NULL"),
    ("rows", "NULL"),
    ("file_size_bytes", "NULL"),
    ("uncompressed_size_bytes", "NULL"),
    ("columns", "NULL"),
    ("hash", "NULL"),
    ("parts", "CAST(NULL AS JSONB)"),
    ("scratch_peak_bytes", "NULL"),
)


def key_kind_reassignment_sql(table: str = "sync_state", excluded: str = "EXCLUDED") -> str:
    """Predicate: TRUE when this upsert is taking the row over from a
    DIFFERENT table rather than updating its own.

    A ``'name'`` row proved to be ``'id'``-keyed is the only such transition
    (``key_kind_upsert_sql`` permits no other): the row said it was the
    bookkeeping of a table literally NAMED this key, and the writer has now
    resolved that same string as some table's registry id. They are not the
    same table, so nothing the row already held describes the new one.

    ``'unknown'`` -> ``'id'`` deliberately does NOT count. That is the
    ordinary shape of every pre-#2606 row of an ``id != name`` table, where
    the row usually IS the table's own; wiping those would be mass data loss
    to fix a collision that may not exist.
    """
    return f"({excluded}.key_kind = '{KEY_KIND_ID}' AND {table}.key_kind = '{KEY_KIND_NAME}')"


def reassigned_snapshot_sql(
    column: str,
    keep: Optional[str] = None,
    reset: Optional[str] = None,
    table: str = "sync_state",
    excluded: str = "EXCLUDED",
) -> str:
    """The ``ON CONFLICT DO UPDATE SET <column> = <this>`` expression for one
    snapshot column a status write would otherwise PRESERVE.

    ``set_error`` / ``set_skipped`` keep a row's ``hash`` / ``rows`` /
    ``last_sync`` on purpose, so an analyst who already pulled the last good
    parquet keeps serving from it while the operator fixes the source. That
    reasoning holds only while the data is the SAME table's. On a
    reassignment it is another table's entirely, and preserving it hands the
    live table the orphan's hash and timestamp — the exact mis-advertisement
    #2606 exists to stop, re-created one layer down (Devin Review on #2633).

    ``keep`` is the expression to use when this is NOT a reassignment
    (default: the column's current value); ``reset`` is the one to use when
    it IS (default: the never-synced value). ``update_sync`` overrides
    ``reset`` for ``last_sync``: a reassignment there still carries the
    timestamp of the sync that is happening right now (``EXCLUDED.last_sync``,
    itself NULL under ``bump_last_sync=False``), which is the new owner's own
    — only the previous owner's must not survive.
    """
    reset = reset or dict(REASSIGNED_SNAPSHOT_COLUMNS)[column]
    return f"CASE WHEN {key_kind_reassignment_sql(table, excluded)} THEN {reset} ELSE {keep or f'{table}.{column}'} END"


def is_orphan_sync_state_row(
    state: dict[str, Any],
    registry_by_id: dict[str, dict[str, Any]],
    registry_by_name: dict[str, dict[str, Any]],
) -> bool:
    """True when a row DECLARES a provenance and no registry row answers to
    it — the owning table is gone, or was never registered.

    Symmetric in the two kinds, which the first cut of this was not: a
    ``'name'`` row no table is named and an ``'id'`` row no table's id matches
    are equally conclusive, and an id-keyed row is exactly what a failed
    unregister cleanup leaves behind (that cleanup is best-effort by design).
    Filtering only the name side kept a deleted table distributable through
    both the manifest and the mirror (Devin Review on #2633).

    An ``'unknown'`` row is never called an orphan, whatever it resolves to.
    It has made no claim to contradict, and #2606's promise is that a row
    without provenance behaves exactly as it did before — that is every
    legacy row and every row on the DuckDB app-state backend.
    """
    kind = state.get("key_kind")
    if kind not in (KEY_KIND_ID, KEY_KIND_NAME):
        return False
    return registry_row_for_sync_state_row(state, registry_by_id, registry_by_name) is None


def key_kind_upsert_sql(table: str = "sync_state", excluded: str = "EXCLUDED") -> str:
    """The ``ON CONFLICT DO UPDATE SET key_kind = <this>`` expression every
    ``sync_state`` writer shares. Provenance moves only UPWARDS:

    ``'id'``      always wins — it is a PROOF, written by a resolver that
                  found the table's ``table_registry`` row.
    ``'name'``    is taken only over ``'unknown'`` — it is the ABSENCE of
                  that proof (the fallback branch), so it must never
                  overwrite a claim someone did prove.
    ``'unknown'`` never overwrites anything.

    Both directions of one collision force this asymmetry. A live table's
    first failure can land on a primary key an orphan already holds: the
    caller resolved the registry row and passes ``'id'``, and leaving the row
    ``'name'`` makes every provenance-aware reader refuse it, so the failure
    is invisible and the table reads "pending" after failing. Letting
    ``'name'`` win the other way is the mirror bug — a writer whose registry
    lookup MISSED (which is exactly what puts it on the name branch) would
    downgrade a healthy resolved row and make readers refuse THAT. One-way
    settles both (Devin Review on #2633).

    Postgres-only, like the column: the frozen DuckDB sibling has neither.
    """
    return (
        f"CASE WHEN {excluded}.key_kind = '{KEY_KIND_ID}' THEN '{KEY_KIND_ID}' "
        f"WHEN {excluded}.key_kind = '{KEY_KIND_NAME}' "
        f"AND {table}.key_kind <> '{KEY_KIND_ID}' THEN '{KEY_KIND_NAME}' "
        f"ELSE {table}.key_kind END"
    )


def fetch_sync_state_row_for_registry_row(
    registry_row: dict[str, Any],
    fetch: "Callable[[str], Optional[dict[str, Any]]]",
    *,
    accept_unknown_by_id: bool = True,
) -> Optional[dict[str, Any]]:
    """:func:`registry_row_for_sync_state_row` in the other direction: given a
    ``table_registry`` row and a way to read one ``sync_state`` row by key,
    return that table's own sync_state row, or ``None``.

    ``fetch`` is any ``key -> row | None`` callable — ``states_by_key.get``
    for a caller that already batched ``get_all_states()``, or
    ``sync_state_repo().get_table_state`` for a detail view reading one
    table. Both go through THIS function, so a keyed read and a batched read
    can never disagree about whose row it is.

    The collision is symmetric, so the guard is too. Looking up by ``id``
    first and ``name`` second is what a reader must do (a writer may have
    stored either), but a row that has declared itself ``key_kind='name'``
    is never accepted as an ``id`` hit, nor an ``'id'`` row as a ``name``
    hit. Without that, a data-package entry for ``id='sales', name='Sales
    Report'`` picks up the row of an unregistered table literally named
    ``sales`` and advertises its hash (#2606).

    A ``'unknown'`` row is accepted from either direction — the pre-#2606
    behaviour, kept for legacy rows and for the DuckDB app-state backend,
    which has no ``key_kind`` column.

    ``accept_unknown_by_id=False`` narrows that last part on the ID side only:
    an ``'unknown'`` row found by id is refused, and only one that PROVES it
    is id-keyed is taken. It exists because the surfaces did not all start
    from the same place. Most read id-then-name already, so accepting an
    ``'unknown'`` row from either side is what "nothing changes until the row
    is stamped" means for them. The support bundle deliberately read by NAME
    alone (``app/services/support_bundle.py``) — it would rather say nothing
    than attribute one source's failure to another, and
    ``tests/test_admin_doctor_support.py`` pins that. For it, "nothing changes"
    means the id side stays shut until provenance opens it. Same helper, same
    refusals; only how much benefit of the doubt an unstamped row gets.
    """
    rid = registry_row.get("id")
    name = registry_row.get("name")
    accepted_by_id = (KEY_KIND_ID,) if not accept_unknown_by_id else (KEY_KIND_ID, KEY_KIND_UNKNOWN)
    if rid:
        state = fetch(rid)
        if state is not None and (state.get("key_kind") or KEY_KIND_UNKNOWN) in accepted_by_id:
            return state
    # No `name != rid` guard: when a table's id and name are the SAME string
    # (the common shape) the single row under that key is unambiguously its
    # own, whichever branch wrote it, so it must survive the id-side refusal.
    if name:
        state = fetch(name)
        if state is not None and (state.get("key_kind") or KEY_KIND_UNKNOWN) != KEY_KIND_ID:
            return state
    return None


def sync_state_row_for_registry_row(
    registry_row: dict[str, Any],
    states_by_key: dict[str, dict[str, Any]],
    *,
    accept_unknown_by_id: bool = True,
) -> Optional[dict[str, Any]]:
    """:func:`fetch_sync_state_row_for_registry_row` over an already-batched
    ``{sync_state.table_id: row}`` map — what a caller that read
    ``get_all_states()`` once uses instead of an N+1 of keyed reads."""
    return fetch_sync_state_row_for_registry_row(
        registry_row, states_by_key.get, accept_unknown_by_id=accept_unknown_by_id
    )


def resolve_sync_state_key(name: str) -> str:
    """Resolve the ``sync_state.table_id`` to write for a table named
    *name* (a ``_meta.table_name`` / materialized registry row name), doing
    the ``table_registry`` lookup itself.

    See :func:`resolve_sync_state_key_for_row` for the resolution rule and
    the fallback's logging contract.
    """
    from src.repositories import table_registry_repo

    return resolve_sync_state_key_for_row(name, table_registry_repo().get_by_name(name))


#: The phrase `src/orchestrator.py` puts into ``sync_state.error`` when a
#: connector's own ``_meta.rows`` came back NULL (#1364): the ``rows=0`` it
#: publishes next to it is a placeholder, NOT a verified empty table. Kept
#: here (a leaf module) because two writers/readers must agree on it: the
#: orchestrator writes it into BOTH of the errors it can record for that
#: pass (the count one, and the corrupt-parts one that would otherwise
#: replace it), and the access-policy empty-mapping guard reads it to tell
#: "could not count" apart from "counted zero".
COUNT_UNAVAILABLE_MARKER = "Row count unavailable"
