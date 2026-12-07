from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException

from src.artifacts.errors import ArtifactError
from src.artifacts.store import ArtifactsStoreUnavailable
from src.monitoring.schemas import MonitoringRefused
from src.source_access.refusals import SourceAccessRefusal

CONTEXT_LIMIT = 40_000
logger = logging.getLogger(__name__)


def _skills(principal: Any) -> list[dict]:
    from app.api.v2_marketplace import _principal_plugins, _skills_for_plugin
    from src.marketplace_filter import _resolve_raw

    connection: Any = None
    found: list[dict[str, Any]] = []
    for plugin in _principal_plugins(connection, principal):
        source = _resolve_raw(plugin.get("raw")).get("source")
        found.extend(
            entry.model_dump() for entry in _skills_for_plugin(plugin["marketplace_id"], plugin["name"], source)
        )
    if sum(len(entry.get("body") or "") for entry in found) > 200_000:
        raise MonitoringRefused(
            "monitoring_skills_too_large", "Narrow the selected agent's skills for monitoring.", 422
        )
    return found


def _people(principal: Any) -> list[dict]:
    from src.repositories import users_repo

    people = [users_repo().get_by_id(uid) for uid in principal.member_user_ids]
    if any(not p or not p.get("active", True) for p in people):
        raise MonitoringRefused("monitoring_audience_unavailable")
    return [dict(p) for p in people]


def _artifact(artifact_id: str, principal: Any) -> dict:
    from app.artifacts.access import at_least, effective_level
    from src.repositories import artifacts_repo

    row = artifacts_repo().get(artifact_id)
    if not row or row.get("status") == "trashed":
        raise MonitoringRefused("monitoring_artifact_unavailable")
    if not at_least(effective_level(principal, row), "read"):
        raise MonitoringRefused("monitoring_source_outside_agent_scope")
    if any(not at_least(effective_level(person, row), "read") for person in _people(principal)):
        raise MonitoringRefused("monitoring_source_not_shared")
    return row


def _live() -> Any:
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    return attribute(live_data_service(), "monitoring")


def _metric_dependency_ids(sql: str) -> list[str]:
    from app.api.query import resolve_table_dependencies
    from src.repositories import table_registry_repo

    return resolve_table_dependencies(sql, catalog=table_registry_repo())


def _home_pin(source: dict, principal: Any) -> dict | None:
    from app.services import home_metric_numbers
    from src.repositories import home_pins_repo

    identifier = source.get("_home_pin_id")
    if identifier is None:
        if source.get("kind") in ("usage", "app"):
            raise MonitoringRefused("monitoring_home_pin_required")
        return None
    uid = principal.personal_user_id
    if not uid or tuple(principal.member_user_ids) != (uid,):
        raise MonitoringRefused("monitoring_home_pin_personal_only")
    pin = next((pin for pin in home_pins_repo().list_for_user(uid) if pin["id"] == identifier), None)
    if not pin or pin["user_id"] != uid:
        raise MonitoringRefused("monitoring_home_pin_unavailable")
    kind = source.get("kind")
    expected = (
        ("", source.get("metric_id"))
        if kind == "metric"
        else ("", source.get("key"))
        if kind == "usage"
        else (source.get("app"), source.get("metric"))
        if kind == "app"
        else (source.get("artifact_id"), source.get("query_name"))
    )
    if pin.get("kind") != kind or (pin.get("artifact_id"), pin.get("query_name")) != expected:
        raise MonitoringRefused("monitoring_home_pin_changed")
    if kind == "metric" and not home_metric_numbers.enabled():
        raise MonitoringRefused("monitoring_home_metrics_disabled")
    if kind == "app":
        from app.services import home_app_numbers

        if not home_app_numbers.enabled():
            raise MonitoringRefused("monitoring_home_apps_disabled")
    return {key: pin[key] for key in ("id", "user_id", "kind", "artifact_id", "query_name", "created_at")}


