from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import sqlalchemy as sa

from src.organisation_list import (
    ORGANISATION,
    CallerCannotReadOrganisationList,
    OrganisationIndex,
    core_of,
    list_config,
    list_rows,
    list_table_refusal,
    load_index,
    may_read_table,
    organisations_enabled,
)
from src.record_mentions import MentionIndex
from src.source_anchors import (
    CORE_NODE_TYPES,
    SKILLS_AND_MEMORY,
    RecordEdge,
    anchors_enabled,
    is_organisational_scope,
    memory_record_name,
    plugin_skill_prefix,
    plugin_skill_source_id,
    read_kind,
    skills_and_memory_enabled,
    store_skill_source_id,
)

logger = logging.getLogger(__name__)

RECORD_KINDS = CORE_NODE_TYPES
MAX_DELETE_SHARE = 0.25
MIN_DELETE_ALLOWANCE = 5
RECONCILE_LOCK_ID = 0x4752_4543
MIN_NAME_LENGTH = 2
MAX_SKILL_BYTES = 1_000_000
STORE_PAGE = 500
REVIEW_LIMIT = 200
REVIEW_SCAN_LIMIT = 50_000
PURGING_REFUSALS = frozenset({"access_policy_attached", "internal_table"})
_LETTER_OR_DIGIT = re.compile(r"[^\W_]")


class RecordRouteOff(RuntimeError):
    pass


class RecordReconcileBusy(RuntimeError):
    pass


class RecordSwitchOn(RuntimeError):
    pass


def record_route_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("graph_record_route")) and anchors_enabled()


@dataclass(frozen=True)
class SourceRecord:
    source_id: str
    name: str
    document_date: date | None = None
    edges: tuple[RecordEdge, ...] = ()
    quote: str | None = None
    location: str | None = None

    @property
    def source_hash(self) -> str:
        fields: dict[str, Any] = {
            "name": self.name,
            "date": self.document_date.isoformat() if self.document_date else None,
            "edges": sorted((e.type, e.dst_kind, e.dst_id) for e in self.edges),
        }
        if self.quote is not None:
            fields["quote"] = self.quote
        if self.location is not None:
            fields["location"] = self.location
        return hashlib.sha256(json.dumps(fields, sort_keys=True).encode("utf-8")).hexdigest()


def is_usable_name(name: str) -> bool:
    trimmed = name.strip()
    return len(trimmed) >= MIN_NAME_LENGTH and bool(_LETTER_OR_DIGIT.search(trimmed))


@dataclass
class Collected:
    records: dict[str, SourceRecord] = field(default_factory=dict)
    kept: set[str] = field(default_factory=set)
    kept_prefixes: set[str] = field(default_factory=set)
    below_floor: int = 0
    errors: int = 0
    skipped: bool = False
    purge: bool = False
    ambiguous: int = 0

    def add(self, record: SourceRecord) -> None:
        if is_usable_name(record.name):
            self.records[record.source_id] = record
        else:
            self.below_floor += 1


def _as_date(value: Any) -> date | None:
    return value.date() if isinstance(value, datetime) else value if isinstance(value, date) else None


def _anchorable_tables() -> list[dict[str, Any]]:
    from connectors.internal.access import is_internal_table
    from src.repositories import table_registry_repo

    return [
        row
        for row in table_registry_repo().list_all()
        if row.get("source_type") != "internal" and not is_internal_table(row["id"])
    ]


def _collect_tables() -> Collected:
    collected = Collected()
    for row in _anchorable_tables():
        collected.add(SourceRecord(row["id"], row["name"], _as_date(row.get("registered_at"))))
    return collected


def _collect_metrics() -> Collected:
    from app.api.metrics import _metric_table_names
    from src.repositories import metric_repo

    ids_by_name = {row["name"]: row["id"] for row in _anchorable_tables()}
    collected = Collected()
    for metric in metric_repo().list():
        tables = sorted({ids_by_name[n] for n in _metric_table_names(metric) if n in ids_by_name})
        collected.add(
            SourceRecord(
                metric["id"],
                metric.get("display_name") or metric["id"],
                _as_date(metric.get("updated_at")),
                tuple(RecordEdge("computed_from", "table", table_id) for table_id in tables),
            )
        )
    return collected


