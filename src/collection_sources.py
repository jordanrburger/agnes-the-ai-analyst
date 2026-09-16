"""Which connected system a Collection mirrors — derived, never stored.

A collection fed by a file connector (SharePoint today) is referenced from
that connection's ``source_connections.config.scopes[].collection_id``.
That reverse pointer is the ONLY record of the relationship — the
``file_corpora`` row itself carries no source column, on purpose (see
``app/api/collections.py::source_managing_connection``: a collection
orphaned by unticking its scope must revert to an ordinary collection with
no schema step, and any future file connector that writes
``scopes[].collection_id`` joins for free).

This module turns that pointer into a small, stable **source descriptor**
every read surface shows the same way — the REST projection, the MCP
``collections_list`` / ``collection_get`` results, ``agnes collections``, the
Library page and the agent's Workspace Prompt::

    {
        "type": "sharepoint",                # source_connections.source_type
        "type_label": "SharePoint",          # the name a person uses
        "connection_id": "conn-1",
        "connection_name": "Corp SharePoint",
        "paths": ["Shared Documents/00_Customers"],   # scope display paths
        "label": "SharePoint · Corp SharePoint · Shared Documents/00_Customers",
    }

Why it exists (TEAG-21): a chat agent asked for a document "in SharePoint"
looked for a mount, a connector CLI and a Microsoft 365 MCP server, found
none, and told the user it had no SharePoint access — while the SharePoint
mirror sat one ``collections_list`` call away under a name (``00_Customers``)
that never said where it came from. Nothing in the collection's metadata,
tool results or prompt tied the two together. This descriptor is that tie.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)

#: How a person names each ``source_connections.source_type``. A type not
#: listed here falls back to a title-cased form of the raw value, so a new
#: connector is labelled *something* readable before anyone adds a row.
SOURCE_TYPE_LABELS: dict[str, str] = {
    "sharepoint": "SharePoint",
    "google_drive": "Google Drive",
    "onedrive": "OneDrive",
    "confluence": "Confluence",
}

_LABEL_SEP = " · "


def source_type_label(source_type: str | None) -> str:
    raw = (source_type or "").strip()
    if not raw:
        return "Connected source"
    return SOURCE_TYPE_LABELS.get(raw, raw.replace("_", " ").replace("-", " ").title())


def _describe(connection: dict[str, Any], paths: Iterable[str]) -> dict[str, Any]:
    source_type = (connection.get("source_type") or "").strip()
    type_label = source_type_label(source_type)
    connection_name = (connection.get("name") or connection.get("id") or "").strip()
    clean_paths = sorted({(p or "").strip().strip("/") for p in paths if (p or "").strip().strip("/")})
    parts = [type_label]
    if connection_name:
        parts.append(connection_name)
    if clean_paths:
        # One path reads as the folder; several read as a list — the label
        # is a one-liner for a card, a table cell and a prompt bullet, so it
        # names at most two and counts the rest.
        shown = clean_paths[:2]
        more = len(clean_paths) - len(shown)
        parts.append(", ".join(shown) + (f" (+{more} more)" if more else ""))
    return {
        "type": source_type or None,
        "type_label": type_label,
        "connection_id": connection.get("id"),
        "connection_name": connection_name or None,
        "paths": clean_paths,
        "label": _LABEL_SEP.join(parts),
    }


def collection_sources_from_connections(connections: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """``collection_id -> source descriptor`` for every collection some
    connection's scope references. Pure: takes the connection rows, so a
    caller that already holds them (or a test) never touches a repository.

    Two scopes of one connection pointing at one collection (bulk-add routes
    many folders into one shared collection) merge into one descriptor with
    every path. Two DIFFERENT connections claiming one collection is a
    configuration error nobody enforces against; the first in iteration
    order wins and the clash is logged rather than raised — this runs on
    read paths that must never fail because of it.
    """
    grouped: dict[str, tuple[dict[str, Any], list[str]]] = {}
    for connection in connections:
        if not isinstance(connection, dict):
            continue
        config = connection.get("config") or {}
        scopes = config.get("scopes") if isinstance(config, dict) else None
        for scope in scopes or []:
            if not isinstance(scope, dict):
                continue
            collection_id = scope.get("collection_id")
            if not collection_id:
                continue
            held = grouped.get(collection_id)
            if held is None:
                grouped[collection_id] = (connection, [scope.get("display_path") or ""])
            elif held[0] is connection:
                held[1].append(scope.get("display_path") or "")
            else:
                logger.warning(
                    "collection %s is referenced by two source connections (%s, %s); keeping the first",
                    collection_id,
                    held[0].get("id"),
                    connection.get("id"),
                )
    return {cid: _describe(conn, paths) for cid, (conn, paths) in grouped.items()}


def collection_sources() -> dict[str, dict[str, Any]]:
    """Every sourced collection on this instance, one repository read.

    Fails EMPTY, never loud: this is consulted while rendering a list, a
    detail page or the Workspace Prompt, none of which may break because the
    connections table is missing on a half-migrated instance.
    """
    from src.repositories import source_connections_repo

    try:
        rows = source_connections_repo().list()
    except Exception:
        logger.exception("collection_sources: could not read source connections")
        return {}
    return collection_sources_from_connections(rows)


def collection_source(collection_id: str) -> dict[str, Any] | None:
    """The descriptor for one collection, or ``None`` for an ordinary one."""
    if not collection_id:
        return None
    return collection_sources().get(collection_id)