def _usage(source: dict, principal: Any) -> tuple[Any, dict]:
    from app.services import home_usage_numbers
    from src.repositories import agents_repo

    _home_pin(source, principal)
    if not home_usage_numbers.enabled():
        raise MonitoringRefused("monitoring_home_usage_disabled")
    people = _people(principal)
    if not principal.personal_user_id or len(people) != 1 or people[0]["id"] != principal.personal_user_id:
        raise MonitoringRefused("monitoring_home_pin_personal_only")
    person = people[0]
    number = home_usage_numbers.find(source.get("key") or "")
    if number is None:
        raise MonitoringRefused("monitoring_usage_unavailable")
    if not home_usage_numbers.may_see(person, number):
        raise MonitoringRefused("monitoring_usage_access_denied")
    agent = agents_repo().get_by_id(principal.agent_id)
    if not agent or agent["owner_user_id"] != person["id"] or agent.get("tables_mode") != "all":
        raise MonitoringRefused("monitoring_usage_outside_agent_scope")
    return number, person


def _app(source: dict, principal: Any) -> tuple[Any, dict, dict]:
    from app.services import home_app_numbers

    pin = _home_pin(source, principal)
    people = _people(principal)
    if not principal.personal_user_id or len(people) != 1 or people[0]["id"] != principal.personal_user_id:
        raise MonitoringRefused("monitoring_home_pin_personal_only")
    if pin is None:
        raise MonitoringRefused("monitoring_home_pin_required")
    person = people[0]
    try:
        resolved = home_app_numbers.resolve(
            person, str(source.get("app") or ""), str(source.get("metric") or ""), pin_id=pin["id"]
        )
    except home_app_numbers.AppNumberUnavailable as exc:
        raise MonitoringRefused("monitoring_app_number_unavailable", message=exc.reason) from None
    return resolved, person, pin


def _app_descriptor(source: dict, principal: Any) -> dict:
    from src.monitoring.authority import digest
    from src.repositories import data_app_agent_access_repo

    resolved, person, _pin = _app(source, principal)
    synced = data_app_agent_access_repo().get(str(resolved.row["id"])) or {}
    metric = resolved.metric
    return {
        "kind": "app",
        "id": f"{resolved.row['slug']}:{metric.name}",
        "owner_user_id": person["id"],
        "app_id": str(resolved.row["id"]),
        "label": metric.label,
        "definition": digest(metric.public()),
        "manifest": synced.get("manifest_sha"),
    }


def _source_descriptor(source: dict, principal: Any) -> dict:
    origin = _home_pin(source, principal)
    kind = source.get("kind")
    if kind == "metric":
        descriptor = _metric_descriptor(source, principal)
    elif kind == "artifact":
        descriptor = _artifact_descriptor(source["artifact_id"], principal, source["query_name"])
    elif kind == "app":
        descriptor = _app_descriptor(source, principal)
    elif kind == "usage":
        number, person = _usage(source, principal)
        descriptor = {
            "kind": "usage",
            "id": number.key,
            "owner_user_id": person["id"],
            "scope": number.scope,
            "label": number.label,
            "compares": number.compares,
        }
    else:
        raise MonitoringRefused("monitoring_source_invalid")
    return {**descriptor, "home_pin": origin} if origin else descriptor


def _metric(metric_id: str, principal: Any) -> tuple[dict, list[dict]]:
    from src.repositories import metric_repo, table_registry_repo

    row = metric_repo().get(metric_id)
    if not row or not str(row.get("sql") or "").strip():
        raise MonitoringRefused("monitoring_metric_unavailable")
    ids = _metric_dependency_ids(row["sql"])
    tables = table_registry_repo().get_many(ids)
    if len(tables) != len(set(ids)) or not set(ids) <= principal.intersection.get("table", frozenset()):
        raise MonitoringRefused("monitoring_source_not_shared")
    if principal.personal_user_id is None and any(t.get("access_policy_sql") for t in tables):
        raise MonitoringRefused("shared_policy_identity_unavailable")
    return row, tables


def _metric_descriptor(source: dict, principal: Any) -> dict:
    from src.access_policy import policy_fingerprint
    from src.monitoring.authority import digest
    from src.semantic.metric_approval import approval_block

    metric, tables = _metric(source["metric_id"], principal)
    return {
        "kind": "metric",
        "id": metric["id"],
        "definition": digest(metric),
        "approval": digest(approval_block(metric, lambda _cert: False)),
        "tables": [
            {
                "id": table["id"],
                "definition": digest(
                    {
                        key: table.get(key)
                        for key in (
                            "name",
                            "source_type",
                            "source_table",
                            "query_mode",
                            "access_policy_sql",
                            "source_config",
                        )
                    }
                ),
                "policy": policy_fingerprint(table["id"], principal) if table.get("access_policy_sql") else None,
            }
            for table in sorted(tables, key=lambda t: t["id"])
        ],
    }


