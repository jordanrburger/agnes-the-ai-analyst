from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from src.workflows import data_sources
from src.workflows import definition_view as view
from src.workflows.actions.common import (
    authorize_plan,
    build_plan,
    contract_for,
    digest_of,
    reauthorize,
    rendered_input,
    validate_input,
)
from src.workflows.actions.common import require_switch
from src.workflows.actions.data_reads import activation_pins
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import AttemptRef, EffectPlan, SendResult, StepContext

MAX_PER_STEP = 500
DEFAULT_CEILING = 100
SNAPSHOT = "recipients_snapshot"
RESERVED = ("key", "email", "phone", "name")
_COLUMN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_PHONE = re.compile(r"^\+[1-9][0-9]{6,14}$")


def ceiling() -> int:
    from app.instance_config import get_value

    try:
        value = int(get_value("workflows", "recipients_max_per_run", default=DEFAULT_CEILING))
    except (TypeError, ValueError):
        value = DEFAULT_CEILING
    return min(max(value, 1), MAX_PER_STEP)


def column_problem(content: Mapping[str, Any]) -> str | None:
    for name in ("key", "email", "phone", "name"):
        value = content.get(name)
        if value is not None and not _COLUMN.match(str(value)):
            return f"{name!r} names a column: letters, digits and underscores"
    if not content.get("email") and not content.get("phone"):
        return "name the column with the email address, the phone number, or both"
    return None


def normal_email(value: Any) -> str | None:
    from src.workflows import mail_send

    text = str(value).strip().lower() if value is not None else ""
    return text if text and text.isascii() and mail_send.valid_address(text) else None


def normal_phone(value: Any) -> str | None:
    text = re.sub(r"[\s().-]", "", str(value)) if value is not None else ""
    return text if _PHONE.match(text) else None


