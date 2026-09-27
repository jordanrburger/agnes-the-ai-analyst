"""Read-only access to an artifact's content and live data for the Agnes
chat agent, as the caller — the single place that owns authorisation for
this surface (Ask Agnes in Artifacts, phase 1). Later tasks (REST routes,
MCP tools, CLI) are thin adapters over the two functions here; none of them
re-derives a gate this module already applies. Both functions take the
caller's resolved ``level`` (``require_artifact_level``'s stored value, or
``"none"`` for a caller who cannot see the artifact at all) and enforce it
themselves — a route that merely passes it through gets the same 404/403
behaviour the reader host and the main-origin API already give a human.

Both functions return data: ``read_content`` never runs anything, only
formats already-built text. ``read_query`` also never runs SQL directly, but
in ``viewer`` mode a cache miss calls ``LiveDataService.refresh_viewer``,
which DOES run the artifact's queries — as the caller, charged against the
caller's own daily refresh cap — before answering; every guard below
(level, restricted-principal check, viewer hold, audience) runs before that
call is made.
"""

from __future__ import annotations

import hashlib
from typing import Any, Literal

from src.artifacts.errors import ArtifactError
from src.artifacts.export_markdown import SOURCE_CONVERTED, SOURCE_ORIGINAL
from src.artifacts.selectors import text_of_html

#: Clamp bounds for ``limit`` — never zero (an empty page answers nothing
#: useful) and never unbounded (a agent asking for "everything" must still
#: page).
_MIN_LIMIT = 1
_MAX_LIMIT = 200_000


def read_content(
    svc: Any,
    artifact: dict,
    level: str,
    *,
    version: int | None,
    representation: Literal["agent", "source"] = "agent",
    offset: int = 0,
    limit: int = 40000,
    client_key: str | None = None,
) -> dict:
    """One version's text, paged.

    ``level`` gates both representations: anything below Reader (``read``)
    — including ``"none"``, a caller who cannot see the artifact at all —
    answers ``not_found`` (the same existence non-leak
    ``app/artifacts/access.py::require_artifact_level`` uses, never a 403
    that would confirm the artifact exists). ``"agent"`` (the default) is
    what an agent should read to answer a question about the document: the
    author's own Markdown when there is one, else a Markdown conversion of
    the built HTML, else the HTML's plain text — never raw markup an agent
    could mistake for something to execute. ``"source"`` is the retained
    source verbatim (Markdown or HTML) and additionally needs at least
    Editor (``manage``) access, the same bar the export/source routes
    already hold callers to.

    ``client_key`` charges the per-artifact-per-client hourly export counter
    (only the caller of this module knows who "the client" is) — one unit
    per (version, representation) per UTC hour, whatever ``offset`` a page
    asks for (``ArtifactsService.charge_export(once_per=...)``), and only
    once the version is known to exist, so a 404 spends nothing.
    ``version=None`` is resolved to the artifact's head exactly
    once here and passed explicitly downstream, so the content and its
    ``version`` label always name the same version.
    """
    if offset < 0:
        raise ArtifactError("invalid_content", 400, "offset must not be negative")
    limit = max(_MIN_LIMIT, min(int(limit), _MAX_LIMIT))

    from app.artifacts.access import at_least

    if not at_least(level, "read"):
        raise ArtifactError("not_found", 404, "no such artifact")

    artifact_id = artifact["id"]
    number = version if version is not None else artifact.get("head_version")
    if number is None:
        raise ArtifactError("not_found", 404, "this artifact has no published version")

    if representation == "source":
        if not at_least(level, "manage"):
            raise ArtifactError(
                "insufficient_level",
                403,
                "reading the retained source needs Editor access",
                hint="ask the artifact's owner for Editor access, or read the agent representation instead",
            )
        result = svc.read_source(artifact_id, number)
        if result is None:
            raise ArtifactError("not_found", 404, "this version has no retained source")
        content_type, text = result
        representation_name = "source_markdown" if "markdown" in content_type else "source_html"
    else:
        _filename, _content_type, body, kind = svc.export_markdown(artifact_id, number)
        if kind == SOURCE_ORIGINAL:
            text = body
            representation_name = "author_markdown"
        elif kind == SOURCE_CONVERTED:
            text = body
            representation_name = "converted_text"
        else:  # SOURCE_NONE — neither the author's Markdown nor a conversion
            text = text_of_html(svc.read_html_text(artifact_id, number))
            representation_name = "converted_text"

    if client_key:
        svc.charge_export(artifact_id, client_key, once_per=f"v{number}:{representation}")

    total_chars = len(text)
    content = text[offset : offset + limit]
    truncated = offset + limit < total_chars
    sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return {
        "artifact_id": artifact_id,
        "version": number,
        "representation": representation_name,
        "sha256": sha256,
        "total_chars": total_chars,
        "offset": offset,
        "truncated": truncated,
        "content": content,
    }