def _artifact_descriptor(artifact_id: str, principal: Any, query_name: str | None = None) -> dict:
    from src.monitoring.authority import digest

    artifact = _artifact(artifact_id, principal)
    live = _live()
    manifest = live.manifest(artifact)
    if query_name is not None and query_name not in manifest.names:
        raise MonitoringRefused("no_such_query", status=404)
    queries = [query for query in manifest.queries if query_name in (None, query.name)]
    data = {
        key: artifact.get(key)
        for key in (
            "id",
            "head_version",
            "version",
            "data_mode",
            "data_identity_user_id",
            "visibility",
            "status",
            "updated_at",
            "owner_user_id",
        )
    }
    if artifact.get("data_mode") == "shared":
        from functools import partial

        from app.auth.elevation import run_unnarrowed

        live._require_audience(artifact, reader=principal)
        identity = live._identity(artifact)
        data["identity"] = identity.get("active", True)
        data["policies"] = {
            query.name: run_unnarrowed(partial(live._dependencies, query.sql, identity))
            for query in queries
            if getattr(query, "sql", None)
        }
        certified = {
            query.name: run_unnarrowed(partial(live.certified_fingerprint, query, identity, inputs=False))
            for query in queries
            if getattr(query, "certified", None) is not None
        }
        if certified:
            data["certified"] = certified
        rows = live._current_rows(artifact, manifest)
        data["time_withheld"] = [
            query.name
            for query in queries
            if query.name in rows and live._shared_time_withheld(query, rows[query.name])
        ]
    elif artifact.get("data_mode") == "viewer" and principal.personal_user_id:
        person = _people(principal)[0]
        data["policies"] = {
            query.name: live._dependencies(query.sql, person) for query in queries if getattr(query, "sql", None)
        }
        certified = {
            query.name: live.certified_fingerprint(query, person, inputs=True)
            for query in queries
            if getattr(query, "certified", None) is not None
        }
        if certified:
            data["certified"] = certified
        data["withheld"] = {
            query.name: (live.snapshot(artifact, query.name, viewer=person, include_rows=False) or {}).get("last_error")
            for query in queries
        }
    return {"kind": "artifact", "id": artifact_id, "definition": digest(data)}


def source_descriptor(row: dict, principal: Any) -> list[dict]:
    from src.monitoring.authority import digest
    from src.repositories import monitoring_repo

    skills = _skills(principal)
    out: list[dict[str, Any]] = [
        {
            "kind": "skills",
            "definition": digest(skills),
            "plugin_ids": sorted({f"{skill['marketplace_id']}/{skill['plugin_name']}" for skill in skills}),
        }
    ]
    for indicator in monitoring_repo().list_indicators(row["id"]):
        source = indicator["source"]
        try:
            value = _source_descriptor(source, principal)
        except (MonitoringRefused, ArtifactError, ArtifactsStoreUnavailable, SourceAccessRefusal, HTTPException) as exc:
            value = {"kind": source.get("kind"), "unavailable": _source_error_code(exc)}
        out.append({"indicator_id": indicator["id"], "source": digest(source), "revision": value})
    context = row.get("context") or {}
    for aid in sorted(context.get("artifact_ids") or []):
        out.append(_artifact_descriptor(aid, principal))
    collections = set(context.get("collection_ids") or [])
    if not collections <= principal.intersection.get("collection", frozenset()):
        raise MonitoringRefused("monitoring_context_not_shared")
    return out


def _source_error_code(
    error: MonitoringRefused | ArtifactError | ArtifactsStoreUnavailable | SourceAccessRefusal | HTTPException,
) -> str:
    if isinstance(error, (MonitoringRefused, ArtifactError)):
        return error.code
    if isinstance(error, ArtifactsStoreUnavailable):
        return "storage_unavailable"
    if isinstance(error, SourceAccessRefusal):
        return error.reason
    detail = error.detail
    if isinstance(detail, dict):
        code = detail.get("error") or detail.get("code")
        if isinstance(code, str):
            return code
    return "source_access_denied" if error.status_code in (401, 403) else "source_unavailable"


