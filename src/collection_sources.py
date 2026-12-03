"""Which connected system a Collection mirrors — derived, never stored.

A collection fed by a file connector (SharePoint today) is referenced from
that connection's ``source_connections.config.scopes[].collection_id``.
That reverse pointer is the ONLY record of the relationship — the
``file_corpora`` row itself carries no source column, on purpose: a
collection orphaned by unticking its scope must revert to an ordinary
collection with no schema step, and any future file connector that writes
``scopes[].collection_id`` joins for free.

This module is the ONE interpreter of that pointer. Two readers share it:

- :func:`connections_for_collection` — "which connection(s) feed this
  collection" — is what ``app/api/collections.py::source_managing_connection``
  answers the 409 ``collection_source_managed`` write protection from, so a
  scope shape this module tolerates (or refuses) is tolerated (or refused)
  identically for the label and for the write guard. It is FAIL-CLOSED: a
  repository failure propagates and the mutation is refused, because "no
  connections could be read" must never read as "no connection manages
  this collection".
- :func:`collection_sources` / :func:`collection_source` (display, FAIL-SOFT:
  a label goes missing, a page never breaks) turn the same index into a
  small, stable **source descriptor** every read surface shows the same
  way — the REST projection, the MCP ``collections_list`` /
  ``collection_get`` results, ``agnes collections``, the Library page and
  the agent's Workspace Prompt::

    {
        "type": "sharepoint",                # source_connections.source_type
        "type_label": "SharePoint",          # the name a person uses
        "connection_id": "conn-1",           # the FIRST feeding connection
        "connection_name": "Corp SharePoint",
        "connections": [{"id": "conn-1", "name": "Corp SharePoint"}],
        "paths": ["Shared Documents/00_Customers"],
        "label": "SharePoint · Corp SharePoint · Shared Documents/00_Customers",
    }

Several connections may legitimately feed ONE collection: a site split
(``app/api/admin_sharepoint.py::apply_split``) routes the folders of every
``"<name> — part i/n"`` sibling into one shared collection. The descriptor
therefore aggregates paths across every feeding connection and names the
family once (``"Corp (2 parts)"``); only connections that are NOT one
split family sharing a collection are logged as a configuration clash —
still aggregated, because the label must stay honest about where files
come from, but flagged.

Why it exists (TEAG-21): a chat agent asked for a document "in SharePoint"
looked for a mount, a connector CLI and a Microsoft 365 MCP server, found
none, and told the user it had no SharePoint access — while the SharePoint
mirror sat one ``collections_list`` call away under a name (``00_Customers``)
that never said where it came from. Nothing in the collection's metadata,
tool results or prompt tied the two together. This descriptor is that tie.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from src.sharepoint_access.scope import ReadScope

logger = logging.getLogger(__name__)

#: How a person names each ``source_connections.source_type``. A type not
#: listed here falls back to a title-cased form of the raw value, so a new
#: connector is labelled *something* readable before anyone adds a row.
SOURCE_TYPE_LABELS: dict[str, str] = {
    "sharepoint": "SharePoint",
    "google_drive": "Google Drive",
    "onedrive": "OneDrive",
    "confluence": "Confluence",
    "confluence_service": "Confluence",
}

#: The name a site split gives each sibling connection —
#: ``"<source name> — part i/n"`` (``app/api/admin_sharepoint.py::apply_split``,
#: which imports THIS pattern as its own ``_PART_NAME_RE`` so the two never
#: drift). Parsed backwards: the base is everything before the last
#: ``" — part i/n"``.
SPLIT_PART_NAME_RE = re.compile(r"^(?P<base>.+) — part \d+/\d+$")

_LABEL_SEP = " · "


def source_type_label(source_type: str | None) -> str:
    raw = (source_type or "").strip()
    if not raw:
        return "Connected source"
    return SOURCE_TYPE_LABELS.get(raw, raw.replace("_", " ").replace("-", " ").title())


# ---------------------------------------------------------------------------
# The one scan
# ---------------------------------------------------------------------------


def scope_index(connections: Iterable[Any]) -> dict[str, list[tuple[dict[str, Any], dict[str, Any]]]]:
    """``collection_id -> [(connection, scope), ...]`` for every scope that
    names a collection, in the connections' iteration order. Pure — takes
    the rows, touches no repository.

    Tolerance is defined HERE and nowhere else: a non-dict row, a ``config``
    that is not a dict, a non-dict scope or a scope with no ``collection_id``
    is skipped. Both readers of the pointer (the write guard and the source
    label) inherit exactly this behaviour.
    """
    index: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for connection in connections:
        if not isinstance(connection, dict):
            continue
        config = connection.get("config") or {}
        source_type = connection.get("source_type")
        if source_type in ("google_drive", "confluence_service"):
            settings = config if isinstance(config, dict) else {}
            collection_id = settings.get("collection_id")
            if collection_id:
                if source_type == "confluence_service":
                    space_id = settings.get("space_id")
                    display_path = f"Space {space_id}" if space_id else ""
                else:
                    display_path = str(settings.get("folder_name") or settings.get("folder_id") or "")
                index.setdefault(collection_id, []).append(
                    (connection, {"collection_id": collection_id, "display_path": display_path})
                )
            continue
        scopes = config.get("scopes") if isinstance(config, dict) else None
        for scope in scopes or []:
            if not isinstance(scope, dict):
                continue
            collection_id = scope.get("collection_id")
            if not collection_id:
                continue
            index.setdefault(collection_id, []).append((connection, scope))
    return index


def _read_connections(*, fail_soft: bool) -> list[dict[str, Any]]:
    """Every source connection.

    Two callers, two failure contracts — deliberately not one:

    - ``fail_soft=True`` (the DISPLAY read — a list, a detail page, the
      Workspace Prompt): a repository failure logs and returns ``[]``, so a
      label goes missing rather than a page breaking on a half-migrated
      instance.
    - ``fail_soft=False`` (the WRITE-GUARD read — :func:`connections_for_
      collection` behind ``source_managing_connection``): the failure
      PROPAGATES. Answering ``[]`` there would make every managed collection
      look ordinary for exactly as long as the connections table is
      unreadable, letting a hand upload into a mirrored, possibly
      anonymize-marked corpus through the 409 that exists to stop it. When
      management status cannot be established the mutation must be
      refused, not waved through (CWE-703; Devin Review on #2577).
    """
    from src.repositories import source_connections_repo

    try:
        return list(source_connections_repo().list())
    except Exception:
        if not fail_soft:
            raise
        logger.exception("collection_sources: could not read source connections")
        return []


def connections_for_collection(
    collection_id: str,
    connections: Iterable[Any] | None = None,
    *,
    include_acl_zones: bool = False,
) -> list[dict[str, Any]]:
    """The distinct connections whose scopes feed ``collection_id``, in the
    connections' order (the repository lists by name) — ``[]`` for an
    ordinary collection. The FIRST entry is what
    ``source_managing_connection`` reports as the managing connection.

    **Fail-closed.** This is the write guard's read: when ``connections`` is
    not supplied and the repository cannot be read, the error propagates so
    the caller refuses the mutation instead of treating a managed
    collection as ordinary (see :func:`_read_connections`). Display
    callers want :func:`collection_sources` / :func:`collection_source`,
    which fail soft.

    ``connections`` lets a caller that already holds the rows (or a test)
    skip the repository read. Callers requiring an exclusive destination can
    also include SharePoint ACL zones, which have no visible source scope.
    """
    if not collection_id:
        return []
    rows = _read_connections(fail_soft=False) if connections is None else connections
    if include_acl_zones:
        rows = list(rows)
    owners = [connection for connection, _scope in scope_index(rows).get(collection_id, [])]
    if include_acl_zones:
        from connectors.sharepoint.drive_paths import connection_collection_ids

        owners.extend(
            row
            for row in rows
            if isinstance(row, dict)
            and row.get("source_type") == "sharepoint"
            and isinstance(row.get("config"), dict)
            and collection_id in connection_collection_ids(row["config"])
        )
    unique = {}
    for connection in owners:
        unique.setdefault(connection.get("id") or id(connection), connection)
    return list(unique.values())


# ---------------------------------------------------------------------------
# The descriptor
# ---------------------------------------------------------------------------


def _split_family_key(connection: dict[str, Any]) -> Any:
    """What makes two connections siblings of ONE site split: the parent
    id every part records in ``config.split.parent_connection_id`` (the
    parent itself has none and stands under its own id) — the same key
    ``app/api/admin_sharepoint.py::_split_family_connection_ids`` uses."""
    config = connection.get("config") or {}
    split = config.get("split") if isinstance(config, dict) else None
    parent = (split or {}).get("parent_connection_id") if isinstance(split, dict) else None
    return parent or connection.get("id")


def _connection_display(names: list[str]) -> str:
    """One connection reads as its name. Every sibling of one split shares a
    base (``"Corp — part 1/2"``, ``"Corp — part 2/2"``) and reads as
    ``"Corp (2 parts)"``. Anything else names two and counts the rest — the
    label is a one-liner for a card, a table cell and a prompt bullet."""
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    bases = {(m.group("base") if (m := SPLIT_PART_NAME_RE.match(n)) else None) for n in names}
    if len(bases) == 1 and None not in bases:
        return f"{next(iter(bases))} ({len(names)} parts)"
    shown = names[:2]
    more = len(names) - len(shown)
    return ", ".join(shown) + (f" (+{more} more)" if more else "")


def _describe(
    collection_id: str,
    members: list[tuple[dict[str, Any], dict[str, Any]]],
    hidden: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    connections: list[dict[str, Any]] = []
    seen: set[Any] = set()
    paths: set[str] = set()
    for connection, scope in members:
        key = connection.get("id") or id(connection)
        if key not in seen:
            seen.add(key)
            connections.append(connection)
        path = (scope.get("display_path") or "").strip().strip("/")
        if path and str(scope.get("source_scope_id") or "") not in hidden:
            paths.add(path)

    first = connections[0]
    source_type = (first.get("source_type") or "").strip()
    if len(connections) > 1:
        families = {_split_family_key(c) for c in connections}
        if len(families) > 1:
            # Aggregated all the same — the label must say where files
            # really come from — but this is not a shape anything writes on
            # purpose, so it is worth an operator's attention.
            logger.warning(
                "collection %s is fed by %d source connections that are not one split family (%s)",
                collection_id,
                len(connections),
                ", ".join(str(c.get("id")) for c in connections),
            )
        types = {(c.get("source_type") or "").strip() for c in connections}
        if len(types) > 1:
            logger.warning(
                "collection %s is fed by connections of different types %s; labelling it as %r",
                collection_id,
                sorted(types),
                source_type,
            )

    names = [(c.get("name") or c.get("id") or "").strip() for c in connections]
    names = [n for n in names if n]
    type_label = source_type_label(source_type)
    clean_paths = sorted(paths)
    parts = [type_label]
    display = _connection_display(names)
    if display:
        parts.append(display)
    if clean_paths:
        shown = clean_paths[:2]
        more = len(clean_paths) - len(shown)
        parts.append(", ".join(shown) + (f" (+{more} more)" if more else ""))
    return {
        "type": source_type or None,
        "type_label": type_label,
        "connection_id": first.get("id"),
        "connection_name": names[0] if names else None,
        "connections": [{"id": c.get("id"), "name": c.get("name") or c.get("id")} for c in connections],
        "paths": clean_paths,
        "label": _LABEL_SEP.join(parts),
    }


def collection_sources_from_connections(connections: Iterable[Any]) -> dict[str, dict[str, Any]]:
    """``collection_id -> source descriptor`` for every collection some
    connection's scope references. Pure: takes the connection rows, so a
    caller that already holds them (or a test) never touches a repository.

    Every connection feeding a collection contributes its paths and its
    name (see the module docstring on split siblings); the FIRST one in
    iteration order supplies ``type`` / ``connection_id`` /
    ``connection_name``, which is also the connection the write guard
    reports. Runs on read paths that must never fail because of an odd
    configuration: clashes are logged, never raised.
    """
    return {cid: _describe(cid, members) for cid, members in scope_index(connections).items()}


def _hidden_scope_ids(
    reader: ReadScope | None, collection_id: str, members: list[tuple[dict[str, Any], dict[str, Any]]]
) -> frozenset[str]:
    if reader is None or not reader.sp_active:
        return frozenset()
    from src.sharepoint_access.source_scopes import hidden_scope_ids

    try:
        return hidden_scope_ids(reader, collection_id, members)
    except Exception:
        logger.warning("source scopes of %s hidden, the reader check failed", collection_id, exc_info=True)
        return frozenset(
            str(scope.get("source_scope_id") or "")
            for connection, scope in members
            if (connection.get("source_type") or "").strip() == "sharepoint"
        )


def collection_sources(reader: ReadScope | None) -> dict[str, dict[str, Any]]:
    return {
        cid: _describe(cid, members, _hidden_scope_ids(reader, cid, members))
        for cid, members in scope_index(_read_connections(fail_soft=True)).items()
    }


def collection_source(collection_id: str, reader: ReadScope | None) -> dict[str, Any] | None:
    """The descriptor for one collection, or ``None`` for an ordinary one."""
    if not collection_id:
        return None
    members = scope_index(_read_connections(fail_soft=True)).get(collection_id)
    if not members:
        return None
    return _describe(collection_id, members, _hidden_scope_ids(reader, collection_id, members))