def _collect_artifacts() -> Collected:
    from app import instance_config
    from src.artifacts.service import service as artifacts_service
    from src.repositories import artifacts_repo, metric_repo

    if not instance_config.artifacts_config().get("enabled"):
        return Collected(skipped=True)
    tables = {row["id"] for row in _anchorable_tables()}
    metrics = {metric["id"] for metric in metric_repo().list()}
    collected = Collected()
    for artifact in artifacts_repo().graph_record_rows():
        artifact_id = artifact["id"]
        if artifact["status"] == "trashed":
            collected.kept.add(artifact_id)
            continue
        try:
            uses = (
                artifacts_service().head_dependencies(artifact)
                if artifact["queries_key"]
                else {"tables": [], "metrics": []}
            )
        except Exception as exc:
            logger.warning("record route: keeping artifact %s as it was: %s", artifact_id, exc)
            collected.kept.add(artifact_id)
            collected.errors += 1
            continue
        edges = [RecordEdge("uses", "table", t) for t in sorted(set(uses["tables"])) if t in tables]
        edges += [RecordEdge("uses", "metric", m) for m in sorted(set(uses["metrics"])) if m in metrics]
        collected.add(SourceRecord(artifact_id, artifact["title"], _as_date(artifact.get("updated_at")), tuple(edges)))
    return collected


def _collect_organisations() -> Collected:
    from src.repositories import table_registry_repo

    if not organisations_enabled():
        return Collected(skipped=True)
    config = list_config()
    if config is None:
        return Collected()
    refusal = list_table_refusal(config.table, table_registry_repo().get(config.table))
    if refusal in PURGING_REFUSALS:
        return Collected(purge=True)
    if refusal is not None:
        return Collected()
    collected = Collected()
    for row_id, name in list_rows(config):
        if not row_id or row_id.startswith("graph:"):
            collected.below_floor += 1
            continue
        collected.add(SourceRecord(row_id, name, location=config.table))
    return collected


def _mention_index() -> MentionIndex:
    from src.repositories import metric_repo, source_anchors_repo

    organisations = load_index()
    linkable = frozenset(source_anchors_repo().anchor_hashes("organisation")) if organisations else frozenset()
    index = MentionIndex(organisations=organisations, linkable_organisations=linkable)
    for row in _anchorable_tables():
        index.add_table(row["name"], row["id"])
    for metric in metric_repo().list():
        index.add_metric(metric.get("name"), metric["id"])
        index.add_metric(metric.get("display_name"), metric["id"])
    return index


def _read_skill_text(skill_md: Path) -> str:
    if skill_md.stat().st_size > MAX_SKILL_BYTES:
        raise OSError(f"{skill_md.name} is over {MAX_SKILL_BYTES} bytes; not scanned for mentions")
    return skill_md.read_text(encoding="utf-8", errors="replace")


def _collect_plugin_skills(collected: Collected, index: MentionIndex) -> None:
    from app.utils import get_marketplaces_dir
    from src.marketplace import is_safe_plugin_name
    from src.marketplace_filter import _contained_plugin_dir, _resolve_raw
    from src.plugin_components import plugin_skill_entries
    from src.repositories import marketplace_plugins_repo

    root = get_marketplaces_dir()
    for row in marketplace_plugins_repo().list_all():
        marketplace_id, plugin = row["marketplace_id"], row["name"]
        keep = plugin_skill_prefix(marketplace_id, plugin)
        plugin_dir = _contained_plugin_dir(
            root, marketplace_id, plugin, source=_resolve_raw(row.get("raw")).get("source")
        )
        if plugin_dir is None or not plugin_dir.is_dir():
            collected.kept_prefixes.add(keep)
            continue
        contained = plugin_dir.resolve()
        unreadable: list[Path] = []
        for name, _description, skill_md in plugin_skill_entries(plugin_dir, unreadable=unreadable):
            if not skill_md.resolve().is_relative_to(contained) or not is_safe_plugin_name(name):
                collected.below_floor += 1
                continue
            try:
                text = _read_skill_text(skill_md)
            except OSError:
                unreadable.append(skill_md)
                continue
            source_id = plugin_skill_source_id(marketplace_id, plugin, name)
            collected.add(
                SourceRecord(
                    source_id, name, edges=tuple(sorted(index.in_text(text, f"skill:{source_id}"), key=_edge_key))
                )
            )
        if unreadable:
            collected.kept_prefixes.add(keep)
            collected.errors += len(unreadable)


