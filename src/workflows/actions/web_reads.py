from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.workflows import web_sources
from src.workflows.actions.common import (
    BINDING_REF,
    authorize_resources,
    binding_value,
    build_plan,
    contract_for,
    digest_of,
    reauthorize,
    rendered_input,
    require_switch,
    validate_input,
)
from src.workflows.actions.data_reads import _unchanged, activation_pins
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import AttemptRef, EffectPlan, SendResult, StepContext


def require_web_reads() -> None:
    require_switch()
    if not web_sources.enabled():
        raise ActionBlocked("web reads are switched off", code="feature_disabled")


def _domain_scope(ctx: StepContext, content: Mapping[str, Any]) -> list[str]:
    declared = (ctx.body.get("input") or {}).get("domains")
    rendered = content["domains"]
    if not isinstance(declared, list) or len(declared) != len(rendered):
        raise ActionRefused(
            "the domains of a web read are bindings fixed in the workflow", code="destination_not_fixed"
        )
    scope: set[str] = set()
    for raw, value in zip(declared, rendered, strict=True):
        match = BINDING_REF.match(raw) if isinstance(raw, str) else None
        if match is None:
            raise ActionRefused(
                "a web read names its domains with $bindings.<name>, never a value from a step",
                code="destination_not_fixed",
            )
        bound = binding_value(ctx.bindings, match.group(1), (web_sources.BINDING_KIND,))
        if bound is None or bound != value:
            raise ActionRefused(
                f"the domain {match.group(1)!r} no longer matches the binding fixed at activation",
                code="destination_changed",
            )
        scope.add(bound)
    pinned = (activation_pins(ctx).get("web_domains") or {}).get(ctx.step_name)
    if not isinstance(pinned, list) or sorted(str(item) for item in pinned) != sorted(scope):
        raise ActionRefused(
            f"the web domains of step {ctx.step_name} are not the ones pinned when the workflow was activated; "
            "activate the workflow again",
            code="web_domains_changed",
        )
    return sorted(scope)


def _fetched_links(ctx: StepContext, step: str) -> set[str]:
    from src.repositories import workflow_engine_repo

    repo = workflow_engine_repo()
    fetch_steps = {
        inv["step_run_id"]
        for inv in repo.invocations_for_root(ctx.root_run_id)
        if inv["contract_name"] == web_sources.FETCH and inv["state"] == "succeeded"
    }
    found: set[str] = set()
    seeded_ok: bool | None = None
    for row in repo.steps_for_root(ctx.root_run_id):
        if row["run_id"] != ctx.run_id or row["step_path"] != step or row["state"] != "succeeded":
            continue
        if row["id"] not in fetch_steps:
            if not (row.get("decision") or {}).get("seeded"):
                continue
            if seeded_ok is None:
                seeded_ok = _declares_fetch(ctx, step)
            if not seeded_ok:
                continue
        for result in (row.get("output") or {}).get("results") or []:
            for link in result.get("links") or []:
                if isinstance(link, Mapping) and isinstance(link.get("url"), str):
                    found.add(link["url"])
    return found


def _declares_fetch(ctx: StepContext, step: str) -> bool:
    from src.workflows import definition_view as view
    from src.workflows.actions.disclosure import pinned_definition

    definition, _ = pinned_definition(ctx)
    body = view.step_body(definition, step) or {}
    return (body.get("call") or body.get("action")) == web_sources.FETCH


