from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

logger = logging.getLogger(__name__)

ANCHOR_COLLECTION_PREFIX = "anchor_"
ANCHOR_ORIGIN = "graph_anchor"
ANCHOR_FILE_TYPE = "source_record"
ANCHOR_CREATED_BY = "system"
MAX_READABLE_ANCHORS = 10_000
DOCUMENT_MODE_REFUSAL = (
    "Source anchors stay off while the SharePoint read model is document: reads on anchor-only relationship "
    "types do not fit the graph's time limit in that mode, so anchored claims are hidden from everyone."
)


class SourceAnchorsDisabled(RuntimeError):
    pass


class UnknownAnchorKind(ValueError):
    pass


class SourceAnchorGrantRefused(ValueError):
    pass


def is_anchor_collection(corpus_id: str) -> bool:
    return corpus_id.startswith(ANCHOR_COLLECTION_PREFIX)


def without_anchor_collections(corpus_ids: Iterable[str]) -> frozenset[str]:
    return frozenset(c for c in corpus_ids if not is_anchor_collection(c))


def not_anchor_sql(column: str) -> str:
    return f"NOT starts_with({column}, '{ANCHOR_COLLECTION_PREFIX}')"


def anchor_collection_id(kind: str) -> str:
    if kind not in _READERS:
        raise UnknownAnchorKind(kind)
    return f"{ANCHOR_COLLECTION_PREFIX}{kind}"


def anchors_enabled() -> bool:
    from app.switches import switch_value
    from src.sharepoint_access import read_model

    return bool(switch_value("graph_source_anchors")) and read_model.current() != "document"


def refuse_anchor_grant(resource_type: str, resource_id: str) -> None:
    if resource_type == "collection" and is_anchor_collection(resource_id):
        raise SourceAnchorGrantRefused(resource_id)


def source_node_key(kind: str, source_id: str) -> str:
    return f"{kind}:id:{source_id}"


def _artifact_reader(principal: Any) -> frozenset[str] | None:
    from app import instance_config
    from app.artifacts.access import readable_artifact_ids

    if not instance_config.artifacts_config().get("enabled"):
        return frozenset()
    return readable_artifact_ids(principal)


def _table_reader(principal: Any) -> frozenset[str] | None:
    from src.rbac import get_accessible_tables

    tables = get_accessible_tables(principal)
    return None if tables is None else frozenset(tables)


_READERS: dict[str, Callable[[Any], frozenset[str] | None]] = {
    "artifact": _artifact_reader,
    "table": _table_reader,
}


def read_kind(kind: str, principal: Any) -> frozenset[str] | None:
    reader = _READERS.get(kind)
    if reader is None:
        return frozenset()
    try:
        return reader(principal)
    except Exception:
        logger.exception("source anchor reader failed for kind %s; hiding its claims", kind)
        return frozenset()


@dataclass(frozen=True)
class AnchorReads:
    exist: bool = True
    file_ids: frozenset[str] = frozenset()
    all_collections: frozenset[str] = frozenset()
    every_kind_all: bool = False
    disabled: bool = False

    @property
    def digest(self) -> str:
        joined = "\n".join([*sorted(self.all_collections), "", *sorted(self.file_ids)])
        return hashlib.sha256(joined.encode("utf-8")).hexdigest()


NO_ANCHORS = AnchorReads(exist=False, every_kind_all=True)
HIDE_ANCHORS = AnchorReads(disabled=True)


class SourceAnchorGate:
    def __init__(self, principal: Any, conn: Any = None) -> None:
        self._principal = principal
        self._conn = conn
        self._reads: AnchorReads | None = None

    @property
    def reads(self) -> AnchorReads:
        if self._reads is None:
            self._reads = self._resolve()
        return self._reads

    def _on_connection(self, query: Callable[[Any], Any]) -> Any:
        if self._conn is not None:
            return query(self._conn)
        from src.db_pg import get_engine

        with get_engine().connect() as own:
            return query(own)

    def _resolve(self) -> AnchorReads:
        try:
            return self._resolve_reads()
        except Exception:
            logger.exception("source anchor check failed; hiding anchored claims")
            return HIDE_ANCHORS

    def _resolve_reads(self) -> AnchorReads:
        collections = self._on_connection(_anchor_collections)
        if not collections:
            return NO_ANCHORS
        if not anchors_enabled():
            return HIDE_ANCHORS
        prefix = len(ANCHOR_COLLECTION_PREFIX)
        answers = {corpus_id: read_kind(corpus_id[prefix:], self._principal) for corpus_id in collections}
        wanted = {corpus_id: source_ids for corpus_id, source_ids in answers.items() if source_ids}
        file_ids = self._on_connection(lambda conn: _anchor_files(conn, wanted)) if wanted else set()
        if len(file_ids) > MAX_READABLE_ANCHORS:
            logger.warning(
                "caller can read more than %d source anchors; hiding their anchored claims", MAX_READABLE_ANCHORS
            )
            file_ids = set()
        return AnchorReads(
            file_ids=frozenset(file_ids),
            all_collections=frozenset(c for c, answer in answers.items() if answer is None),
            every_kind_all=all(answer is None for answer in answers.values()),
        )


def _anchor_collections(conn: Any) -> list[str]:
    query = sa.text(f"SELECT id FROM file_corpora WHERE starts_with(id, '{ANCHOR_COLLECTION_PREFIX}')")
    return [row[0] for row in conn.execute(query).all()]


def _anchor_files(conn: Any, wanted: dict[str, frozenset[str]]) -> set[str]:
    query = sa.text(
        "SELECT corpus_file_id FROM corpus_file_sources "
        "WHERE corpus_id = :corpus_id AND source_stable_id = ANY(:source_ids) LIMIT :limit"
    )
    file_ids: set[str] = set()
    for corpus_id, source_ids in wanted.items():
        rows = conn.execute(
            query, {"corpus_id": corpus_id, "source_ids": sorted(source_ids), "limit": MAX_READABLE_ANCHORS + 1}
        ).all()
        file_ids.update(row[0] for row in rows)
    return file_ids
