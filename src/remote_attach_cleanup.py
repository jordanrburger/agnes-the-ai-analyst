"""Disarm an extract whose source is no longer connected.

:mod:`src.remote_attach_gate` stops an orphaned ``_remote_attach`` row from
being *replayed*. This module removes the row itself, so the orphan does not
sit on disk indefinitely waiting for a code path that forgets to ask the gate.

Every connector that writes a ``_remote_attach`` calls
:func:`disarm_remote_attach` from its ``rebuild_from_registry`` on the paths
that used to return ``{"skipped": True}`` and leave the file untouched — no
remote rows left in the registry, the connection cleared, or (Databricks) the
experimental ATTACH switched off. Those are exactly the states in which the
extract must stop naming a warehouse and a credential.

Best-effort by construction: it opens the extract read-write, and a
connector-owned extract can legitimately be held open elsewhere in the process
(the DuckLake reader keeps a persistent attach on remote-mode sources). A
failure here is logged, never raised — the gate has already made the orphan
inert, this is the tidy-up behind it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from src.duckdb_conn import _open_duckdb
from src.identifier_validation import validate_identifier
from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

__all__ = ["disarm_remote_attach", "extract_has_remote_attach", "remove_orphan_remote_extract"]


def disarm_remote_attach(extract_dir: str | Path, *, source: str) -> dict[str, Any]:
    """Strip ``_remote_attach`` and every ``query_mode='remote'`` object from
    one extract.

    Local and materialized ``_meta`` rows are left alone: an extract can mix
    modes, and only the remote half is derived from a connection that is gone.

    Returns a small report — ``{"disarmed": bool, "reason": str, ...}`` — and
    never raises.
    """
    db_file = Path(extract_dir) / "extract.duckdb"
    if not db_file.exists():
        return {"disarmed": False, "reason": "no_extract"}

    try:
        conn = _open_duckdb(str(db_file), read_only=False)
    except Exception as exc:  # noqa: BLE001 - a locked/corrupt extract is not fatal here
        logger.warning(
            "disarm %s: could not open %s read-write (%s) — the remote attach is already "
            "inert (src.remote_attach_gate refuses it), but the stale _remote_attach row "
            "stays on disk; remove the directory to be rid of it",
            source,
            db_file,
            exc,
        )
        return {"disarmed": False, "reason": "open_failed", "error": str(exc)}

    try:
        objects = {row[0] for row in conn.execute("SELECT table_name FROM information_schema.tables").fetchall()}
        remote_views: list[str] = []
        if "_meta" in objects:
            remote_views = [
                str(row[0])
                for row in conn.execute("SELECT table_name FROM _meta WHERE query_mode = 'remote'").fetchall()
                if row[0]
            ]
        if "_remote_attach" not in objects and not remote_views:
            return {"disarmed": False, "reason": "nothing_to_disarm"}

        for name in remote_views:
            if not validate_identifier(name, "disarm remote view"):
                continue
            try:
                conn.execute(f"DROP VIEW IF EXISTS {quote_ident(name)}")
            except Exception as exc:  # noqa: BLE001 - one bad view must not strand the rest
                logger.warning("disarm %s: could not drop remote view %r: %s", source, name, exc)

        if "_meta" in objects:
            conn.execute("DELETE FROM _meta WHERE query_mode = 'remote'")
        conn.execute("DROP TABLE IF EXISTS _remote_attach")
        conn.execute("CHECKPOINT")
        logger.info(
            "disarm %s: removed _remote_attach and %d remote view(s) from %s — the source "
            "has no registered remote table, so nothing should be logging into it",
            source,
            len(remote_views),
            db_file,
        )
        return {"disarmed": True, "reason": "disarmed", "views_dropped": len(remote_views)}
    except Exception as exc:  # noqa: BLE001 - never turn tidy-up into a failed rebuild
        logger.warning("disarm %s: failed to rewrite %s: %s", source, db_file, exc)
        return {"disarmed": False, "reason": "rewrite_failed", "error": str(exc)}
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001,S110 - closing a handle we are done with
            pass


def extract_has_remote_attach(extract_dir: str | Path) -> bool:
    """Whether ``<extract_dir>/extract.duckdb`` carries a ``_remote_attach`` table.

    Read-only and best-effort: an unreadable or missing extract answers False,
    because the callers use this to decide whether to take a *destructive*
    action and "I could not tell" must not authorise one.
    """
    db_file = Path(extract_dir) / "extract.duckdb"
    if not db_file.exists():
        return False
    try:
        ro = _open_duckdb(str(db_file), read_only=True)
    except Exception as exc:  # noqa: BLE001
        logger.debug("remote-attach probe: cannot open %s: %s", db_file, exc)
        return False
    try:
        return bool(
            ro.execute("SELECT 1 FROM information_schema.tables WHERE table_name = '_remote_attach'").fetchone()
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("remote-attach probe: cannot read %s: %s", db_file, exc)
        return False
    finally:
        try:
            ro.close()
        except Exception:  # noqa: BLE001,S110 - closing a handle we are done with
            pass


def remove_orphan_remote_extract(
    extracts_root: str | Path,
    source_type: str,
    still_orphaned: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Delete ``<extracts_root>/<source_type>/`` once the source has nothing
    registered left — the file-side half of the issue-#2587 fix.

    Deliberately narrower than "delete the extract of any source whose last row
    went away". It fires only when the extract carries a ``_remote_attach``,
    i.e. only for a remote-capable source, because that is the case where
    leaving the directory behind keeps a credential pointed at a customer's
    warehouse. A plain batch extract (Keboola, a local CSV drop) is left alone:
    deleting it buys nothing and an over-eager sweep of an admin's data
    directory is a much worse failure than a stale parquet.

    The path is validated *and* realpath-contained under ``extracts_root``
    before anything is removed, so a ``source_type`` that ever arrives from
    outside the registry cannot walk out of the data directory.

    ``still_orphaned`` is re-asked immediately before the removal. The caller's
    own "the source has no rows left" check and this delete cannot be one
    atomic step — the registry write lock is keyed by table id, so a
    registration of a DIFFERENT table under the same source can land in
    between, rebuild the extract, and have this function mistake the fresh one
    for the orphan (Devin review on PR #2600). Re-checking narrows that window
    to the microseconds between the predicate and ``rmtree``; it does not close
    it, and deliberately so — a source-level lock spanning registration, the
    connector rebuild and this cleanup is a much larger change than the
    consequence warrants. The consequence is self-healing: the racing
    registration's next ``rebuild_from_registry`` (the admin register handler
    schedules one) recreates the extract, so the worst case is that its tables
    are unavailable until then, never lost.

    Returns a report; never raises.
    """
    import shutil

    if not validate_identifier(source_type, "orphan extract source_type"):
        return {"removed": False, "reason": "unsafe_source_type"}

    root = Path(extracts_root)
    target = root / source_type
    if not target.is_dir():
        return {"removed": False, "reason": "no_extract_dir"}

    try:
        resolved_root = root.resolve()
        resolved_target = target.resolve()
        if resolved_target.parent != resolved_root:
            logger.warning(
                "orphan extract cleanup: refusing to remove %s — it does not resolve to a direct child of %s",
                resolved_target,
                resolved_root,
            )
            return {"removed": False, "reason": "outside_extracts_root"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("orphan extract cleanup: could not resolve %s: %s", target, exc)
        return {"removed": False, "reason": "resolve_failed", "error": str(exc)}

    if not extract_has_remote_attach(target):
        return {"removed": False, "reason": "not_remote_capable"}

    if still_orphaned is not None:
        try:
            if not still_orphaned():
                logger.info(
                    "orphan extract cleanup: %s acquired a registry row while this "
                    "cleanup was running — leaving it alone",
                    resolved_target,
                )
                return {"removed": False, "reason": "no_longer_orphaned"}
        except Exception as exc:  # noqa: BLE001 - an unanswerable re-check is not a licence to delete
            logger.warning(
                "orphan extract cleanup: could not re-confirm %s is still unregistered (%s) — not removing it",
                resolved_target,
                exc,
            )
            return {"removed": False, "reason": "recheck_failed", "error": str(exc)}

    try:
        shutil.rmtree(resolved_target)
    except Exception as exc:  # noqa: BLE001 - fall back to the surgical rewrite
        logger.warning(
            "orphan extract cleanup: could not remove %s (%s) — disarming its _remote_attach in place instead",
            resolved_target,
            exc,
        )
        fallback = disarm_remote_attach(target, source=source_type)
        return {"removed": False, "reason": "rmtree_failed", "error": str(exc), "disarmed": fallback["disarmed"]}

    logger.info(
        "orphan extract cleanup: removed %s — its last table_registry row was unregistered, "
        "so nothing should be re-attaching that source",
        resolved_target,
    )
    return {"removed": True, "reason": "removed"}
