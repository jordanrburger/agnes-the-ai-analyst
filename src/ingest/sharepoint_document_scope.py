from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from connectors.sharepoint.drive_paths import scope_kind
from connectors.sharepoint.listing_reconcile import SCOPE_REL_ROOT_KEY
from connectors.sharepoint.purview_labels import LabelFilterSettings, label_filter_settings
from src.corpus_allowlist import MAX_UPLOAD_BYTES
from src.repositories import file_corpora_repo, source_connections_repo

_GRAPH_ID = re.compile(r"(?!\.+$)[A-Za-z0-9!_.=-]{1,256}")
_TENANT_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_SITE_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.sharepoint\.com")


class SharePointDocumentScopeError(ValueError):
    pass


@dataclass(frozen=True)
class SharePointDocumentScope:
    tenant_id: str
    drive_id: str
    folder_id: str
    collection_id: str
    scope_config: dict[str, Any]
    policy_key: str
    maximum_file_bytes: int
    unsupported_extensions: frozenset[str]


@dataclass(frozen=True)
class _Policy:
    maximum_file_bytes: int
    unsupported_extensions: frozenset[str]
    labels: LabelFilterSettings

    def key(self) -> str:
        policy = (
            self.maximum_file_bytes,
            sorted(self.unsupported_extensions),
            self.labels.mode,
            sorted(self.labels.excluded_label_ids),
            sorted(self.labels.connection_ids),
            self.labels.max_reads_per_run,
            self.labels.on_unreadable,
        )
        return hashlib.sha256(json.dumps(policy, separators=(",", ":")).encode()).hexdigest()


def _policy() -> _Policy:
    from connectors.sharepoint.crawler import _max_file_bytes, _max_file_mb, _unsupported_extensions

    maximum_mb = _max_file_mb()
    maximum_file_bytes = min(_max_file_bytes(maximum_mb), MAX_UPLOAD_BYTES) if maximum_mb else MAX_UPLOAD_BYTES
    return _Policy(maximum_file_bytes, _unsupported_extensions(), label_filter_settings())


def sharepoint_document_policy_key() -> str:
    return _policy().key()


def _mapping(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SharePointDocumentScopeError("The SharePoint source configuration is incomplete")
    return value


def _scope_data(parent: dict[str, Any], source_scope_id: str, policy: _Policy) -> tuple[str, str, str, dict[str, Any]]:
    if (
        parent.get("source_type") != "sharepoint"
        or not _GRAPH_ID.fullmatch(source_scope_id)
        or scope_kind(source_scope_id) != "folder"
    ):
        raise SharePointDocumentScopeError("Select a confirmed SharePoint folder")
    config = _mapping(parent.get("config"))
    scopes = config.get("scopes")
    if not isinstance(scopes, list):
        raise SharePointDocumentScopeError("Select a confirmed SharePoint folder")
    matches = [scope for scope in scopes if isinstance(scope, dict) and scope.get("source_scope_id") == source_scope_id]
    retired = _mapping(config.get("retired_scope_collections", {}))
    if len(matches) != 1 or source_scope_id in retired:
        raise SharePointDocumentScopeError("The SharePoint folder is missing, ambiguous or retired")
    scope = matches[0]
    raw_tenant = config.get("tenant_id")
    tenant = raw_tenant.strip().lower() if isinstance(raw_tenant, str) else ""
    drive_id, original_collection = scope.get("drive_id"), scope.get("collection_id")
    if (
        not _TENANT_ID.fullmatch(tenant)
        or not isinstance(drive_id, str)
        or not _GRAPH_ID.fullmatch(drive_id)
        or not isinstance(original_collection, str)
        or not original_collection
    ):
        raise SharePointDocumentScopeError("The SharePoint folder has no confirmed drive, tenant or Collection")
    crawl = _mapping(_mapping(config.get("extraction", {})).get("crawl", {}))
    zones = config.get("acl_zones", [])
    if not isinstance(zones, list) or any(not isinstance(zone, dict) for zone in zones):
        raise SharePointDocumentScopeError("The SharePoint source has invalid permission zones")
    if (
        any(
            scope.get(key)
            for key in (
                "anonymize",
                "excluded_subtrees",
                "include_excluded_subtrees",
                "audience_classes",
                "min_modified",
            )
        )
        or scope.get("access_mode") not in (None, "manual", "mirrored")
        or bool(crawl.get("min_modified"))
        or any(zone.get("parent_scope_id") == source_scope_id and zone.get("status") == "active" for zone in zones)
        or policy.labels.applies_to(parent["id"])
    ):
        raise SharePointDocumentScopeError("The SharePoint folder has policies this document reader cannot apply")
    return (
        tenant,
        drive_id,
        original_collection,
        {key: value for key, value in scope.items() if key != SCOPE_REL_ROOT_KEY},
    )


def sharepoint_document_eligible_scope_ids(parent: dict[str, Any]) -> frozenset[str] | None:
    from src.ingest.document_source_config import available_document_source_types
    from src.repositories import use_pg

    if not use_pg() or "sharepoint_documents" not in available_document_source_types():
        return None
    scopes = (parent.get("config") or {}).get("scopes")
    if not isinstance(scopes, list):
        return frozenset()
    policy = _policy()
    supported = set()
    for scope in scopes:
        source_scope_id = scope.get("source_scope_id") if isinstance(scope, dict) else None
        if not isinstance(source_scope_id, str):
            continue
        try:
            _scope_data(parent, source_scope_id, policy)
        except SharePointDocumentScopeError:
            continue
        supported.add(source_scope_id)
    return frozenset(supported)


def resolve_sharepoint_document_scope(
    sharepoint_connection_id: str, source_scope_id: str, site_host: str, destination_collection_id: str
) -> SharePointDocumentScope:
    if not _SITE_HOST.fullmatch(site_host):
        raise SharePointDocumentScopeError("Select a SharePoint Online site host")
    parent = source_connections_repo().get(sharepoint_connection_id)
    if parent is None:
        raise SharePointDocumentScopeError("The original SharePoint source is no longer configured")
    policy = _policy()
    tenant, drive_id, collection_id, scope_config = _scope_data(parent, source_scope_id, policy)
    if destination_collection_id == collection_id:
        raise SharePointDocumentScopeError("Select a dedicated Collection for the SharePoint document reader")
    if file_corpora_repo().get(collection_id) is None:
        raise SharePointDocumentScopeError("The original SharePoint Collection is no longer active")
    return SharePointDocumentScope(
        tenant_id=tenant,
        drive_id=drive_id,
        folder_id=source_scope_id,
        collection_id=collection_id,
        scope_config=scope_config,
        policy_key=policy.key(),
        maximum_file_bytes=policy.maximum_file_bytes,
        unsupported_extensions=policy.unsupported_extensions,
    )
