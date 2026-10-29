from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.workflows import data_sources
from src.workflows.actions.common import (
    authorize_plan,
    build_plan,
    contract_for,
    digest_of,
    reauthorize,
    rendered_input,
    require_switch,
    validate_input,
    verify_destinations,
)
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import AttemptRef, EffectPlan, SendResult, StepContext


def require_data_reads() -> None:
    require_switch()
    if not data_sources.enabled():
        raise ActionBlocked("data reads are switched off", code="feature_disabled")


def activation_pins(ctx: StepContext) -> Mapping[str, Any]:
    from src.repositories import workflow_activations_repo

    row = workflow_activations_repo().get(ctx.activation_id)
    if row is None:
        raise ActionBlocked("the run's activation no longer exists", code="activation_inactive")
    return row.get("pins") or {}


def _unchanged(fresh: EffectPlan, plan: EffectPlan) -> None:
    if digest_of(fresh.payload) != digest_of(plan.payload) or digest_of(fresh.destination) != digest_of(
        plan.destination
    ):
        raise ActionBlocked("the action changed between planning and sending", code="plan_changed")


class AgnesQuery:
    def plan(self, ctx: StepContext) -> EffectPlan:
        require_data_reads()
        contract = contract_for(ctx)
        content = validate_input(contract, rendered_input(ctx), limits={"sql": data_sources.MAX_SQL_CHARS})
        declared = (ctx.body.get("input") or {}).get("sql")
        if declared != content["sql"]:
            raise ActionRefused("the query must be written in the workflow definition", code="sql_not_fixed")
        problem = data_sources.static_sql_problem(content["sql"])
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
        return build_plan(ctx, contract, content=content, destination={"tables": sorted(found.values())})

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        return authorize_plan(plan, ctx, connection=None)

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"columns": [], "rows": [], "row_count": 0, "truncated": False, "sources": []}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        from fastapi import HTTPException

        try:
            _unchanged(self.plan(ctx), plan)
            subject = reauthorize(plan, ctx, self.authorize(plan, ctx))
            user = data_sources.owner_user(subject)
            result, table_ids = data_sources.run_pinned_query(
                plan.payload["input"]["sql"], list(plan.destination["tables"]), user
            )
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        except HTTPException as exc:
            detail = exc.detail
            text = (
                str(detail.get("message") or detail.get("reason") or detail)
                if isinstance(detail, dict)
                else str(detail)
            )
            return SendResult("rejected", error=f"the query was refused ({exc.status_code}): {text[:300]}")
        output = data_sources.shape_query_result(result, table_ids)
        return SendResult("accepted", output=output, response_digest=digest_of(output))


class AgnesSearchCollection:
    def plan(self, ctx: StepContext) -> EffectPlan:
        require_data_reads()
        contract = contract_for(ctx)
        content = validate_input(
            contract,
            rendered_input(ctx),
            limits={"query": data_sources.MAX_SEARCH_CHARS, "top_k": data_sources.MAX_TOP_K},
        )
        content.setdefault("top_k", data_sources.DEFAULT_TOP_K)
        destination = verify_destinations(contract, ctx, content)[0]
        pinned = (activation_pins(ctx).get("collections") or {}).get(destination.binding)
        if pinned != destination.value:
            raise ActionRefused(
                f"the collection of step {ctx.step_name} is not the one pinned when the workflow was activated; "
                "activate the workflow again",
                code="collection_changed",
            )
        return build_plan(ctx, contract, content=content, destination={"collection": destination.value})

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        return authorize_plan(plan, ctx, connection=None)

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"results": [], "sources": [f"collection:{plan.destination['collection']}"]}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        from src.ingest.retrieval import SearchQueryTooBroad

        collection = str(plan.destination["collection"])
        content = plan.payload["input"]
        try:
            _unchanged(self.plan(ctx), plan)
            subject = reauthorize(plan, ctx, self.authorize(plan, ctx))
            if not data_sources.owner_can_read_collection(subject, collection):
                return SendResult("rejected", error="the workflow owner can no longer read this collection")
            results = data_sources.search_collection(subject, collection, content["query"], content["top_k"])
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        except SearchQueryTooBroad as exc:
            return SendResult(
                "rejected", error=f"the search query is too broad ({exc.reason}); use a more specific one"
            )
        output = {"results": results, "sources": [f"collection:{collection}"]}
        return SendResult("accepted", output=output, response_digest=digest_of(output))


def executors() -> dict[str, Any]:
    return {
        data_sources.QUERY: AgnesQuery(),
        data_sources.SEARCH: AgnesSearchCollection(),
    }