def normalise(
    columns: list[str], rows: list[list[Any]], content: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    index = {name: position for position, name in enumerate(columns)}
    for role in ("key", "email", "phone", "name"):
        column = content.get(role)
        if column and column not in index:
            raise ActionRefused(f"the query returns no column {column!r} for {role}", code="recipients_column")
    recipients: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    keys: set[str] = set()
    addresses: set[str] = set()
    for row in rows:
        cells = {name: row[position] for name, position in index.items()}
        raw_key = cells.get(content["key"])
        key = str(raw_key).strip() if raw_key is not None else ""
        email = normal_email(cells.get(content["email"])) if content.get("email") else None
        phone = normal_phone(cells.get(content["phone"])) if content.get("phone") else None
        name = cells.get(content["name"]) if content.get("name") else None
        reason = None
        if not key:
            reason = "no key"
        elif content.get("email") and email is None and not (content.get("phone") and phone):
            reason = "no valid email address"
        elif content.get("phone") and not content.get("email") and phone is None:
            reason = "no valid phone number"
        elif key in keys:
            reason = "the same key twice"
        elif (email and email in addresses) or (phone and phone in addresses):
            reason = "the same address twice"
        if reason is not None:
            skipped.append({"key": key or None, "reason": reason})
            continue
        keys.add(key)
        addresses.update(a for a in (email, phone) if a)
        item = {name_: value for name_, value in cells.items() if name_ not in RESERVED}
        item.update({"key": key, "email": email, "phone": phone, "name": None if name is None else str(name)})
        recipients.append(item)
    return recipients, skipped


def _decision(ctx: StepContext) -> dict[str, Any]:
    from src.repositories import workflow_engine_repo

    row = workflow_engine_repo().get_step(ctx.step_run_id) or {}
    return dict(row.get("decision") or {})


def _snapshot(ctx: StepContext, content: Mapping[str, Any], tables: list[str]) -> dict[str, Any]:
    from src.repositories import workflow_engine_repo
    from src.workflows.fence import LeaseLost

    saved = _decision(ctx).get(SNAPSHOT)
    if isinstance(saved, dict) and saved.get("input_digest") == digest_of(dict(content)):
        return saved
    user = data_sources.owner_user(ctx.owner_user_id)
    result, table_ids = data_sources.run_pinned_query(content["sql"], tables, user)
    shaped = data_sources.shape_query_result(result, table_ids)
    if shaped["truncated"]:
        reason = getattr(result, "truncated_reason", None)
        limit = getattr(result, "truncated_limit", None)
        if shaped["row_count"] < len(result.rows) or not getattr(result, "truncated", False):
            reason, limit = "size_cap", data_sources.MAX_RESULT_BYTES
        snapshot = {
            "input_digest": digest_of(dict(content)),
            "over_cap": True,
            "found": shaped["row_count"],
            "truncated_reason": reason,
            "truncated_limit": limit,
        }
    else:
        recipients, skipped = normalise(shaped["columns"], shaped["rows"], content)
        snapshot = {
            "input_digest": digest_of(dict(content)),
            "recipients": recipients,
            "skipped": skipped,
            "sources": shaped["sources"],
            "found": len(recipients),
        }
    try:
        stored = workflow_engine_repo().merge_step_decision(
            ctx.root_run_id, ctx.step_run_id, {SNAPSHOT: snapshot}, fence=ctx.fence
        )
    except LeaseLost:
        raise
    except Exception as exc:
        raise ActionBlocked(
            f"the recipient list could not be saved ({type(exc).__name__})", code="record_failed"
        ) from exc
    if not stored:
        raise ActionBlocked("the recipient list could not be saved", code="record_failed")
    return snapshot


class AgnesRecipients:
    def plan(self, ctx: StepContext) -> EffectPlan:
        require_switch()
        contract = contract_for(ctx)
        content = validate_input(
            contract,
            rendered_input(ctx),
            limits={"sql": data_sources.MAX_SQL_CHARS, "max": MAX_PER_STEP},
        )
        declared = ctx.body.get("input") or {}
        if declared.get("sql") != content["sql"]:
            raise ActionRefused("the query must be written in the workflow definition", code="sql_not_fixed")
        problem = data_sources.static_sql_problem(content["sql"]) or column_problem(content)
        if problem is not None:
            raise ActionRefused(problem, code="sql_refused")
        pinned = (activation_pins(ctx).get("tables") or {}).get(ctx.step_name)
        if not isinstance(pinned, list):
            raise ActionRefused(
                f"step {ctx.step_name} has no tables pinned by the activation; activate the workflow again",
                code="tables_not_pinned",
            )
        found = data_sources.table_identities(content["sql"])
        data_sources.require_pinned(found, pinned)
        tables = sorted(found.values())
        snapshot = _snapshot(ctx, content, tables)
        cap = min(int(content["max"]), ceiling())
        if snapshot.get("over_cap") or int(snapshot.get("found") or 0) > cap:
            reason = snapshot.get("truncated_reason")
            limit = snapshot.get("truncated_limit")
            if reason == "row_ceiling" and limit is not None:
                if limit >= data_sources.MAX_ROWS:
                    guidance = (
                        f"Narrow the query to its fixed limit of {data_sources.MAX_ROWS:,} rows "
                        f"and at most {cap:,} recipients."
                    )
                elif limit >= cap:
                    guidance = f"Narrow the query to fit the step limit of {cap:,} recipients."
                else:
                    guidance = "Narrow the query or ask an admin to raise the ceiling."
                message = (
                    f"The recipient query reached the server row ceiling query.max_rows of {limit:,}. "
                    f"Nobody was contacted. {guidance}"
                )
            elif reason == "size_cap" and limit is not None:
                message = (
                    f"The recipient query reached its result size limit ({limit:,} bytes). "
                    "Nobody was contacted. Select fewer columns or narrow the query."
                )
            else:
                message = (
                    f"The query found more people than this step may contact in one run (at most {cap}), so nobody "
                    "was contacted. Narrow the query, or raise the step's max."
                )
            raise ActionRefused(message, code="recipients_over_cap")
        plan = build_plan(ctx, contract, content=content, destination={"tables": tables})
        return replace(
            plan,
            payload={
                **plan.payload,
                "recipients": snapshot["recipients"],
                "skipped": len(snapshot["skipped"]),
            },
        )

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        return authorize_plan(plan, ctx, connection=None)

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"recipients": [], "count": 0, "skipped": [], "sources": []}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            fresh = self.plan(ctx)
            if digest_of(fresh.payload) != digest_of(plan.payload):
                raise ActionBlocked("the recipient list changed after it was approved", code="plan_changed")
            reauthorize(plan, ctx, self.authorize(plan, ctx))
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        snapshot = _decision(ctx).get(SNAPSHOT) or {}
        output = {
            "recipients": list(plan.payload["recipients"]),
            "count": len(plan.payload["recipients"]),
            "skipped": list(snapshot.get("skipped") or []),
            "sources": list(snapshot.get("sources") or []),
        }
        return SendResult("accepted", output=output, response_digest=digest_of(output))


