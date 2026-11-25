from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date

from src.ingest.document_preparation import preparation_recipe


@dataclass(frozen=True)
class ExclusionIndex:
    folder_prefixes: tuple[str, ...] = ()
    file_ids: frozenset[str] = frozenset()


def excluded_file(stable_id: str, index: ExclusionIndex) -> bool:
    return stable_id in index.file_ids


@dataclass
class ScopeContext:
    connection_id: str
    source_scope_id: str
    collection_id: str
    anonymize: bool
    exclusions: ExclusionIndex
    zone_routes_by_drive: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    min_modified: date | None = None
    legacy_ctags: Mapping[str, str] = field(default_factory=dict)
    stored_ctag_matches: Callable[[str, str, str], bool] | None = None
    preparation_profile: str = "default"
    preparation_revision: str = ""

    @property
    def preparation_stamp(self) -> str:
        return preparation_stamp(self.preparation_profile, self.preparation_revision)

    def candidate_collection_ids(self, drive_id: str) -> list[str]:
        ids = [self.collection_id]
        ids.extend(collection_id for _prefix, collection_id in self.zone_routes_by_drive.get(drive_id, ()))
        return ids


def preparation_stamp(profile: str, revision: str) -> str:
    recipe = preparation_recipe(profile)
    return f"{recipe}:{revision}" if revision else recipe


def normalize_preparation_stamp(value: str) -> str:
    for device in ("docling-cpu", "docling-cuda"):
        if value == device or value.startswith((device + ":", device + "\n")):
            return "docling" + value[len(device) :]
    return value


def route_collection(path: str, drive_id: str, ctx: ScopeContext) -> str:
    for prefix, collection_id in ctx.zone_routes_by_drive.get(drive_id, ()):
        if path == prefix or path.startswith(prefix + "/"):
            return collection_id
    return ctx.collection_id
