from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

import sqlalchemy as sa

from src.source_anchors import CORE_NODE_TYPES, RecordEdge, anchors_enabled

logger = logging.getLogger(__name__)

RECORD_KINDS = CORE_NODE_TYPES
MAX_DELETE_SHARE = 0.25
MIN_DELETE_ALLOWANCE = 5
RECONCILE_LOCK_ID = 0x4752_4543


class RecordRouteOff(RuntimeError):
    pass


class RecordReconcileBusy(RuntimeError):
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

    @property
    def source_hash(self) -> str:
        fields = {
            "name": self.name,
            "date": self.document_date.isoformat() if self.document_date else None,
            "edges": sorted((e.type, e.dst_kind, e.dst_id) for e in self.edges),
        }
        return hashlib.sha256(json.dumps(fields, sort_keys=True).encode("utf-8")).hexdigest()


@dataclass
class Collected:
    records: dict[str, SourceRecord] = field(default_factory=dict)
    kept: set[str] = field(default_factory=set)
    below_floor: int = 0
    errors: int = 0
    skipped: bool = False

    def add(self, record: SourceRecord) -> None:
        from src.repositories.graph_pg import _is_meaningful_quote

        if _is_meaningful_quote(record.name):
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


_COLLECTORS: dict[str, Callable[[], Collected]] = {
    "table": _collect_tables,
    "metric": _collect_metrics,
    "artifact": _collect_artifacts,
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
    doomed = sorted(set(existing) - set(collected.records) - collected.kept)
    if _deletes_too_many(len(doomed), len(existing)) and not allow_large_delete:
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


def forget_source_record(kind: str, source_id: str) -> None:
    from src.repositories import source_anchors_repo, use_pg

    try:
        if use_pg():
            source_anchors_repo().delete_source_anchor(kind=kind, source_id=source_id)
    except Exception:
        logger.exception("record route: could not delete the anchor of %s %s; the next sweep will", kind, source_id)