def approved_addresses(ctx: StepContext, raw: str, field: str) -> tuple[str, set[str]] | None:
    from src.repositories import workflow_engine_repo
    from src.workflows.actions.disclosure import pinned_definition

    definition, _ = pinned_definition(ctx)
    step = view.data_recipient_step(definition, raw, field, ctx.step_name)
    if step is None:
        return None
    addresses: set[str] = set()
    for row in workflow_engine_repo().steps_for_root(ctx.root_run_id):
        if row.get("run_id") != ctx.run_id or row.get("step_path") != step or row.get("state") != "succeeded":
            continue
        for item in (row.get("output") or {}).get("recipients") or []:
            value = item.get(field) if isinstance(item, Mapping) else None
            if isinstance(value, str) and value:
                addresses.add(value)
    return step, addresses


def executors() -> dict[str, Any]:
    return {data_sources.RECIPIENTS: AgnesRecipients()}


PREVIEW_SHOWN = 100


class PreviewRefused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def preview(definition: Mapping[str, Any], step: str, owner_user_id: str) -> dict[str, Any]:
    body = view.step_body(dict(definition), step)
    if body is None or (body.get("call") or body.get("action")) != data_sources.RECIPIENTS:
        raise PreviewRefused("step_not_recipients", f"step {step} is not an agnes.recipients step")
    content = dict(body.get("input") or {})
    sql = content.get("sql")
    problem = data_sources.static_sql_problem(sql) or column_problem(content)
    if problem is not None:
        raise PreviewRefused("sql_refused", problem)
    try:
        found = data_sources.table_identities(str(sql))
        denied = sorted(t for t in found if not data_sources.owner_can_read_table(owner_user_id, t))
        if denied:
            raise PreviewRefused("data_table_access", f"the workflow's owner cannot read {', '.join(denied)}")
        user = data_sources.owner_user(owner_user_id)
        result, table_ids = data_sources.run_pinned_query(str(sql), sorted(found.values()), user)
        shaped = data_sources.shape_query_result(result, table_ids)
        recipients, skipped = normalise(shaped["columns"], shaped["rows"], content)
    except ActionRefused as exc:
        raise PreviewRefused(exc.code or "query_refused", exc.message) from exc
    limit = content.get("max")
    cap = min(int(limit), ceiling()) if isinstance(limit, int) and not isinstance(limit, bool) else ceiling()
    over = bool(shaped["truncated"]) or len(recipients) > cap
    shown = [{k: item.get(k) for k in RESERVED} for item in recipients[:PREVIEW_SHOWN]]
    return {
        "step": step,
        "count": len(recipients),
        "cap": cap,
        "over_cap": over,
        "truncated": bool(shaped["truncated"]),
        "recipients": shown,
        "skipped": skipped[:PREVIEW_SHOWN],
        "skipped_count": len(skipped),
        "sources": shaped["sources"],
    }