def _collect_store_skills(collected: Collected, index: MentionIndex) -> None:
    from app.utils import get_store_dir
    from src.plugin_components import plugin_skill_entries
    from src.repositories import store_entities_repo

    repo = store_entities_repo()
    skip = 0
    while True:
        rows, total = repo.list(skip=skip, limit=STORE_PAGE, type="skill")
        for row in rows:
            source_id = store_skill_source_id(str(row["id"]))
            tree = get_store_dir() / str(row["id"]) / "plugin"
            if not tree.is_dir():
                collected.kept.add(source_id)
                collected.errors += 1
                continue
            try:
                contained = tree.resolve()
                unreadable: list[Path] = []
                entries = plugin_skill_entries(tree, unreadable=unreadable)
                if unreadable:
                    raise OSError(f"{len(unreadable)} unreadable SKILL.md")
                text = "\n".join(
                    _read_skill_text(skill_md)
                    for _name, _description, skill_md in entries
                    if skill_md.resolve().is_relative_to(contained)
                )
            except OSError as exc:
                logger.warning("record route: keeping store skill %s as it was: %s", row["id"], exc)
                collected.kept.add(source_id)
                collected.errors += 1
                continue
            collected.add(
                SourceRecord(
                    source_id,
                    str(row.get("display_name") or row.get("name") or ""),
                    _as_date(row.get("updated_at")),
                    tuple(sorted(index.in_text(text, f"skill:{source_id}"), key=_edge_key)),
                )
            )
        skip += len(rows)
        if not rows or skip >= total:
            return


def _edge_key(edge: RecordEdge) -> tuple[str, str, str]:
    return (edge.type, edge.dst_kind, edge.dst_id)


def _collect_skills() -> Collected:
    if not skills_and_memory_enabled():
        return Collected(skipped=True)
    index = _mention_index()
    collected = Collected()
    _collect_plugin_skills(collected, index)
    _collect_store_skills(collected, index)
    collected.ambiguous = len(index.ambiguous)
    return collected


def _collect_memory() -> Collected:
    from src.corporate_memory.delivery import delivery_enabled

    if not skills_and_memory_enabled() or not delivery_enabled():
        return Collected(skipped=True)
    index = _mention_index()
    collected = Collected()
    _collect_memory_into(collected, index)
    collected.ambiguous = len(index.ambiguous)
    return collected


def _collect_memory_into(collected: Collected, index: MentionIndex) -> None:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    for item in memory_items_repo().list_active_for_delivery(reader=MemoryReader.organisation()):
        if not is_organisational_scope(item.get("scope")):
            continue
        statement = str(item.get("statement") or "")
        text = f"{item.get('title') or ''}\n{statement}"
        source = f"memory:{item['id']}"
        edges = index.in_text(text, source) | index.in_entities(item.get("entities") or [], source)
        collected.add(
            SourceRecord(
                item["id"],
                memory_record_name(item),
                _as_date(item.get("updated_at")),
                tuple(sorted(edges, key=_edge_key)),
                quote=statement,
            )
        )


_COLLECTORS: dict[str, Callable[[], Collected]] = {
    "table": _collect_tables,
    "metric": _collect_metrics,
    "artifact": _collect_artifacts,
    "organisation": _collect_organisations,
    "skill": _collect_skills,
    "memory": _collect_memory,
}


def _deletes_too_many(doomed: int, existing: int) -> bool:
    return doomed > max(MIN_DELETE_ALLOWANCE, int(existing * MAX_DELETE_SHARE))


