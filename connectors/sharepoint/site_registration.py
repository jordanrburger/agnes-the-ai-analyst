from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Sequence

from connectors.sharepoint.drive_paths import scope_kind

logger = logging.getLogger(__name__)

SWITCH = "sharepoint_site_registration"
CONFIG_KEY = "site_registration"
SCOPE_MARKER = "registration"
LEDGER_KEY = "purged"
LEDGER_DAYS = 7
REVOKED_STATUSES = frozenset({403, 404})
_PURGE_BATCH = 200


class SiteCollectionShared(RuntimeError):
    def __init__(self, collection_id: str):
        super().__init__(f"collection {collection_id!r} also holds another scope's documents")
        self.collection_id = collection_id


@dataclass
class PurgeResult:
    source_scope_id: str
    collection_id: Optional[str]
    files_purged: int = 0


@dataclass
class RevokedCheck:
    purged: List[Dict[str, Any]] = field(default_factory=list)
    held: List[Dict[str, Any]] = field(default_factory=list)
    kept: List[Dict[str, Any]] = field(default_factory=list)

    def report(self) -> Dict[str, Any]:
        return {"purged": self.purged, "held": self.held, "kept": self.kept}


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def registration_config(connection: Dict[str, Any]) -> Dict[str, List[str]]:
    raw = (connection.get("config") or {}).get(CONFIG_KEY)
    raw = raw if isinstance(raw, dict) else {}

    def _ids(value: Any) -> List[str]:
        return [str(item) for item in value if isinstance(item, str) and item] if isinstance(value, list) else []

    return {
        "service_account_ids": _ids(raw.get("service_account_ids")),
        "group_ids": _ids(raw.get("group_ids")),
    }


def is_registered(scope: Dict[str, Any]) -> bool:
    return isinstance(scope.get(SCOPE_MARKER), dict)


def registered_sites(connection: Dict[str, Any]) -> List[Dict[str, Any]]:
    scopes = (connection.get("config") or {}).get("scopes")
    if not isinstance(scopes, list):
        return []
    return [s for s in scopes if isinstance(s, dict) and is_registered(s)]


def site_out(scope: Dict[str, Any]) -> Dict[str, Any]:
    registration = scope.get(SCOPE_MARKER) or {}
    return {
        "site_id": scope.get("source_scope_id"),
        "name": scope.get("display_path"),
        "site_url": registration.get("site_url"),
        "collection_id": scope.get("collection_id"),
        "registered_at": registration.get("registered_at"),
    }


def remember_drive_ids(connection_id: str, scope: Dict[str, Any], drive_ids: Sequence[str]) -> None:
    if not is_registered(scope):
        return
    wanted = sorted({str(d) for d in drive_ids if d})
    registration = scope[SCOPE_MARKER]
    if sorted(registration.get("drive_ids") or []) == wanted:
        return
    from src.repositories import source_connections_repo

    source_scope_id = scope.get("source_scope_id")

    def _with_drive_ids(rows: Any) -> Optional[List[Any]]:
        if not isinstance(rows, list):
            return None
        changed = False
        for row in rows:
            if isinstance(row, dict) and row.get("source_scope_id") == source_scope_id and is_registered(row):
                if sorted(row[SCOPE_MARKER].get("drive_ids") or []) != wanted:
                    row[SCOPE_MARKER] = {**row[SCOPE_MARKER], "drive_ids": wanted}
                    changed = True
        return rows if changed else None

    source_connections_repo().config_transform_key(connection_id, "scopes", _with_drive_ids)
    registration["drive_ids"] = wanted


def mark_granted(connection_id: str, source_scope_id: str) -> None:
    from src.repositories import source_connections_repo

    stamp = datetime.now(UTC).isoformat()

    def _granted(rows: Any) -> Optional[List[Any]]:
        if not isinstance(rows, list):
            return None
        changed = False
        for row in rows:
            if isinstance(row, dict) and row.get("source_scope_id") == source_scope_id and is_registered(row):
                if not row[SCOPE_MARKER].get("granted_at"):
                    row[SCOPE_MARKER] = {**row[SCOPE_MARKER], "granted_at": stamp}
                    changed = True
        return rows if changed else None

    source_connections_repo().config_transform_key(connection_id, "scopes", _granted)