def _urls(ctx: StepContext, content: Mapping[str, Any], scope: list[str]) -> list[str]:
    declared = (ctx.body.get("input") or {}).get("urls")
    rendered = content["urls"]
    if not isinstance(declared, list) or len(declared) != len(rendered):
        raise ActionRefused("the urls of a web read are written in the workflow", code="url_not_fixed")
    fetched: dict[str, set[str]] = {}
    out: list[str] = []
    for raw, value in zip(declared, rendered, strict=True):
        step = web_sources.link_reference_step(raw)
        if step is not None:
            if step not in fetched:
                fetched[step] = _fetched_links(ctx, step)
            if value not in fetched[step]:
                raise ActionRefused(
                    f"{value[:200]} is not a link the earlier web.fetch step {step!r} returned",
                    code="url_not_from_fetch",
                )
        elif raw != value or "$" in str(raw):
            raise ActionRefused(
                "a url is written in the workflow or taken unchanged from a link an earlier web.fetch returned",
                code="url_not_fixed",
            )
        try:
            url, host = web_sources.check_url(value)
        except web_sources.UrlRefused as exc:
            raise ActionRefused(exc.message, code=exc.code) from exc
        if not web_sources.host_in_scope(host, scope):
            raise ActionRefused(f"{host} is not one of the domains this step may read", code="domain_not_allowed")
        if url not in out:
            out.append(url)
    return out


def _spent(ctx: StepContext, *, claimed: bool = False) -> tuple[int, bool]:
    from src.repositories import workflow_engine_repo

    spent = 0
    own_done = False
    for inv in workflow_engine_repo().invocations_for_root(ctx.root_run_id):
        if inv["contract_name"] != web_sources.FETCH:
            continue
        if inv["invocation_key"] == ctx.invocation_key and inv["state"] == "succeeded":
            own_done = True
        counted = 0
        for receipt in inv["receipts"]:
            ref = str(receipt.get("provider_ref") or "")
            if ref.startswith("urls:") and ref[5:].isdigit():
                counted += int(ref[5:])
        in_flight = 1 if claimed and inv["invocation_key"] == ctx.invocation_key else 0
        unreceipted = max(len(inv["attempts"]) - len(inv["receipts"]) - in_flight, 0)
        spent += counted + unreceipted * web_sources.MAX_URLS
    return spent, own_done


class WebFetch:
    def _build(self, ctx: StepContext, *, check_budget: bool) -> EffectPlan:
        require_web_reads()
        contract = contract_for(ctx)
        content = validate_input(
            contract,
            rendered_input(ctx),
            limits={"urls": web_sources.MAX_URLS, "domains": web_sources.MAX_DOMAINS},
        )
        scope = _domain_scope(ctx, content)
        urls = _urls(ctx, content, scope)
        if check_budget:
            spent, own_done = _spent(ctx)
            if not own_done and spent + len(urls) > web_sources.RUN_URL_BUDGET:
                raise ActionRefused(
                    f"a run reads at most {web_sources.RUN_URL_BUDGET} web pages",
                    code="fetch_budget_exhausted",
                )
        return build_plan(ctx, contract, content={"urls": urls, "domains": scope}, destination={"domains": scope})

    def plan(self, ctx: StepContext) -> EffectPlan:
        return self._build(ctx, check_budget=True)

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        return authorize_resources(
            plan, ctx, connection=None, resources=tuple(str(item) for item in plan.destination["domains"])
        )

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"results": [], "sources": [f"{web_sources.SOURCE_KIND}:{d}" for d in plan.destination["domains"]]}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            _unchanged(self._build(ctx, check_budget=False), plan)
            reauthorize(plan, ctx, self.authorize(plan, ctx))
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message, permanent=True)
        urls = [str(url) for url in plan.payload["input"]["urls"]]
        domains = [str(item) for item in plan.destination["domains"]]
        used, _ = _spent(ctx, claimed=True)
        if used + len(urls) > web_sources.RUN_URL_BUDGET:
            return SendResult(
                "rejected",
                error=f"a run reads at most {web_sources.RUN_URL_BUDGET} web pages",
                permanent=True,
                provider_ref="urls:0",
            )
        results = web_sources.fetch_all(urls, domains)
        spent = f"urls:{len(urls)}"
        failed, permanent = web_sources.all_failed(results)
        if failed:
            return SendResult(
                "rejected", error=web_sources.failure_summary(results), permanent=permanent, provider_ref=spent
            )
        output = web_sources.shape_output(results, domains)
        return SendResult("accepted", output=output, provider_ref=spent, response_digest=digest_of(output))


def executors() -> dict[str, Any]:
    return {web_sources.FETCH: WebFetch()}