def _period_instant(value: Any) -> datetime | None:
    import re

    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, date):
        moment = datetime.combine(value, datetime.min.time())
    else:
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            return None
        text = str(value)
        if len(text) > 64:
            return None
        if re.fullmatch(r"[0-9]{4}", text):
            text += "-01-01"
        elif re.fullmatch(r"[0-9]{4}-[0-9]{2}", text):
            text += "-01"
        elif re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", text):
            text = f"{text[:4]}-{text[4:]}-01"
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _number(value: Any, *, decimal_strings: bool = False) -> int | float | None:
    import math
    import re

    if decimal_strings and isinstance(value, str):
        if (
            len(value) > 128
            or re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value) is None
        ):
            return None
        value = Decimal(value)

    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) else None


def shape_number(result: dict, *, stale_after_s: int = 172800, decimal_strings: bool = False) -> dict:
    columns = [c.get("name") if isinstance(c, dict) else str(c) for c in result.get("columns") or []]
    rows = result.get("rows") or []
    if result.get("error") or result.get("last_error") or result.get("truncated") or not rows:
        return {"status": "unavailable", "error": result.get("error") or result.get("last_error") or "no_value"}
    if (
        not columns
        or any(not isinstance(column, str) or not column for column in columns)
        or len(set(columns)) != len(columns)
    ):
        return {"status": "unavailable", "error": "invalid_number_shape"}
    metadata = {"unit", "period", "previous", "target", "good", "note"}
    candidates = [column for column in columns if column not in metadata]
    if len(candidates) != 1:
        return {"status": "unavailable", "error": "not_one_number"}
    values = []
    for row in rows:
        if isinstance(row, dict):
            if set(row) != set(columns):
                return {"status": "unavailable", "error": "invalid_number_shape"}
            mapped = row
        elif isinstance(row, (list, tuple)) and len(row) == len(columns):
            mapped = dict(zip(columns, row, strict=True))
        else:
            return {"status": "unavailable", "error": "invalid_number_shape"}
        values.append({**mapped, "value": mapped.get(candidates[0])})
    if len(values) > 1:
        periods = [_period_instant(row.get("period")) for row in values]
        moments = [period for period in periods if period is not None]
        if len(moments) != len(values) or len(set(moments)) != len(moments):
            return {"status": "unavailable", "error": "unsupported_period_series"}
        if any(_number(row["value"], decimal_strings=decimal_strings) is None for row in values):
            return {"status": "unavailable", "error": "not_one_number"}
        values = [values[index] for index in sorted(range(len(values)), key=moments.__getitem__)]
        if any(row.get("unit") != values[-1].get("unit") for row in values):
            return {"status": "unavailable", "error": "inconsistent_unit"}
    latest = values[-1]
    number = _number(latest.get("value"), decimal_strings=decimal_strings)
    if number is None:
        return {"status": "unavailable", "error": "not_one_number"}
    unit = latest.get("unit")
    if unit is not None and not isinstance(unit, str):
        return {"status": "unavailable", "error": "invalid_unit"}
    stamp = result.get("refreshed_at")
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")) if stamp else None
    except ValueError:
        return {"status": "unavailable", "error": "invalid_timestamp"}
    if moment and moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    stale = moment is None or (datetime.now(UTC) - moment).total_seconds() > stale_after_s
    previous = _number(latest.get("previous"), decimal_strings=decimal_strings)
    if previous is None and len(values) > 1:
        previous = _number(values[-2].get("value"), decimal_strings=decimal_strings)
    return {
        "status": "stale" if stale else "ready",
        "value": number,
        "unit": unit,
        "period": str(latest.get("period")) if latest.get("period") is not None else None,
        "previous": previous,
        "target": _number(latest.get("target"), decimal_strings=decimal_strings),
        "good": latest.get("good") if latest.get("good") in ("up", "down") else None,
        "series": [
            {"period": str(v.get("period")), "value": _number(v.get("value"), decimal_strings=decimal_strings)}
            for v in values[-12:]
            if _number(v.get("value"), decimal_strings=decimal_strings) is not None
        ]
        if len(values) > 1
        else [],
        "refreshed_at": moment.isoformat() if moment else None,
        "verification": result.get("verification") or {"status": "unverified"},
    }