def scope_state_keys(scope: Dict[str, Any]) -> List[str]:
    scope_id = str(scope.get("source_scope_id") or "")
    kind = scope_kind(scope_id) if scope_id else ""
    if kind == "drive":
        return [scope_id]
    if kind == "folder" and scope.get("drive_id"):
        return [f"{scope['drive_id']}:{scope_id}"]
    return [str(d) for d in (scope.get(SCOPE_MARKER) or {}).get("drive_ids") or []]


def purge_collection_files(
    collection_id: str,
    *,
    trigger: str,
    sharepoint_only: bool = False,
    proceed: Optional[Callable[[], bool]] = None,
) -> int:
    from app.api.collections import (
        _corpus_file_write_lock,
        _purge_file_row_with_event,
        _resolve_source_stable_id,
        _sweep_facts_orphans_after_delete,
    )
    from src.repositories import corpus_files_repo

    files = corpus_files_repo()
    purged = 0
    while True:
        seen: set = set()
        kept = 0
        swept = 0
        while True:
            batch = [
                row
                for row in files.list_for_corpus(collection_id, limit=_PURGE_BATCH, offset=kept)
                if row["id"] not in seen
            ]
            if not batch or (proceed is not None and not proceed()):
                break
            for listed in batch:
                seen.add(listed["id"])
                if sharepoint_only and listed.get("sp_origin") != "sharepoint":
                    kept += 1
                    continue
                source_stable_id = _resolve_source_stable_id(listed["id"])
                with _corpus_file_write_lock:
                    row = files.get(listed["id"])
                    if row is None or row.get("corpus_id") != collection_id:
                        continue
                    _purge_file_row_with_event(collection_id, row, source_stable_id=source_stable_id)
                swept += 1
        purged += swept
        if not swept:
            break
    if purged:
        _sweep_facts_orphans_after_delete(trigger=trigger)
    return purged


def _owned_by(key: str, drive_ids: Sequence[str]) -> bool:
    return any(key == drive_id or key.startswith(f"{drive_id}:") for drive_id in drive_ids)


def _drop_drive_state(connection_id: str, drive_ids: Sequence[str]) -> None:
    from connectors.sharepoint import state_store
    from connectors.sharepoint.crawler import _state_lock, load_state, save_state

    if not drive_ids:
        return
    dropped_shards = False
    for kind in state_store.list_kinds(connection_id, "crawl:"):
        if _owned_by(kind[len("crawl:") :], drive_ids):
            state_store.delete(kind, connection_id)
            dropped_shards = True
    with _state_lock:
        state = load_state(connection_id)
        changed = dropped_shards
        links = state.get("delta_links")
        if isinstance(links, dict):
            for key in [k for k in links if _owned_by(str(k), drive_ids)]:
                links.pop(key, None)
                changed = True
        for queue in ("failed_items", "empty_items"):
            items = state.get(queue)
            if isinstance(items, dict):
                for key in [
                    k
                    for k, entry in items.items()
                    if isinstance(entry, dict) and _owned_by(str(entry.get("state_key") or ""), drive_ids)
                ]:
                    items.pop(key, None)
                    changed = True
        if changed:
            state.pop("shard_plan", None)
            save_state(connection_id, state)


def _fresh(entries: Any, now: datetime) -> List[Dict[str, Any]]:
    if not isinstance(entries, list):
        return []
    cutoff = now - timedelta(days=LEDGER_DAYS)
    kept = []
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("collection_id"):
            continue
        try:
            purged_at = datetime.fromisoformat(str(entry.get("purged_at")))
        except ValueError:
            continue
        if purged_at.tzinfo is None:
            purged_at = purged_at.replace(tzinfo=UTC)
        if purged_at >= cutoff:
            kept.append(entry)
    return kept


def _ledger(connection: Dict[str, Any], now: datetime) -> List[Dict[str, Any]]:
    raw = (connection.get("config") or {}).get(CONFIG_KEY)
    return _fresh(raw.get(LEDGER_KEY) if isinstance(raw, dict) else None, now)


def _write_ledger(connection_id: str, change: Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]) -> None:
    from src.repositories import source_connections_repo

    def _apply(current: Any) -> Optional[Dict[str, Any]]:
        registration = dict(current) if isinstance(current, dict) else {}
        before = registration.get(LEDGER_KEY)
        after = change(_fresh(before, datetime.now(UTC)))
        if after == (before if isinstance(before, list) else []):
            return None
        registration[LEDGER_KEY] = after
        return registration

    source_connections_repo().config_transform_key(connection_id, CONFIG_KEY, _apply)