def read_query(artifact: dict, name: str, *, level: str, viewer: dict, live: Any = None) -> dict:
    """One published query's current result, as ``viewer`` would see it.

    ``level`` gates this the same way ``read_content`` does: anything below
    Reader (``read``) — including ``"none"`` — answers ``not_found`` before
    anything else runs, so an agent whose caller has no access to the
    artifact at all never reaches ``live`` (checked before the mode branch
    below, and before ``live_data_service()`` is even built). Callers pass
    the level ``require_artifact_level`` (or its agent-surface equivalent)
    already resolved.

    Mirrors the reader host's ``/data/{name}`` gate
    (``app/api/artifacts_reader.py::data_snapshot``): a held ``viewer``
    version runs nothing — not the snapshot read, not a refresh — and a
    ``shared`` artifact answers only while its backing account's audience
    still covers the artifact's current sharing.

    The result also reports the query's own health: ``error`` (a
    ``last_error``/``error`` carried by the snapshot or refresh entry, or
    ``None`` when the query is healthy) so an entitlement revocation or a
    warehouse failure reads as "this query failed", never as an
    indistinguishable "zero rows"; ``stale_seconds`` is included only when
    the snapshot itself carries one.
    """
    from app.artifacts.access import at_least

    if not at_least(level, "read"):
        raise ArtifactError("not_found", 404, "no such artifact")

    if live is None:
        from src.artifacts.live_data import live_data_service

        live = live_data_service()

    mode = artifact.get("data_mode") or "none"
    if mode == "none":
        raise ArtifactError("data_disabled", 409, "this artifact does not have live data")

    if mode == "shared":
        from src.artifacts.audience import require_audience

        require_audience(artifact)
        snapshot = live.snapshot(artifact, name)
    elif mode == "viewer":
        from app.auth.session_principal import PRINCIPAL_TYPES

        if isinstance(viewer, PRINCIPAL_TYPES) or not isinstance(viewer, dict):
            # A restricted principal (agent / co-session / data-app viewer)
            # carries no per-user identity ``LiveDataService`` can key a
            # cache on — ``_viewer_id`` answers ``None`` for every one of
            # them, so without this check every restricted caller would
            # share one viewer's cached rows. Same code/shape as
            # ``app/artifacts/access.py::require_person``.
            raise ArtifactError(
                "principal_not_supported",
                403,
                "this action needs a person's own credential, not an agent or shared-session one",
            )

        from src.artifacts.code_review import hold_error, viewer_hold

        hold = viewer_hold(artifact, artifact.get("head_version"))
        if hold is not None:
            raise hold_error(hold)
        snapshot = live.snapshot(artifact, name, viewer=viewer)
        if snapshot is None:
            refreshed = live.refresh_viewer(artifact, viewer=viewer)
            snapshot = (refreshed.get("results") or {}).get(name)
    else:
        raise ArtifactError("data_disabled", 409, f"unsupported data mode {mode!r}")

    if snapshot is None:
        raise ArtifactError("no_snapshot", 404, "no snapshot for this query yet")

    manifest = live.manifest(artifact)
    query = manifest.get(name) if manifest is not None else None
    description = query.description if query is not None else None

    result = {
        "name": name,
        "mode": mode,
        "columns": snapshot.get("columns") or [],
        "rows": snapshot.get("rows") or [],
        "row_count": snapshot.get("row_count") or 0,
        "truncated": bool(snapshot.get("truncated")),
        "refreshed_at": snapshot.get("refreshed_at"),
        "description": description,
        # A failed or entitlement-denied query still answers 200 with rows
        # emptied out (live_data.py's carry-forward / entitlement rules) —
        # without this, that reads indistinguishably from "the query ran
        # and found nothing".
        "error": snapshot.get("last_error") or snapshot.get("error"),
    }
    if "stale_seconds" in snapshot:
        result["stale_seconds"] = snapshot["stale_seconds"]
    return result