def _observation(indicator: dict, principal: Any) -> tuple[dict, dict]:
    source = indicator["source"]
    evidence = {"id": "indicator:" + indicator["id"], "kind": source["kind"], "source": source}
    base = {"indicator_id": indicator["id"], "name": indicator["name"], "source": source, "evidence": [evidence["id"]]}
    try:
        _home_pin(source, principal)
        if source["kind"] == "metric":
            from app.services.home_metric_numbers import value
            from src.repositories import sync_state_repo
            from src.semantic.metric_approval import approval_block

            metric, tables = _metric(source["metric_id"], principal)
            result = value(principal, principal.personal_user_id or "", metric)
            times = [
                sync_state_repo().get_last_sync(table["id"]) for table in tables if table.get("query_mode") != "remote"
            ]
            if times:
                result["refreshed_at"] = min(times).isoformat() if all(times) else None
            approval = approval_block(metric, lambda _cert: False)
            result["verification"] = {
                "status": "approved_definition" if approval.get("state") == "approved" else "unverified",
                "definition_approved": approval.get("state") == "approved",
                "number_verified": False,
            }
        elif source["kind"] == "app":
            from app.services import home_app_numbers

            resolved, person, pin = _app(source, principal)
            reading = home_app_numbers.current(person, pin, resolved)
            if reading.error is not None:
                return {**base, "status": "unavailable", "error": reading.error}, evidence
            result = home_app_numbers.result(resolved, reading)
        elif source["kind"] == "usage":
            from app.services import home_usage_numbers

            number, person = _usage(source, principal)
            result = home_usage_numbers.value(number, person["id"])
            result["columns"] = ["period" if column == "note" else column for column in result["columns"]]
        elif source["kind"] == "artifact":
            artifact = _artifact(source["artifact_id"], principal)
            live = _live()
            if source["query_name"] not in live.manifest(artifact).names:
                raise MonitoringRefused("no_such_query", status=404)
            viewer = None
            if artifact.get("data_mode") == "viewer":
                if not principal.personal_user_id:
                    raise MonitoringRefused("shared_value_unavailable")
                viewer = _people(principal)[0]
                live.refresh_viewer(artifact, viewer=viewer, join_running=False)
            elif artifact.get("data_mode") != "shared":
                raise MonitoringRefused("monitoring_live_value_unavailable")
            if artifact.get("data_mode") == "shared":
                live._require_audience(artifact, reader=principal)
                live._identity(artifact)
            result = live.snapshot(artifact, source["query_name"], viewer=viewer) or {}
        else:
            raise MonitoringRefused("monitoring_source_invalid")
        shape = shape_number(
            result,
            stale_after_s=int(source.get("stale_after_s") or 172800),
            decimal_strings=source["kind"] == "artifact",
        )
        return {**base, **shape}, {**evidence, "refreshed_at": shape.get("refreshed_at")}
    except (MonitoringRefused, ArtifactError, ArtifactsStoreUnavailable, SourceAccessRefusal, HTTPException) as exc:
        return {**base, "status": "unavailable", "error": _source_error_code(exc)}, evidence


def _file_readable(file: dict, principal: Any) -> bool:
    from src.sharepoint_access.scope import read_scope_for_user

    if file["corpus_id"] not in principal.intersection.get("collection", frozenset()):
        return False
    return all(
        read_scope_for_user(person).can_read_corpus(file["corpus_id"])
        and read_scope_for_user(person).sp_allows_file(file["id"])
        for person in _people(principal)
    )