def _record_purge(connection_id: str, entry: Dict[str, Any]) -> None:
    _write_ledger(
        connection_id,
        lambda entries: [*[e for e in entries if e.get("collection_id") != entry["collection_id"]], entry],
    )


def sweep_purged_leftovers(connection_id: str) -> int:
    from src.repositories import source_connections_repo

    _write_ledger(connection_id, lambda entries: entries)
    connection = source_connections_repo().get(connection_id) or {}
    ledger = _ledger(connection, datetime.now(UTC))
    if not ledger:
        return 0
    live = {
        str(s.get("source_scope_id"))
        for s in (connection.get("config") or {}).get("scopes") or []
        if isinstance(s, dict)
    }
    swept = 0
    for entry in ledger:
        try:
            if str(entry.get("source_scope_id")) not in live:
                _drop_drive_state(connection_id, list(entry.get("drive_ids") or []))
            swept += purge_collection_files(str(entry["collection_id"]), trigger="sharepoint_site_purge_sweep")
        except Exception:
            logger.warning("sharepoint site purge: leftover sweep failed for %s", entry["collection_id"], exc_info=True)
    return swept


def purge_site(connection_id: str, source_scope_id: str, *, trigger: str) -> Optional[PurgeResult]:
    from app.api.admin_sharepoint import _collection_still_referenced
    from app.api.collections import _schedule_derived_purge
    from app.resource_types import ResourceType
    from src.repositories import file_corpora_repo, resource_grants_repo, source_connections_repo

    connection = source_connections_repo().get(connection_id)
    if connection is None:
        return None
    scope = next(
        (
            s
            for s in (connection.get("config") or {}).get("scopes") or []
            if isinstance(s, dict) and s.get("source_scope_id") == source_scope_id
        ),
        None,
    )
    if scope is None:
        return None
    collection_id = scope.get("collection_id")
    if collection_id and _collection_still_referenced(
        collection_id, exclude_connection_id=connection_id, exclude_source_scope_id=source_scope_id
    ):
        raise SiteCollectionShared(collection_id)

    def _without_scope(rows: Any) -> Optional[List[Any]]:
        if not isinstance(rows, list):
            return None
        remaining = [r for r in rows if not (isinstance(r, dict) and r.get("source_scope_id") == source_scope_id)]
        return remaining if len(remaining) != len(rows) else None

    def _without_tombstone(retired: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(retired, dict) or source_scope_id not in retired:
            return None
        return {k: v for k, v in retired.items() if k != source_scope_id}

    connections = source_connections_repo()
    connections.config_transform_key(connection_id, "scopes", _without_scope)
    connections.config_transform_key(connection_id, "retired_scope_collections", _without_tombstone)

    result = PurgeResult(source_scope_id=source_scope_id, collection_id=collection_id)
    if not collection_id:
        return result
    resource_grants_repo().delete_by_resource(ResourceType.COLLECTION.value, collection_id)
    corpora = file_corpora_repo()
    if corpora.get(collection_id) is not None:
        corpora.soft_delete(collection_id)
    _schedule_derived_purge(collection_id)
    drive_ids = list((scope.get(SCOPE_MARKER) or {}).get("drive_ids") or [])
    _drop_drive_state(connection_id, drive_ids)
    _record_purge(
        connection_id,
        {
            "collection_id": collection_id,
            "source_scope_id": source_scope_id,
            "drive_ids": drive_ids,
            "purged_at": datetime.now(UTC).isoformat(),
        },
    )
    result.files_purged = purge_collection_files(collection_id, trigger=trigger)
    return result


async def _confirmed_revoked(token: str, site_url: str) -> Optional[int]:
    from urllib.parse import unquote, urlsplit

    from connectors.sharepoint.graph_client import SharePointGraphError, get_site_by_path

    parts = urlsplit(site_url)
    host = parts.netloc.lower()
    path = "/".join(unquote(seg) for seg in parts.path.split("/") if seg)
    if not host:
        return None
    try:
        await get_site_by_path(token, host, path)
    except SharePointGraphError as exc:
        return exc.status_code if exc.status_code in REVOKED_STATUSES else None
    return None


async def purge_revoked_sites(
    connection: Dict[str, Any], failed_scopes: Sequence[Dict[str, Any]], *, scopes_attempted: int
) -> Optional[RevokedCheck]:
    from connectors.sharepoint.graph_client import SharePointGraphError, get_app_token
    from connectors.sharepoint.settings import resolve_sharepoint_settings
    from src.audit_helpers import log_safe

    candidates = [s for s in failed_scopes if is_registered(s) and (s.get(SCOPE_MARKER) or {}).get("site_url")]
    if not candidates or not enabled():
        return None
    connection_id = str(connection["id"])
    check = RevokedCheck()
    try:
        settings = resolve_sharepoint_settings(connection)
        token = await get_app_token(
            settings.tenant_id, settings.client_id, settings.private_key, client_secret=settings.client_secret
        )
    except Exception as exc:
        logger.warning("sharepoint site purge: no Graph token to confirm revoked grants (%s)", exc)
        check.kept = [{"site_id": s.get("source_scope_id"), "reason": "lookup_unavailable"} for s in candidates]
        return check

    confirmed: List[tuple] = []
    for scope in candidates:
        site_id = scope.get("source_scope_id")
        try:
            status = await _confirmed_revoked(token, str(scope[SCOPE_MARKER]["site_url"]))
        except (SharePointGraphError, OSError) as exc:
            logger.warning("sharepoint site purge: lookup of %s failed (%s)", site_id, exc)
            status = None
        if status is None:
            check.kept.append({"site_id": site_id, "reason": "lookup_not_refused"})
        else:
            confirmed.append((scope, status))

    if confirmed and len(confirmed) == scopes_attempted and scopes_attempted > 1:
        check.held = [{"site_id": s.get("source_scope_id"), "status": status} for s, status in confirmed]
        logger.warning(
            "sharepoint site purge: every site on connection %s was refused this run; holding %d purges",
            connection_id,
            len(confirmed),
        )
        log_safe(
            action="sharepoint_site.revoked_purge_held",
            resource=f"source_connection:{connection_id}",
            params={"sites": len(confirmed)},
            result="error",
            client_kind="scheduler",
        )
        return check

    for scope, status in confirmed:
        site_id = str(scope.get("source_scope_id"))
        try:
            result = purge_site(connection_id, site_id, trigger="sharepoint_site_revoked")
        except SiteCollectionShared as exc:
            check.held.append({"site_id": site_id, "status": status, "reason": "collection_shared"})
            logger.warning("sharepoint site purge: %s not purged (%s)", site_id, exc)
            continue
        if result is None:
            continue
        check.purged.append(
            {
                "site_id": site_id,
                "status": status,
                "collection_id": result.collection_id,
                "files_purged": result.files_purged,
            }
        )
        resource = (
            f"file_corpus:{result.collection_id}" if result.collection_id else f"source_connection:{connection_id}"
        )
        log_safe(
            action="sharepoint_site.revoked_purge",
            resource=resource,
            params={
                "connection_id": connection_id,
                "site_id": site_id,
                "graph_status": status,
                "files_purged": result.files_purged,
            },
            result="success",
            client_kind="scheduler",
        )
    return check


def remember_site_drive_ids(connection_id: str, scope: Dict[str, Any], targets: Sequence[Any]) -> None:
    if not is_registered(scope):
        return
    try:
        remember_drive_ids(connection_id, scope, [t.drive_id for t in targets])
    except Exception:
        logger.warning(
            "sharepoint crawl: could not store the drives of registered site %s",
            scope.get("source_scope_id"),
            exc_info=True,
        )


async def check_revoked_after_crawl(
    connection: Dict[str, Any], scopes: Sequence[Dict[str, Any]], scope_errors: Sequence[Dict[str, Any]]
) -> Optional[RevokedCheck]:
    failed_ids = {str(e.get("scope")) for e in scope_errors if isinstance(e, dict)}
    registered = [s for s in scopes if is_registered(s)]
    failed = [s for s in registered if str(s.get("source_scope_id")) in failed_ids]
    if not failed:
        return None
    try:
        return await purge_revoked_sites(connection, failed, scopes_attempted=len(registered))
    except Exception:
        logger.warning("sharepoint crawl: revoked-site check failed for %s", connection.get("id"), exc_info=True)
        return None


def report_fields(check: Optional[RevokedCheck]) -> Dict[str, Any]:
    return {"site_purges": check.report()} if check is not None else {}


def sweep_purged_site_leftovers(connection_id: str) -> None:
    try:
        if enabled():
            sweep_purged_leftovers(connection_id)
    except Exception:
        logger.warning("sharepoint crawl: purged-site sweep failed for %s", connection_id, exc_info=True)
