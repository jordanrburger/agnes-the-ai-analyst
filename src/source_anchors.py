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
SEARCH_KEY_SUFFIX = ":~"
CORE_NODE_TYPES = ("table", "metric", "artifact", "organisation", "skill", "memory")
SKILLS_AND_MEMORY = frozenset({"skill", "memory"})
MEMORY_ANCHOR_COLLECTION = f"{ANCHOR_COLLECTION_PREFIX}memory"
ORGANISATION_ANCHOR_COLLECTION = f"{ANCHOR_COLLECTION_PREFIX}organisation"
PLUGIN_SKILL_PREFIX = "curated/"
STORE_SKILL_PREFIX = "flea/"
MEMORY_NAME_LENGTH = 80
UNTRACKED_DEPENDENTS: tuple[tuple[str, str, str], ...] = (
    (
        "data_app",
        "Data apps",
        "Data apps don't declare which tables or metrics they read, so the graph can't show whether one depends on "
        "this. Report it as unknown, not as none.",
    ),
    (
        "pipeline",
        "Pipelines",
        "Pipelines that run outside Agnes, such as the warehouse's own jobs, aren't visible to Agnes, so the graph "
        "can't show whether one depends on this. Report it as unknown, not as none.",
    ),
)
DEPENDED_ON_TYPES = frozenset({"table", "metric"})
CORE_EDGE_TYPES: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("artifact", "uses", "table"),
        ("artifact", "uses", "metric"),
        ("metric", "computed_from", "table"),
        ("skill", "mentions", "table"),
        ("skill", "mentions", "metric"),
        ("memory", "mentions", "table"),
        ("memory", "mentions", "metric"),
        ("skill", "mentions", "organisation"),
        ("memory", "mentions", "organisation"),
    }
)
_SOURCE_PAGES = {
    "artifact": "/artifacts/",
    "metric": "/metric-catalog/",
    "table": "/catalog/t/",
    "skill": "/marketplace/",
    "memory": "/memory/items#",
    "organisation": "/catalog/t/",
}
SOURCE_NODE_KEY_PATTERN = "^(" + "|".join(sorted(_SOURCE_PAGES)) + "):id:"
_SAFE_IN_PAGE = {"skill": "/"}
_CITATION_LABELS = {"memory": "memory"}
DOCUMENT_MODE_REFUSAL = (
    "Source anchors stay off while the SharePoint read model is document, unless "
    "graph.source_anchors_document_mode is on too: until then anchored claims are hidden from everyone."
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


class NotOrganisationalMemory(ValueError):
    pass


class OrganisationListRefused(ValueError):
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

    if not switch_value("graph_source_anchors"):
        return False
    return read_model.current() != "document" or bool(switch_value("graph_source_anchors_document_mode"))


def with_untracked_dependents(result: dict[str, Any]) -> dict[str, Any]:
    from app.switches import switch_value

    if not switch_value("graph_record_unknown_sources"):
        return result
    nodes = result.get("nodes") or []
    if not any(isinstance(node, dict) and node.get("type") in DEPENDED_ON_TYPES for node in nodes):
        return result
    return {
        **result,
        "not_tracked": [
            {"kind": kind, "label": label, "dependents": "unknown", "reason": reason}
            for kind, label, reason in UNTRACKED_DEPENDENTS
        ],
    }


def skills_and_memory_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("graph_record_skills_memory"))


def kind_writable(kind: str) -> bool:
    from src.organisation_list import organisations_enabled

    if kind == "organisation" and not organisations_enabled():
        return False
    return anchors_enabled() and (kind not in SKILLS_AND_MEMORY or skills_and_memory_enabled())


def plugin_skill_source_id(marketplace_id: str, plugin: str, skill: str) -> str:
    return f"{PLUGIN_SKILL_PREFIX}{marketplace_id}/{plugin}/skill/{skill}"


def plugin_skill_prefix(marketplace_id: str, plugin: str) -> str:
    return f"{PLUGIN_SKILL_PREFIX}{marketplace_id}/{plugin}/"


def store_skill_source_id(entity_id: str) -> str:
    return f"{STORE_SKILL_PREFIX}{entity_id}"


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
    return f"{_SOURCE_PAGES[kind]}{quote(source_id, safe=_SAFE_IN_PAGE.get(kind, ''))}"


def anchor_page(kind: str, source_id: str) -> str:
    if kind != "organisation":
        return source_page(kind, source_id)
    from src.organisation_list import list_config

    config = list_config()
    if config is None:
        raise OrganisationListRefused("no organisation list is configured")
    return source_page("table", config.table)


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
        "label": _CITATION_LABELS.get(kind, RECORD_CITATION_LABEL),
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


def refuse_organisation_anchor(conn: Any) -> None:
    from src.organisation_list import list_config, list_table_refusal, organisations_enabled

    config = list_config()
    if config is None or not organisations_enabled():
        raise OrganisationListRefused("no organisation list is configured")
    row = conn.execute(
        sa.text("SELECT source_type, access_policy_sql FROM table_registry WHERE id = :id"), {"id": config.table}
    ).first()
    refusal = list_table_refusal(config.table, None if row is None else dict(row._mapping))
    if refusal is not None:
        raise OrganisationListRefused(refusal)