def _context(row: dict, principal: Any) -> tuple[list[dict], list[dict]]:
    from src.artifacts.agent_access import read_content
    from src.artifacts.service import service
    from src.repositories import corpus_chunks_repo, corpus_files_repo, monitoring_repo
    from src.sharepoint_access.scope import read_scope_for_user

    config = row.get("context") or {}
    out = []
    deps = []
    text = str(config.get("text") or "")[:CONTEXT_LIMIT]
    if text:
        out.append({"id": "set-context:" + row["id"], "kind": "authored_context", "text": text})
    for aid in config.get("artifact_ids") or []:
        artifact = _artifact(aid, principal)
        page = read_content(service(), artifact, "read", version=None, limit=10_000)
        out.append({"id": "artifact:" + aid, "kind": "artifact", "title": artifact["title"], "text": page["content"]})
        deps.append({"kind": "artifact", "id": aid, "version": page["version"], "sha256": page["sha256"]})
    collections = config.get("collection_ids") or []
    if collections:
        person = _people(principal)[0]
        scope = read_scope_for_user(person).narrowed(collections)
        names = [i["name"] for i in monitoring_repo().list_indicators(row["id"])]
        for query in [row["name"], *names][:10]:
            chunks = corpus_chunks_repo().search_candidates(scope, query, limit=20)
            for chunk in chunks:
                file = corpus_files_repo().get(chunk["file_id"])
                if file is None or not _file_readable(file, principal):
                    continue
                key = "chunk:" + chunk["id"]
                if any(item["id"] == key for item in out):
                    continue
                out.append({"id": key, "kind": "document", "title": file["filename"], "text": chunk["text"][:6000]})
                deps.append({"kind": "file", "id": file["id"], "sha256": file["sha256"]})
                if sum(len(str(item.get("text") or "")) for item in out) >= CONTEXT_LIMIT:
                    return out, deps
    return out, deps


def dependencies_current(row: dict, principal: Any, deps: list[dict]) -> bool:
    from src.artifacts.agent_access import read_content
    from src.artifacts.service import service
    from src.repositories import corpus_files_repo

    for dep in deps:
        if dep["kind"] == "file":
            file = corpus_files_repo().get(dep["id"])
            if (
                not file
                or file["corpus_id"] not in (row.get("context") or {}).get("collection_ids", [])
                or file.get("sha256") != dep["sha256"]
                or not _file_readable(file, principal)
            ):
                return False
        elif dep["kind"] == "artifact":
            artifact = _artifact(dep["id"], principal)
            page = read_content(service(), artifact, "read", version=None, limit=1)
            if page["version"] != dep["version"] or page["sha256"] != dep["sha256"]:
                return False
        else:
            return False
    return True


def _refresh_due(live: Any, artifact: dict, sources: list[dict]) -> bool:
    now = datetime.now(UTC)
    for source in sources:
        try:
            snapshot = live.snapshot(artifact, source["query_name"]) or {}
        except ArtifactError:
            continue
        stamp = _period_instant(snapshot.get("refreshed_at")) if snapshot.get("refreshed_at") else None
        limit = int(source.get("stale_after_s") or 172800) / 2
        if stamp is None or (now - stamp).total_seconds() > limit:
            return True
    return False


def _refresh_with_lease(live: Any, artifact: dict, owner_user_id: str) -> None:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination
    from app.coordination.leases import default_holder_id
    from app.worker.kinds import _artifacts_refresh_lease_ttl_s
    from src.audit_helpers import log_safe

    lease = f"artifacts-refresh:{artifact['id']}"
    holder = default_holder_id()
    held = None
    try:
        if not coordination().lease_acquire(lease, holder, ttl_s=_artifacts_refresh_lease_ttl_s()):
            return
        held = holder
    except CoordinationUnavailable:
        pass
    try:
        result = live.refresh_shared(artifact, actor_user_id=owner_user_id, by_principal=True)
        log_safe(
            user_id=owner_user_id,
            action="artifact.data.refresh",
            resource=f"artifact:{artifact['id']}",
            params={"generation": result.get("generation"), "refreshed": result.get("refreshed"), "by": "monitoring"},
            result="success",
            client_kind="scheduler",
        )
    finally:
        if held is not None:
            try:
                coordination().lease_release(lease, held)
            except CoordinationUnavailable:
                pass


def refresh_shared_sources(row: dict, principal: Any) -> None:
    from src.repositories import monitoring_repo

    by_artifact: dict[str, list[dict]] = {}
    for indicator in monitoring_repo().list_indicators(row["id"]):
        source = indicator["source"]
        if source.get("kind") == "artifact" and source.get("artifact_id") and source.get("query_name"):
            by_artifact.setdefault(source["artifact_id"], []).append(source)
    if not by_artifact:
        return
    try:
        live = _live()
    except Exception:
        logger.warning(
            "monitoring: report data is unavailable, so no report is refreshed before a check", exc_info=True
        )
        return
    for artifact_id, sources in by_artifact.items():
        try:
            artifact = _artifact(artifact_id, principal)
            if artifact.get("data_mode") != "shared" or not _refresh_due(live, artifact, sources):
                continue
            _refresh_with_lease(live, artifact, row["owner_user_id"])
        except Exception:
            logger.warning("monitoring: refresh of artifact %s before a check failed", artifact_id, exc_info=True)