def reconcile_kind(kind: str, *, allow_large_delete: bool = False) -> dict[str, Any]:
    from src.repositories import source_anchors_repo

    anchors = source_anchors_repo()
    report: dict[str, Any] = {
        "kind": kind,
        "status": "ok",
        "created": 0,
        "updated": 0,
        "unchanged": 0,
        "deleted": 0,
        "errors": 0,
        "below_floor": 0,
    }
    try:
        collected = _COLLECTORS[kind]()
        existing = anchors.anchor_hashes(kind)
    except Exception:
        logger.exception("record route: could not read the %s source; stopping that kind", kind)
        return {**report, "status": "error"}
    if collected.skipped:
        return {**report, "status": "skipped"}
    report["below_floor"] = collected.below_floor
    report["errors"] = collected.errors
    if kind in ("skill", "memory"):
        report["ambiguous"] = collected.ambiguous
    held = tuple(collected.kept_prefixes)
    doomed = sorted(s for s in set(existing) - set(collected.records) - collected.kept if not s.startswith(held))
    if collected.purge:
        report["status"] = "list_refused"
    elif _deletes_too_many(len(doomed), len(existing)) and not allow_large_delete:
        logger.warning("record route: %s would delete %d of %d anchors; stopping", kind, len(doomed), len(existing))
        return {**report, "status": "stopped_large_delete", "would_delete": len(doomed), "anchors": len(existing)}
    for source_id, record in collected.records.items():
        known = existing.get(source_id)
        if known == record.source_hash:
            report["unchanged"] += 1
            continue
        try:
            anchors.write_record(
                kind=kind,
                source_id=source_id,
                name=record.name,
                source_hash=record.source_hash,
                document_date=record.document_date,
                edges=record.edges,
                quote=record.quote,
            )
        except Exception:
            logger.exception("record route: could not write %s %s", kind, source_id)
            report["errors"] += 1
            continue
        report["created" if known is None else "updated"] += 1
    for source_id in doomed:
        try:
            anchors.delete_source_anchor(kind=kind, source_id=source_id)
        except Exception:
            logger.exception("record route: could not delete the anchor of %s %s", kind, source_id)
            report["errors"] += 1
            continue
        report["deleted"] += 1
    if report["errors"]:
        report["status"] = "partial"
    return report


def _named_rows(index: OrganisationIndex, core: tuple[str, ...]) -> dict[str, Any]:
    return {"name": index.names[core], "row_ids": sorted(index.rows[core])}


def _readable_mention(source: str, readable: dict[str, frozenset[str] | None]) -> bool:
    kind, _, source_id = source.partition(":")
    if kind not in readable:
        return False
    answer = readable[kind]
    return answer is None or source_id in answer


def organisation_review(principal: Any, *, limit: int = REVIEW_LIMIT) -> dict[str, Any]:
    from src.corporate_memory.delivery import delivery_enabled
    from src.repositories import source_anchors_repo, table_registry_repo
    from src.sharepoint_access.scope import read_scope_for_user

    config = list_config()
    refusal = None if config is None else list_table_refusal(config.table, table_registry_repo().get(config.table))
    report: dict[str, Any] = {
        "enabled": organisations_enabled(),
        "table": None if config is None else config.table,
        "refusal": "not_configured" if config is None else refusal,
        "rows": 0,
        "names_too_short": 0,
        "ambiguous": [],
        "names_seen": [],
        "proposed_merges": [],
        "truncated": False,
    }
    if config is None or refusal is not None:
        return report
    if not may_read_table(principal, config.table):
        raise CallerCannotReadOrganisationList(config.table)
    index = OrganisationIndex.from_rows(list_rows(config))
    anchors = source_anchors_repo()
    report["rows"] = sum(len(ids) for ids in index.rows.values()) + index.too_short
    report["names_too_short"] = index.too_short
    mentions = MentionIndex(organisations=index, linkable_organisations=frozenset(anchors.anchor_hashes(ORGANISATION)))
    if skills_and_memory_enabled():
        _collect_plugin_skills(Collected(), mentions)
        _collect_store_skills(Collected(), mentions)
        if delivery_enabled():
            _collect_memory_into(Collected(), mentions)
    readable = {kind: read_kind(kind, principal) for kind in SKILLS_AND_MEMORY}
    ambiguous: list[dict[str, Any]] = []
    for core, sources in sorted(mentions.ambiguous.items()):
        shown = sorted(source for source in sources if _readable_mention(source, readable))
        if shown:
            ambiguous.append({**_named_rows(index, core), "mentioned_by": shown[:limit]})
    nodes = anchors.organisation_nodes_off_list(scope=read_scope_for_user(principal), limit=REVIEW_SCAN_LIMIT)
    matches = {
        node["node_id"]: sorted(
            {
                row
                for core in {core_of(name.partition(":")[2]) for name in node["names"]}
                for row in index.rows.get(core, ())
            }
        )
        for node in nodes
    }
    listed = anchors.listed_organisation_nodes(sorted({m[0] for m in matches.values() if len(m) == 1}))
    names_seen: list[dict[str, Any]] = []
    proposed: list[dict[str, str]] = []
    for node in nodes:
        matched = matches[node["node_id"]]
        canonical = listed.get(matched[0]) if len(matched) == 1 else None
        if canonical is not None:
            proposed.append({"canonical_id": canonical, "merged_id": node["node_id"]})
        elif len(matched) > 1:
            ambiguous.append({"node_id": node["node_id"], "names": node["names"], "row_ids": matched})
        else:
            names_seen.append({"node_id": node["node_id"], "names": node["names"]})
    report["ambiguous"], report["names_seen"], report["proposed_merges"] = (
        ambiguous[:limit],
        names_seen[:limit],
        proposed[:limit],
    )
    report["truncated"] = len(nodes) >= REVIEW_SCAN_LIMIT or max(len(ambiguous), len(names_seen), len(proposed)) > limit
    return report