def _refuse_organisation_claim(
    conn: Any, corpus_file_id: str, edge_id: str | None, quote_text: str, attrs: dict | None
) -> None:
    name = conn.execute(
        sa.text("SELECT filename FROM corpus_files WHERE id = :id AND corpus_id = :corpus_id"),
        {"id": corpus_file_id, "corpus_id": ORGANISATION_ANCHOR_COLLECTION},
    ).scalar()
    if name is None or edge_id is not None or attrs or quote_text != name:
        raise OrganisationListRefused(corpus_file_id)
    refuse_organisation_anchor(conn)


def refuse_anchor_target(corpus_id: str) -> None:
    if is_anchor_collection(corpus_id):
        raise ValueError(f"claims cannot move into {corpus_id}")


def is_organisational_scope(scope: object) -> bool:
    from src.corporate_memory.scope import Scope

    try:
        return Scope.parse(str(scope or "")).organisational
    except ValueError:
        return False


def _organisational_item(conn: Any, source_id: str) -> dict[str, Any]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    item = memory_items_repo().get(source_id, conn=conn, reader=MemoryReader.organisation())
    if item is None or item.get("status") != "active" or not is_organisational_scope(item.get("scope")):
        raise NotOrganisationalMemory(source_id)
    return item


def refuse_memory_anchor(conn: Any, source_id: str) -> None:
    _organisational_item(conn, source_id)


def memory_record_name(item: dict[str, Any]) -> str:
    return str(item.get("title") or "") or str(item.get("statement") or "")[:MEMORY_NAME_LENGTH]


def _refuse_memory_claim(
    conn: Any, corpus_file_id: str, edge_id: str | None, quote_text: str, attrs: dict | None
) -> None:
    source_id = conn.execute(
        sa.text(
            "SELECT source_stable_id FROM corpus_file_sources "
            "WHERE corpus_file_id = :file_id AND corpus_id = :corpus_id"
        ),
        {"file_id": corpus_file_id, "corpus_id": MEMORY_ANCHOR_COLLECTION},
    ).scalar()
    if source_id is None or attrs:
        raise NotOrganisationalMemory(corpus_file_id)
    item = _organisational_item(conn, source_id)
    if quote_text != (memory_record_name(item) if edge_id is not None else item.get("statement")):
        raise NotOrganisationalMemory(source_id)


def refuse_row_text(
    conn: Any, corpus_id: str, corpus_file_id: str, edge_id: str | None, quote_text: str, attrs: dict | None
) -> None:
    if corpus_id == MEMORY_ANCHOR_COLLECTION:
        _refuse_memory_claim(conn, corpus_file_id, edge_id, quote_text, attrs)
        return
    if corpus_id == ORGANISATION_ANCHOR_COLLECTION:
        _refuse_organisation_claim(conn, corpus_file_id, edge_id, quote_text, attrs)
        return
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


def _skill_readable(source_id: str, plugins: frozenset[tuple[str, str]], store: frozenset[str]) -> bool:
    if source_id.startswith(STORE_SKILL_PREFIX):
        return source_id[len(STORE_SKILL_PREFIX) :] in store
    if not source_id.startswith(PLUGIN_SKILL_PREFIX):
        return False
    marketplace_id, _, rest = source_id[len(PLUGIN_SKILL_PREFIX) :].partition("/")
    plugin, _, _ = rest.partition("/")
    return (marketplace_id, plugin) in plugins


def _skill_rule(principal: Any) -> Callable[[str], bool]:
    from app.store_audience import readable_store_entity_ids
    from src.marketplace_filter import readable_plugin_keys

    plugins = readable_plugin_keys(principal)
    store = readable_store_entity_ids(principal, "skill")
    return lambda source_id: _skill_readable(source_id, plugins, store)


def _skill_reader(principal: Any) -> frozenset[str] | None:
    from src.repositories import source_anchors_repo

    if not skills_and_memory_enabled():
        return frozenset()
    readable = _skill_rule(principal)
    return frozenset(s for s in source_anchors_repo().anchor_hashes("skill") if readable(s))


def _memory_reader(principal: Any) -> frozenset[str] | None:
    from src.corporate_memory.delivery import audience_for, delivery_enabled, select_items

    if not skills_and_memory_enabled() or not delivery_enabled():
        return frozenset()
    return frozenset(
        item["id"] for item in select_items(audience_for(principal)) if is_organisational_scope(item.get("scope"))
    )


def _organisation_reader(principal: Any) -> frozenset[str] | None:
    from src.organisation_list import list_readable_by

    return None if list_readable_by(principal) else frozenset()


_READERS: dict[str, Callable[[Any], frozenset[str] | None]] = {
    "artifact": _artifact_reader,
    "memory": _memory_reader,
    "metric": _metric_reader,
    "organisation": _organisation_reader,
    "skill": _skill_reader,
    "table": _table_reader,
}


def _no_source(_source_id: str) -> bool:
    return False


def mention_source_rule(principal: Any) -> Callable[[str], bool]:
    try:
        skill = _skill_rule(principal)
    except Exception:
        logger.exception("source anchor reader failed for kind skill; hiding its mentions")
        skill = _no_source
    memory = read_kind("memory", principal)

    def readable(source: str) -> bool:
        kind, _, source_id = source.partition(":")
        if kind == "skill":
            return skill(source_id)
        return kind == "memory" and (memory is None or source_id in memory)

    return readable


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
    query = sa.text(
        f"SELECT c.id FROM file_corpora c WHERE starts_with(c.id, '{ANCHOR_COLLECTION_PREFIX}') "
        "AND EXISTS (SELECT 1 FROM corpus_files f WHERE f.corpus_id = c.id)"
    )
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
