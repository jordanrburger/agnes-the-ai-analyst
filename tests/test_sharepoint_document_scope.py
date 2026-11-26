from __future__ import annotations

from types import SimpleNamespace

import pytest

from connectors.sharepoint import crawler
from connectors.sharepoint.purview_labels import LabelFilterSettings
from src.ingest import sharepoint_document_scope as resolver

_PARENT = "sharepoint-parent"
_GROUPED_FOLDER = "confirmed-folder"
_HOST = "example.sharepoint.com"
_ORIGINAL = "col_original"
_DESTINATION = "col_dedicated"
_TENANT = "abcdef12-3456-4123-9876-123456789abc"


@pytest.fixture
def connection(monkeypatch):
    scope = {
        "source_scope_id": _GROUPED_FOLDER,
        "drive_id": "b!library",
        "collection_id": _ORIGINAL,
        "anonymize": False,
        "rel_root": "Documents/Before rename",
        "display_path": "Documents / Reports",
    }
    parent = {"id": _PARENT, "source_type": "sharepoint", "config": {"tenant_id": _TENANT.upper(), "scopes": [scope]}}
    monkeypatch.setattr(resolver, "source_connections_repo", lambda: SimpleNamespace(get=lambda _: parent))
    monkeypatch.setattr(resolver, "file_corpora_repo", lambda: SimpleNamespace(get=lambda _: {"id": _ORIGINAL}))
    monkeypatch.setattr(crawler, "_max_file_mb", lambda: 12)
    monkeypatch.setattr(crawler, "_unsupported_extensions", lambda: frozenset({"epub", "xlsm"}))
    monkeypatch.setattr(
        resolver, "label_filter_settings", lambda: LabelFilterSettings("off", frozenset(), frozenset(), 0, "keep")
    )
    return parent, scope


def test_sharepoint_resolver_returns_canonical_authority_and_live_preparation_policy(connection, monkeypatch):
    parent, scope = connection
    first = resolver.resolve_sharepoint_document_scope(_PARENT, _GROUPED_FOLDER, _HOST, _DESTINATION)
    assert (first.tenant_id, first.drive_id, first.folder_id, first.collection_id) == (
        _TENANT,
        "b!library",
        _GROUPED_FOLDER,
        _ORIGINAL,
    )
    assert first.scope_config == {key: value for key, value in scope.items() if key != "rel_root"}
    assert first.policy_key == resolver.sharepoint_document_policy_key()
    assert first.maximum_file_bytes == 12 * 1024 * 1024
    assert first.unsupported_extensions == {"epub", "xlsm"}

    scope["rel_root"] = "Documents/After rename"
    parent["config"]["acl_sync_last_run"] = {"ok": True}
    assert resolver.resolve_sharepoint_document_scope(_PARENT, _GROUPED_FOLDER, _HOST, _DESTINATION) == first
    monkeypatch.setattr(crawler, "_unsupported_extensions", lambda: frozenset({"pdf", "epub", "xlsm"}))
    assert resolver.sharepoint_document_policy_key() != first.policy_key


@pytest.mark.parametrize(
    "condition", ["anonymized", "excluded", "audience", "zones", "age", "labels", "duplicate", "retired", "deleted"]
)
def test_sharepoint_resolver_refuses_unhonored_current_scope_policy(connection, monkeypatch, condition):
    parent, scope = connection
    if condition == "anonymized":
        scope["anonymize"] = True
    elif condition == "excluded":
        scope["excluded_subtrees"] = [{"item_id": "restricted", "kind": "file"}]
    elif condition == "audience":
        scope["audience_classes"] = [{"name": "restricted", "group_ids": ["readers"]}]
    elif condition == "zones":
        parent["config"]["acl_zones"] = [{"parent_scope_id": _GROUPED_FOLDER, "status": "active"}]
    elif condition == "age":
        parent["config"]["extraction"] = {"crawl": {"min_modified": "2026-01-01"}}
    elif condition == "labels":
        monkeypatch.setattr(
            resolver,
            "label_filter_settings",
            lambda: LabelFilterSettings("enforce", frozenset(), frozenset({_PARENT}), 0, "skip"),
        )
    elif condition == "duplicate":
        parent["config"]["scopes"].append(dict(scope))
    elif condition == "retired":
        parent["config"]["retired_scope_collections"] = {_GROUPED_FOLDER: {"collection_id": _ORIGINAL}}
    else:
        monkeypatch.setattr(resolver, "file_corpora_repo", lambda: SimpleNamespace(get=lambda _: None))
    with pytest.raises(resolver.SharePointDocumentScopeError):
        resolver.resolve_sharepoint_document_scope(_PARENT, _GROUPED_FOLDER, _HOST, _DESTINATION)


def test_eligibility_omits_the_optional_surface_until_instance_allows_it(connection, monkeypatch):
    from src import repositories
    from src.ingest import document_source_config

    parent, _scope = connection
    monkeypatch.setattr(repositories, "use_pg", lambda: True)
    monkeypatch.setattr(document_source_config, "available_document_source_types", lambda: [])
    assert resolver.sharepoint_document_eligible_scope_ids(parent) is None
    monkeypatch.setattr(document_source_config, "available_document_source_types", lambda: ["sharepoint_documents"])
    assert resolver.sharepoint_document_eligible_scope_ids(parent) == {_GROUPED_FOLDER}
