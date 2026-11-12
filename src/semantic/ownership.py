"""How many models does a semantic source actually own?

Product-owner finding on #1707 (2026-08-30 review): a source can sync
successfully and import nothing — a ``connection`` source pointed at a
database with no semantic views records ``last_sync_status='ok'``, owns zero
models, and reads exactly like a healthy one. "Upstream has nothing" and
"scoped wrong, silently" both look green. The count is what tells them apart,
and every surface that shows a source's sync state shows it: the REST list,
single-source GET and write responses, the ``/admin/semantic-sources`` page,
``agnes admin semantic source list``, and the ``sources`` block of the
semantic-layer health report (which also lists the silently-empty sources as
a finding of their own).

**Derived at read time, never stored.** ``semantic_sources`` is a frozen
pre-A3 DuckDB↔PG pair and the DuckDB migration ladder is frozen
(``src.db.FROZEN_DUCKDB_SCHEMA_VERSION``), so there is no column to add — and
a persisted counter would be one more thing that can disagree with the models
table after a prune, an admin delete, or a detach.

The join key is the provenance the import pipeline stamps, not a guess:
:func:`src.semantic.transports.resolve_provenance` decides the ``(source,
source_ref)`` pair and :func:`src.semantic.importer.import_documents` writes
every row under it.

"Owns" therefore means "is stamped with this source's provenance" — full
stop. It is NOT "its next sync could delete this many": the prune is keyed on
the same pair but is strictly narrower (Postgres skips
``sync_mode='detached'`` rows, and a ``safe_prune`` source skips the prune
altogether on a run with no valid documents). Invalid documents count too;
validity is ``invalid_models``' question in the health report, not this one.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)

#: The field name every surface publishes the count under. One spelling, so a
#: rename is one edit rather than four.
OWNED_MODEL_COUNT_FIELD = "owned_model_count"

#: The field name every surface publishes the RESOLVED provenance ref under —
#: what a source's own models are actually stamped with, which is its own
#: `id` only in the default case. See :func:`resolved_source_refs`.
OWNED_MODEL_SOURCE_REF_FIELD = "owned_model_source_ref"


def _resolved_provenance_pairs(
    sources: Iterable[dict[str, Any]],
) -> dict[str, tuple | None]:
    """``{source id: resolved (source, source_ref) pair}``, ``None`` when the
    source's ``config.provenance`` override cannot be resolved.

    The single resolution pass every public function in this module builds
    on, so a source with an expensive resolver (the legacy Keboola branch
    asks :func:`connectors.keboola.semantic_layer.legacy_credentials_prune_scope`
    which connection the env credentials resolve to, a LIVE call) is only
    ever resolved once per list, not once per field a caller wants out of it.
    """
    from src.semantic.transports import resolve_provenance

    out: dict[str, tuple | None] = {}
    for source in sources:
        source_id = source.get("id")
        try:
            out[source_id] = resolve_provenance(source)
        except (ValueError, KeyError) as exc:
            logger.warning(
                "Semantic source %s: cannot resolve its provenance, so the owned-model count is "
                "unknown (reported as null, not 0): %s",
                source_id,
                exc,
            )
            out[source_id] = None
    return out


def owned_model_counts(sources: Iterable[dict[str, Any]]) -> dict[str, int | None]:
    """``{source id: how many semantic_models rows it owns}``, ``None`` when
    that cannot be determined.

    One grouped query for the whole list, not one COUNT per source.

    A source whose ``config.provenance`` override cannot be resolved reports
    ``None``, never ``0``. The resolver validates the claimed ref against
    LIVE state — the legacy Keboola branch asks
    :func:`connectors.keboola.semantic_layer.legacy_credentials_prune_scope`
    which connection the env credentials resolve to — so flipping the default
    connection can make a source that still owns rows fail to resolve. Saying
    "0 models / imported nothing" there would be a wrong number stated
    confidently; "cannot say" is the honest answer, and it is logged so the
    cause is findable. Raising is not an option either: one malformed row
    must not take down the list every other row is read from.
    """
    from src.repositories import semantic_model_repo

    sources = list(sources)
    if not sources:
        return {}

    counts = semantic_model_repo().counts_by_provenance()
    pairs = _resolved_provenance_pairs(sources)
    return {sid: (counts.get(key, 0) if key is not None else None) for sid, key in pairs.items()}


def resolved_source_refs(sources: Iterable[dict[str, Any]]) -> dict[str, str | None]:
    """``{source id: the source_ref its OWN models are actually stamped
    with}``, ``None`` when unresolvable.

    This is **not always the source's own id**. The default provenance sets
    ``source_ref = source["id"]``, but a migrated legacy source can carry a
    ``config.provenance`` override naming a different ref entirely (a
    Keboola connection id, for instance). Any caller that filters
    ``semantic_models`` rows down to "this configured source" — the Models
    tab's ``source_ref`` query param, in particular — must use THIS value,
    never ``source["id"]`` directly, or a migrated source's own link opens
    empty even though its row states a positive owned-model count
    (Devin review, #2534).
    """
    pairs = _resolved_provenance_pairs(sources)
    return {sid: (pair[1] if pair is not None else None) for sid, pair in pairs.items()}


def with_owned_model_count(sources: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same rows, each with :data:`OWNED_MODEL_COUNT_FIELD` and
    :data:`OWNED_MODEL_SOURCE_REF_FIELD` added — the count as an integer (or
    ``None`` when the source's provenance could not be resolved), and the
    resolved ``source_ref`` a caller must filter models by (see
    :func:`resolved_source_refs`).

    Returns copies — the repository row a caller passed in is left untouched,
    so annotating for a response can never leak a derived field back into a
    write path that spreads the row (``{**source, …}``).
    """
    from src.repositories import semantic_model_repo

    sources = list(sources)
    pairs = _resolved_provenance_pairs(sources)
    counts = semantic_model_repo().counts_by_provenance() if sources else {}
    out = []
    for s in sources:
        key = pairs.get(s.get("id"))
        out.append(
            {
                **s,
                OWNED_MODEL_COUNT_FIELD: (counts.get(key, 0) if key is not None else None),
                OWNED_MODEL_SOURCE_REF_FIELD: (key[1] if key is not None else None),
            }
        )
    return out


def is_source_owned(row: dict) -> bool:
    return row.get("source") != "manual" and row.get("sync_mode") != "detached"


def is_owning_source_removed(row: dict) -> bool:
    from src.repositories import semantic_source_repo

    source_ref = row.get("source_ref")
    if not str(row.get("source") or "").startswith("ossie_") or not source_ref:
        return False
    if semantic_source_repo().get(source_ref) is not None:
        return False
    from connectors.databricks.semantic_layer import DATABRICKS_SEMANTIC_SOURCE_ID, resolve_databricks_settings

    return source_ref != DATABRICKS_SEMANTIC_SOURCE_ID or resolve_databricks_settings() is None
