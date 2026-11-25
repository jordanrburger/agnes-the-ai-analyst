from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

from src.ops_export import product_events, rows, settings
from src.ops_export.client import StorageClient, StorageError, TableMissing

logger = logging.getLogger("src.ops_export")

MAX_WINDOW_DAYS = 90
BACKOFF_BASE_S = 3600
BACKOFF_MAX_S = 12 * 3600
PAUSE_AFTER_FAILED_RUNS = 5
OVERDUE_GRACE_H = 2
JITTER_SPAN_S = 3600
DAY_S = 86400
DAILY_SLOT_OFFSET_S = 600


class RunAborted(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class RunTotals:
    ok: int = 0
    missing: int = 0
    skipped: int = 0
    failed: int = 0
    rows: int = 0
    bytes: int = 0
    first_failure: StorageError | None = None
    failed_tables: list[str] = field(default_factory=list)


def _emit(level: int, event: str, **fields: Any) -> None:
    logger.log(level, event, extra={"event": event, **fields})


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _age_h(moment: datetime | None, now: datetime) -> float | None:
    return None if moment is None else round((now - _utc(moment)).total_seconds() / 3600, 2)


def jitter_s(slug: str) -> int:
    return int(hashlib.sha256(slug.encode("utf-8")).hexdigest(), 16) % JITTER_SPAN_S


def due_at(state: dict[str, Any], cfg: dict[str, Any]) -> datetime | None:
    last = state.get("last_attempt_at")
    if last is None:
        return None
    attempted = _utc(last).astimezone(UTC)
    failures = int(state.get("consecutive_failures") or 0)
    if failures > 0:
        return attempted + timedelta(seconds=min(BACKOFF_MAX_S, BACKOFF_BASE_S * 2 ** (failures - 1)))
    interval_s = cfg["interval_hours"] * 3600
    jitter = jitter_s(cfg["instance_slug"])
    if interval_s % DAY_S:
        return attempted + timedelta(seconds=max(0, interval_s - 3600) + jitter)
    earliest = attempted + timedelta(seconds=interval_s - DAY_S)
    midnight = earliest.replace(hour=0, minute=0, second=0, microsecond=0)
    slot = midnight + timedelta(seconds=DAILY_SLOT_OFFSET_S + jitter)
    return slot if slot > earliest else slot + timedelta(days=1)


def _token() -> str | None:
    from src.repositories import system_secrets_repo

    try:
        return system_secrets_repo().get(settings.VAULT_TOKEN) or None
    except Exception:  # noqa: BLE001
        return None


def _gate_closed() -> str | None:
    if not settings.enabled():
        return "switch_off"
    if not _token():
        return "token_cleared"
    return None


def _window_days(table_state: dict[str, Any], now: datetime, cfg: dict[str, Any], override: int | None) -> int:
    last = table_state.get("last_success_at")
    catch_up = cfg["window_days"]
    if last:
        since = (_utc(now).astimezone(UTC).date() - _utc(datetime.fromisoformat(last)).astimezone(UTC).date()).days + 1
        catch_up = max(catch_up, min(MAX_WINDOW_DAYS, since))
    return catch_up if override is None else min(MAX_WINDOW_DAYS, max(catch_up, override))


def _export_table(
    table: str,
    *,
    client: StorageClient,
    repo: Any,
    catalog: dict[str, list[dict[str, str]]],
    cfg: dict[str, Any],
    now: datetime,
    previous: dict[str, Any],
    days_override: int | None,
    totals: RunTotals,
    checkpoint: Callable[[bool], None],
    selected: frozenset[str],
) -> dict[str, Any]:
    table_id = f"{cfg['bucket']}.{table}"
    checkpoint(True)
    description = client.describe(table_id)
    if table == product_events.TABLE:
        return product_events.export(
            client=client,
            table_id=table_id,
            description=description,
            cfg=cfg,
            now=now,
            totals=totals,
            checkpoint=checkpoint,
        )
    kind = rows.table_kind(description.primary_key)
    today = now.date()
    since: date | None = None
    read_since: date | None = None
    read_column = "day"
    window_start = today - timedelta(days=_window_days(previous, now, cfg, days_override) - 1)
    if kind == rows.DAILY:
        since = window_start
        read_since = window_start
    if table in rows.INSTANCE_TABLES:
        from src.ops_export.instance_tables import read_instance_table

        view_columns, view_rows = read_instance_table(table, selected)
    else:
        view_columns = catalog[f"ops_{table}"]
        if rows.is_windowed_recent_table(table):
            recent_column = rows.time_column(view_columns)
            if recent_column is not None:
                read_since = window_start
                read_column = recent_column
        view_rows = repo.read_view(f"ops_{table}", view_columns, since_day=read_since, since_column=read_column)
    replace = rows.is_replace_table(table)
    if since is not None or replace:
        filters = [("instance", "eq", cfg["instance_slug"])]
        if since is not None:
            filters.append(("day", "ge", since.isoformat()))
        checkpoint(False)
        client.delete_rows(table_id, filters)
    imported = 0
    if view_rows:
        checkpoint(False)
        payload, imported = rows.build_csv(
            description.columns,
            description.primary_key,
            view_columns,
            view_rows,
            instance=cfg["instance_slug"],
            captured_at=now,
            as_of=today,
        )
        client.import_csv(table_id, payload)
        totals.bytes += len(payload)
    totals.rows += imported
    return {"status": "ok", "rows": imported}


def _run_tables(
    tables: list[str],
    *,
    client: StorageClient,
    repo: Any,
    catalog: dict[str, list[dict[str, str]]],
    cfg: dict[str, Any],
    now: datetime,
    state: dict[str, Any],
    days_override: int | None,
    run_id: str,
    holder: str,
) -> RunTotals:
    totals = RunTotals()
    known = state.get("tables") or {}

    def checkpoint(check_gate: bool) -> None:
        if not repo.claim_run(holder, now=datetime.now(UTC), ttl_s=settings.RUN_LEASE_S):
            raise RunAborted("claim_lost")
        if check_gate:
            closed = _gate_closed()
            if closed is not None:
                raise RunAborted(closed)

    for table in tables:
        previous = known.get(table) or {}
        outcome: dict[str, Any]
        try:
            outcome = _export_table(
                table,
                client=client,
                repo=repo,
                catalog=catalog,
                cfg=cfg,
                now=now,
                previous=previous,
                days_override=days_override,
                totals=totals,
                checkpoint=checkpoint,
                selected=frozenset(tables),
            )
            outcome["last_success_at"] = now.isoformat()
            if table != rows.STATUS_TABLE:
                totals.ok += 1
        except RunAborted:
            raise
        except TableMissing:
            _emit(
                logging.WARNING, "ops_export_table_missing", instance=cfg["instance_slug"], table=table, run_id=run_id
            )
            outcome = {"status": "missing", "last_success_at": previous.get("last_success_at")}
            totals.missing += 1
        except StorageError as exc:
            outcome = _failed(table, exc, previous, cfg, run_id)
            totals.failed += 1
            totals.failed_tables.append(table)
            totals.first_failure = totals.first_failure or exc
        except Exception as exc:  # noqa: BLE001
            wrapped = StorageError("read", type(exc).__name__)
            outcome = _failed(table, wrapped, previous, cfg, run_id)
            totals.failed += 1
            totals.failed_tables.append(table)
            totals.first_failure = totals.first_failure or wrapped
        repo.record_table(table, outcome)
    return totals


def _failed(
    table: str, exc: StorageError, previous: dict[str, Any], cfg: dict[str, Any], run_id: str
) -> dict[str, Any]:
    _emit(
        logging.WARNING,
        "ops_export_table_failed",
        instance=cfg["instance_slug"],
        run_id=run_id,
        table=table,
        step=exc.step,
        http_status=exc.http_status,
        attempt=exc.attempt,
        error_class=exc.error_class,
    )
    return {
        "status": "failed",
        "step": exc.step,
        "error_class": exc.error_class,
        "http_status": exc.http_status,
        "last_success_at": previous.get("last_success_at"),
    }


def _tables(catalog: dict[str, list[dict[str, str]]], cfg: dict[str, Any]) -> tuple[list[str], int]:
    from connectors.llm.routing import routing_enabled

    instance_tables = [t for t in rows.INSTANCE_TABLES if t != rows.ROUTING_TABLE or routing_enabled()]
    names = [rows.view_table_name(v) for v in catalog] + instance_tables
    if product_events.carries_events():
        names.append(product_events.TABLE)
    if cfg["include_recent"]:
        return names, 0
    kept = [n for n in names if not rows.is_recent_table(n)]
    return kept, len(names) - len(kept)


def tick(
    *, force: bool = False, days: int | None = None, now: datetime | None = None, trigger: str = "scheduler"
) -> dict[str, Any]:
    from src.repositories import ops_export_repo, use_pg

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    now = now or datetime.now(UTC)
    cfg = settings.settings()
    repo = ops_export_repo()
    state = repo.state()
    slug = cfg["instance_slug"]
    provisioned = state.get("provisioned_at") is not None
    token = _token() if (cfg["enabled"] or provisioned) else None
    last_success_age = _age_h(state.get("last_success_at") or state.get("provisioned_at"), now)

    def finish(label: str, **extra: Any) -> dict[str, Any]:
        if provisioned or cfg["enabled"]:
            _emit(
                logging.INFO,
                "ops_export_tick",
                instance=slug,
                state=label,
                last_success_age_h=_age_h(state.get("last_success_at"), now),
            )
        return {"status": label, **extra}

    if not cfg["enabled"] or not token:
        reason = "switch_off" if not cfg["enabled"] else "token_cleared"
        if provisioned:
            _emit(logging.INFO, "ops_export_disabled", instance=slug, reason=reason)
            return finish("disabled", reason=reason)
        _emit(logging.INFO, "ops_export_skipped", instance=slug, reason="not_configured")
        return {"status": "skipped", "reason": "not_configured"}

    if not provisioned:
        _emit(logging.INFO, "ops_export_skipped", instance=slug, reason="not_provisioned")
        return {"status": "skipped", "reason": "not_provisioned"}

    overdue_after = cfg["interval_hours"] + OVERDUE_GRACE_H
    if last_success_age is not None and last_success_age > overdue_after:
        _emit(
            logging.ERROR,
            "ops_export_overdue",
            instance=slug,
            last_success_age_h=last_success_age,
            last_error_class=state.get("last_error_class"),
        )

    connection_host = import_host = ""
    refusal: str | None
    try:
        connection_host, import_host = settings.storage_hosts(cfg["endpoint"])
        valid = (
            settings.valid_bucket(cfg["bucket"])
            and settings.valid_slug(slug)
            and settings.valid_project_id(cfg["project_id"])
        )
        refusal = None if valid else "invalid_destination"
    except settings.EndpointRefused:
        refusal = "endpoint_refused"
    if refusal is None and state.get("provisioned_slug") != slug:
        refusal = "slug_mismatch"
    if refusal is None and settings.is_pat(token) and not cfg["project_id"]:
        refusal = "project_id_required"
    if refusal is not None:
        _emit(
            logging.ERROR,
            "ops_export_push_failed",
            instance=slug,
            run_id=None,
            destination_host=None,
            bucket=cfg["bucket"],
            table=None,
            http_status=None,
            attempt=0,
            error_class=refusal,
            reason=refusal,
            tables_failed=0,
            paused=bool(state.get("paused")),
        )
        return finish("failing", reason=refusal)

    due = due_at(state, cfg)
    if not force and due is not None and now < due:
        return finish("paused" if state.get("paused") else "not_due", next_due_at=due.isoformat())

    holder = uuid4().hex
    if not repo.claim_run(holder, now=now, ttl_s=settings.RUN_LEASE_S):
        return finish("running")
    try:
        result = _run(
            repo=repo,
            cfg=cfg,
            state=state,
            token=token,
            hosts=(connection_host, import_host),
            now=now,
            days=days,
            trigger=trigger,
            holder=holder,
        )
        _emit(
            logging.INFO,
            "ops_export_tick",
            instance=slug,
            state=result["status"],
            last_success_age_h=_age_h(now if result["status"] == "ok" else state.get("last_success_at"), now),
        )
        return result
    except RunAborted as aborted:
        if aborted.reason == "claim_lost":
            _emit(
                logging.ERROR,
                "ops_export_push_failed",
                instance=slug,
                run_id=None,
                destination_host=connection_host,
                bucket=cfg["bucket"],
                table=None,
                http_status=None,
                attempt=0,
                error_class="claim_lost",
                reason="claim_lost",
                tables_failed=0,
                paused=bool(state.get("paused")),
            )
            return finish("failing", reason="claim_lost")
        _emit(logging.INFO, "ops_export_disabled", instance=slug, reason=aborted.reason)
        return finish("disabled", reason=aborted.reason)
    finally:
        repo.release_run(holder)


def _run(
    *,
    repo: Any,
    cfg: dict[str, Any],
    state: dict[str, Any],
    token: str,
    hosts: tuple[str, str],
    now: datetime,
    days: int | None,
    trigger: str,
    holder: str,
) -> dict[str, Any]:
    from src.audit_helpers import log_safe

    run_id = uuid4().hex[:12]
    slug = cfg["instance_slug"]
    started = time.monotonic()
    repo.set_state(last_attempt_at=now)
    catalog = repo.ops_view_columns()
    tables, skipped_recent = _tables(catalog, cfg)
    client = StorageClient(hosts[0], hosts[1], token, cfg["project_id"])
    totals = _run_tables(
        tables,
        client=client,
        repo=repo,
        catalog=catalog,
        cfg=cfg,
        now=now,
        state=state,
        days_override=days,
        run_id=run_id,
        holder=holder,
    )
    totals.skipped = totals.missing + skipped_recent
    duration_ms = int((time.monotonic() - started) * 1000)
    failed = totals.failed > 0 or (totals.ok == 0 and bool(tables))
    previous_failures = int(state.get("consecutive_failures") or 0)
    if not failed:
        repo.set_state(last_success_at=now, consecutive_failures=0, paused=False, last_error_class=None)
        if state.get("paused"):
            _emit(logging.INFO, "ops_export_resumed", instance=slug, consecutive_failures=0)
        _emit(
            logging.INFO,
            "ops_export_push_ok",
            instance=slug,
            run_id=run_id,
            window_days=days or cfg["window_days"],
            tables_ok=totals.ok,
            tables_skipped=totals.skipped,
            rows=totals.rows,
            bytes=totals.bytes,
            duration_ms=duration_ms,
            destination_host=hosts[0],
        )
        label = "ok"
    else:
        failures = previous_failures + 1
        paused = failures >= PAUSE_AFTER_FAILED_RUNS
        first = totals.first_failure
        error_class = first.error_class if first else "no_table_imported"
        repo.set_state(consecutive_failures=failures, paused=paused, last_error_class=error_class)
        _emit(
            logging.ERROR,
            "ops_export_push_failed",
            instance=slug,
            run_id=run_id,
            destination_host=hosts[0],
            bucket=cfg["bucket"],
            table=totals.failed_tables[0] if totals.failed_tables else None,
            http_status=first.http_status if first else None,
            attempt=first.attempt if first else 0,
            error_class=error_class,
            tables_failed=totals.failed,
            paused=paused,
        )
        if paused and not state.get("paused"):
            _emit(logging.ERROR, "ops_export_paused", instance=slug, consecutive_failures=failures)
        label = "failing"
    log_safe(
        user_id=None,
        action="ops_export.run",
        resource="ops_export",
        params={
            "run_id": run_id,
            "trigger": trigger,
            "tables_ok": totals.ok,
            "tables_failed": totals.failed,
            "tables_skipped": totals.skipped,
            "rows": totals.rows,
            "bytes": totals.bytes,
        },
        client_kind="scheduler",
    )
    return {
        "status": label,
        "run_id": run_id,
        "tables_ok": totals.ok,
        "tables_failed": totals.failed,
        "tables_skipped": totals.skipped,
        "rows": totals.rows,
        "bytes": totals.bytes,
    }
