from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, unquote

import sqlalchemy as sa

logger = logging.getLogger(__name__)

ANCHOR_COLLECTION_PREFIX = "anchor_"
ANCHOR_ORIGIN = "graph_anchor"
ANCHOR_FILE_TYPE = "source_record"
ANCHOR_CREATED_BY = "system"
TABLE_ANCHOR_COLLECTION = f"{ANCHOR_COLLECTION_PREFIX}table"
MAX_READABLE_ANCHORS = 10_000
RECORD_CITATION_LABEL = "record"
SEARCH_KEY_SUFFIX = ":record"
CORE_NODE_TYPES = ("table", "metric", "artifact")
CORE_EDGE_TYPES: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("artifact", "uses", "table"),
        ("artifact", "uses", "metric"),
        ("metric", "computed_from", "table"),
    }
)
_SOURCE_PAGES = {
    "artifact": "/artifacts/",
    "metric": "/metric-catalog/",
    "table": "/catalog/t/",
}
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


class RowTextOnTableAnchor(ValueError):
    pass


class InternalTableAnchorRefused(ValueError):
    pass


class OffCoreRelationship(ValueError):
    pass


@dataclass(frozen=True)
class RecordEdge:
    type: str
    dst_kind: str
    dst_id: str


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


def source_search_key(kind: str, name: str) -> str:
    return f"{kind}:{name.casefold().replace(' ', '-')}{SEARCH_KEY_SUFFIX}"


def is_source_node_key(natural_key: str) -> bool:
    kind, separator, rest = natural_key.partition(":")
    if not separator or kind not in _READERS:
        return False
    return rest.startswith("id:") or rest.endswith(SEARCH_KEY_SUFFIX)


def without_source_node_keys(natural_keys: Iterable[str]) -> list[str]:
    return [key for key in natural_keys if not is_source_node_key(key)]


def source_page(kind: str, source_id: str) -> str:
    return f"{_SOURCE_PAGES[kind]}{quote(source_id, safe='')}"


def openable_url(corpus_id: str, source_url: str | None) -> str | None:
    from app.instance_config import get_metric_governance_enabled

    if corpus_id == f"{ANCHOR_COLLECTION_PREFIX}metric" and not get_metric_governance_enabled():
        return None
    return source_url


def source_record_citation(corpus_id: str, source_url: str | None) -> dict[str, str | None] | None:
    if not source_url or not is_anchor_collection(corpus_id):
        return None
    kind = corpus_id[len(ANCHOR_COLLECTION_PREFIX) :]
    page = _SOURCE_PAGES.get(kind)
    if page is None or not source_url.startswith(page):
        return None
    return {
        "kind": kind,
        "id": unquote(source_url[len(page) :]),
        "url": openable_url(corpus_id, source_url),
        "label": RECORD_CITATION_LABEL,
    }


def citation_field(corpus_id: str, source_url: str | None, *, readable: bool) -> dict[str, dict[str, str | None]]:
    citation = source_record_citation(corpus_id, source_url) if readable else None
    return {"source_record": citation} if citation else {}


def document_link_fields(row: Any, record_urls: dict[str, str]) -> dict[str, Any]:
    if not is_anchor_collection(row["corpus_id"]):
        return {"collection_slug": row["collection_slug"]}
    return {"collection_slug": None, "source_url": openable_url(row["corpus_id"], record_urls.get(row["corpus_file_id"]))}


def note_display_name(display_name: dict[str, str], fact_id: str, natural_key: str) -> None:
    if not is_source_node_key(natural_key):
        display_name.setdefault(fact_id, natural_key)


def name_limit_sql(node_type: str | None) -> str:
    return "" if node_type in CORE_NODE_TYPES else "LIMIT 1"


def refuse_off_core_relationship(src_kind: str, edge_type: str, dst_kind: str) -> None:
    if (src_kind, edge_type, dst_kind) not in CORE_EDGE_TYPES:
        raise OffCoreRelationship(f"{src_kind} {edge_type} {dst_kind}")


def _registered_table(conn: Any, table_id: str) -> Any:
    return conn.execute(
        sa.text("SELECT name, source_type FROM table_registry WHERE id = :id"), {"id": table_id}
    ).first()


def refuse_table_anchor(conn: Any, source_id: str, name: str) -> None:
    from connectors.internal.access import is_internal_table

    row = _registered_table(conn, source_id)
    if is_internal_table(source_id) or (row is not None and row.source_type == "internal"):
        raise InternalTableAnchorRefused(source_id)
    if row is None or name != row.name:
        raise RowTextOnTableAnchor(source_id)


def refuse_anchor_target(corpus_id: str) -> None:
    if is_anchor_collection(corpus_id):
        raise ValueError(f"claims cannot move into {corpus_id}")


def refuse_row_text(
    conn: Any, corpus_id: str, corpus_file_id: str, edge_id: str | None, quote_text: str, attrs: dict | None
) -> None:
    if corpus_id != TABLE_ANCHOR_COLLECTION:
        return
    source_id = conn.execute(
        sa.text(
            "SELECT source_stable_id FROM corpus_file_sources "
            "WHERE corpus_file_id = :file_id AND corpus_id = :corpus_id"
        ),
        {"file_id": corpus_file_id, "corpus_id": TABLE_ANCHOR_COLLECTION},
    ).scalar()
    if source_id is None or edge_id is not None or attrs:
        raise RowTextOnTableAnchor(corpus_file_id)
    refuse_table_anchor(conn, source_id, quote_text)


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


def _metric_reader(principal: Any) -> frozenset[str] | None:
    from app.api.metrics import _metric_table_names
    from src.rbac import get_accessible_tables
    from src.repositories import metric_repo, table_registry_repo

    tables = get_accessible_tables(principal)
    if tables is None:
        return None
    allowed = frozenset(tables)
    table_ids = {name: table_id for table_id, name in table_registry_repo().list_name_index()}
    return frozenset(
        metric["id"]
        for metric in metric_repo().list()
        if all(table_ids.get(name) in allowed for name in _metric_table_names(metric))
    )


_READERS: dict[str, Callable[[Any], frozenset[str] | None]] = {
    "artifact": _artifact_reader,
    "metric": _metric_reader,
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