def build_inputs(row: dict, principal: Any, proof: dict) -> dict:
    from src.repositories import monitoring_repo

    observations, evidence = [], []
    for indicator in monitoring_repo().list_indicators(row["id"]):
        observation, item = _observation(indicator, principal)
        observations.append(observation)
        evidence.append(item)
    context, dependencies = _context(row, principal)
    evidence.extend({key: value for key, value in item.items() if key != "text"} for item in context)
    return {
        "observations": observations,
        "context": context,
        "evidence": evidence,
        "skills": _skills(principal),
        "proof": {**proof, "dependencies": dependencies},
    }


def caller_can_read_sources(row: dict, scope: dict) -> bool:
    from src.monitoring.authority import resolve_authority
    from src.repositories import metric_repo, monitoring_repo

    context = row.get("context") or {}
    if not set(context.get("collection_ids") or []) <= scope.get("collection", frozenset()):
        return False
    if not set(context.get("artifact_ids") or []) <= scope.get("artifact", frozenset()):
        return False
    try:
        _principal, proof, _agent = resolve_authority({**row, "config_revision": row.get("config_revision", 0)})
        instruction_artifact = proof["base"].get("instruction_artifact_id")
        if instruction_artifact and instruction_artifact not in scope.get("artifact", frozenset()):
            return False
        admitted_plugins = {
            plugin_id
            for source in proof["base"]["sources"]
            if source.get("kind") == "skills"
            for plugin_id in source["plugin_ids"]
        }
        if not admitted_plugins <= scope.get("marketplace_plugin", frozenset()):
            return False
        for indicator in monitoring_repo().list_indicators(row["id"]):
            source = indicator["source"]
            if source.get("_home_pin_id") or source.get("kind") == "usage":
                return False
            if source["kind"] == "metric":
                metric = metric_repo().get(source["metric_id"])
                if not metric or not set(_metric_dependency_ids(metric["sql"])) <= scope.get("table", frozenset()):
                    return False
            elif source["artifact_id"] not in scope.get("artifact", frozenset()):
                return False
    except Exception:
        return False
    return True


def validate_indicator_source(row: dict, source: dict, user: Any) -> None:
    from app.auth.session_principal import AgentPrincipal
    from src.monitoring.authority import may_manage_set, resolve_authority

    if not may_manage_set(row, user):
        raise MonitoringRefused("monitoring_set_not_found", status=404)
    principal, _proof, _agent = resolve_authority(row)
    _home_pin(source, principal)
    if source.get("kind") == "metric":
        _metric_descriptor(source, principal)
    elif source.get("kind") == "artifact":
        artifact = _artifact(source["artifact_id"], principal)
        if row.get("scope") == "shared" and artifact.get("data_mode") != "shared":
            raise MonitoringRefused("shared_value_unavailable", status=422)
        if source["query_name"] not in _live().manifest(artifact).names:
            raise MonitoringRefused("monitoring_query_not_found", status=404)
        _artifact_descriptor(source["artifact_id"], principal, source["query_name"])
    elif source.get("kind") == "usage":
        _usage(source, principal)
    elif source.get("kind") == "app":
        _app_descriptor(source, principal)
    else:
        raise MonitoringRefused("monitoring_source_invalid", status=422)
    if isinstance(user, AgentPrincipal):
        if source.get("kind") == "metric":
            from src.repositories import metric_repo

            metric = metric_repo().get(source["metric_id"])
            if not metric or not set(_metric_dependency_ids(metric["sql"])) <= user.intersection.get(
                "table", frozenset()
            ):
                raise MonitoringRefused("monitoring_source_outside_caller_scope")
        elif source.get("kind") != "artifact" or source["artifact_id"] not in user.intersection.get("artifact", ()):
            raise MonitoringRefused("monitoring_source_outside_caller_scope")
