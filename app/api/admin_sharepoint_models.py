from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from src.ingest.document_preparation import PreparationProfile


class AudienceClassIn(BaseModel):
    """One per-scope audience-class row (2026-08-30 plan, Task 8; spec
    §4.1-4.3) — ``name`` is the tag Slice 4b's ``claims.audience`` column
    will carry (same identifier pattern that column's ingest validation
    uses), ``group_ids`` is the set of Agnes groups whose membership defines
    "holds this class". Order carries no ordinal field of its own — position
    in ``ConfirmScopeBody.audience_classes``'s list IS the privilege rank."""

    name: str = Field(..., min_length=1, pattern=r"^[a-z0-9_-]{1,64}$")
    group_ids: list[str] = Field(default_factory=list)


class ConfirmScopeBody(BaseModel):
    source_scope_id: str = Field(..., min_length=1)
    display_path: str = Field(..., min_length=1)
    anonymize: bool = False
    preparation_profile: PreparationProfile | None = None
    access_mode: Literal["manual", "mirrored"] = "manual"
    drive_id: str | None = None
    group_ids: list[str] | None = None
    include_excluded_subtrees: bool = False
    audience_classes: list[AudienceClassIn] | None = None
    min_modified: str | None = None


class ScopeCollectionRef(BaseModel):
    """The collection a scope maps to — same trio ``_scope_out`` projects."""

    id: str
    slug: str
    name: str


class ScopeRemovalOut(BaseModel):
    """What untick did to the scope's collection (see :func:`remove_scope`):
    ``collection_kept=True`` carries the kept collection's ref so the wizard
    can point the admin at the Library for the deliberate delete; ``False``
    means it was empty and tidied away (or already gone)."""

    collection_kept: bool
    collection: ScopeCollectionRef | None = None


class SharePointTreeItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    name: str | None = None
    web_url: str | None = None
    drive_type: str | None = None
    is_folder: bool | None = None
    child_count: int | None = None
    unique_permissions: bool | None = None


class SharePointTreeLevel(BaseModel):
    model_config = ConfigDict(extra="allow")

    level: Literal["sites", "drives", "items"]
    site_id: str | None = None
    drive_id: str | None = None
    item_id: str | None = None
    items: list[SharePointTreeItem]


class SharePointFolderMatch(BaseModel):
    model_config = ConfigDict(extra="allow")

    item_id: str
    drive_id: str | None = None
    display_path: str | None = None


class SharePointSearchSkip(BaseModel):
    model_config = ConfigDict(extra="allow")

    scope: str
    reason: str | None = None
    site_name: str | None = None
    display_path: str | None = None


class SharePointTreeSearch(BaseModel):
    model_config = ConfigDict(extra="allow")

    matches: list[SharePointFolderMatch]
    visited: int
    truncated: bool
    skipped: list[SharePointSearchSkip] = []
    hint: str | None = None


class ScopeMinModified(BaseModel):
    value: str | None = None
    source: str | None = None
    own_value: str | None = None


class SharePointScope(BaseModel):
    model_config = ConfigDict(extra="allow")

    source_scope_id: str | None = None
    display_path: str | None = None
    anonymize: bool = False
    preparation_profile: PreparationProfile = "default"
    anonymization_declared: bool = False
    collection_id: str | None = None
    collection: ScopeCollectionRef | None = None
    group_ids: list[str] = []
    no_group_warning: bool = False
    access_mode: str | None = None
    drive_id: str | None = None
    include_excluded_subtrees: bool = False
    min_modified: ScopeMinModified | None = None
    tiered: bool = False
    document_reader_eligible: bool | None = None


class SharePointScopes(BaseModel):
    model_config = ConfigDict(extra="allow")

    items: list[SharePointScope]
    zones: list[dict[str, Any]] = []


TREE_RESPONSE: dict[str, Any] = {
    "response_model": SharePointTreeLevel,
    "response_model_exclude_unset": True,
}
SEARCH_RESPONSE: dict[str, Any] = {
    "response_model": SharePointTreeSearch,
    "response_model_exclude_unset": True,
}
SCOPES_RESPONSE: dict[str, Any] = {
    "response_model": SharePointScopes,
    "response_model_exclude_unset": True,
}
SCOPE_RESPONSE: dict[str, Any] = {
    "response_model": SharePointScope,
    "response_model_exclude_unset": True,
}
