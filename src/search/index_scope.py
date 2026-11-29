from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from src.search.scope import ReadableSql


class DocumentScope(Protocol):
    @property
    def reaches_nothing(self) -> bool: ...

    def readable_documents(self, alias: str) -> ReadableSql: ...


@dataclass(frozen=True)
class ReadableDocuments:
    text: str
    params: dict[str, Any]


@dataclass(frozen=True)
class OwnerRefScope:
    refs: Mapping[str, frozenset[str] | None]

    @property
    def reaches_nothing(self) -> bool:
        return not any(owners is None or owners for owners in self.refs.values())

    def readable_documents(self, alias: str) -> ReadableDocuments:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        for i, (kind, owners) in enumerate(sorted(self.refs.items())):
            if owners is None:
                clauses.append(f"{alias}_i.kind = :ds_k{i}")
            elif owners:
                clauses.append(f"({alias}_i.kind = :ds_k{i} AND {alias}_i.owner_ref = ANY(:ds_r{i}))")
                params[f"ds_r{i}"] = sorted(owners)
            else:
                continue
            params[f"ds_k{i}"] = kind
        where = " OR ".join(clauses) or "FALSE"
        return ReadableDocuments(f"(SELECT * FROM search_documents {alias}_i WHERE {where}) AS {alias}", params)