def _kind_switch_on(kind: str) -> bool:
    return organisations_enabled() if kind == "organisation" else skills_and_memory_enabled()


@contextmanager
def _single_run() -> Iterator[None]:
    from src.db_pg import get_engine

    with get_engine().connect() as lock:
        acquired = bool(lock.execute(sa.text("SELECT pg_try_advisory_lock(:key)"), {"key": RECONCILE_LOCK_ID}).scalar())
        lock.commit()
        if not acquired:
            raise RecordReconcileBusy()
        try:
            yield
        finally:
            lock.execute(sa.text("SELECT pg_advisory_unlock(:key)"), {"key": RECONCILE_LOCK_ID})
            lock.commit()


def run_reconcile(*, kinds: tuple[str, ...] = RECORD_KINDS, allow_large_delete: bool = False) -> dict[str, Any]:
    from src.repositories import graph_repo

    if not record_route_enabled():
        raise RecordRouteOff()
    with _single_run():
        reports = [reconcile_kind(kind, allow_large_delete=allow_large_delete) for kind in kinds]
        changed = any(r["created"] + r["updated"] + r["deleted"] for r in reports)
        orphans = graph_repo().sweep_orphans() if changed else {"deleted": 0, "skipped": False}
    return {"status": "ran", "kinds": reports, "orphans_deleted": orphans["deleted"]}


def run_reconcile_job(_payload: dict) -> dict[str, Any]:
    try:
        return run_reconcile()
    except RecordRouteOff:
        return {"status": "off"}
    except RecordReconcileBusy:
        return {"status": "busy"}


def remove_records(kind: str) -> dict[str, Any]:
    from src.repositories import graph_repo, source_anchors_repo

    if _kind_switch_on(kind):
        raise RecordSwitchOn(kind)
    with _single_run():
        if _kind_switch_on(kind):
            raise RecordSwitchOn(kind)
        removed = source_anchors_repo().remove_kind(kind=kind)
        orphans = graph_repo().sweep_orphans() if removed["anchors_removed"] else {"deleted": 0}
    return {"kind": kind, **removed, "orphans_deleted": orphans["deleted"]}


def sweep_skills_after_sync() -> None:
    try:
        run_reconcile(kinds=("skill",))
    except (RecordRouteOff, RecordReconcileBusy):
        return
    except Exception:
        logger.exception("record route: the sweep after a marketplace sync failed; the hourly sweep will catch up")


def forget_source_record(kind: str, source_id: str) -> None:
    from src.repositories import source_anchors_repo, use_pg

    try:
        if use_pg():
            source_anchors_repo().delete_source_anchor(kind=kind, source_id=source_id)
    except Exception:
        logger.exception("record route: could not delete the anchor of %s %s; the next sweep will", kind, source_id)
