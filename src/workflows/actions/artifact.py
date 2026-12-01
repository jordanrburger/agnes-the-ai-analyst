from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.artifacts.errors import ArtifactError
from src.workflows.actions import disclosure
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

MAX_MARKDOWN_CHARS = 500000
MAX_NOTE_CHARS = 200


class ArtifactUpdate:
    def plan(self, ctx: StepContext) -> EffectPlan:
        require_switch()
        contract = contract_for(ctx)
        content = validate_input(contract, rendered_input(ctx), limits={"markdown": MAX_MARKDOWN_CHARS})
        note = content.get("note")
        if isinstance(note, str) and len(note) > MAX_NOTE_CHARS:
            content["note"] = note[: MAX_NOTE_CHARS - 1].rstrip() + "…"
        destinations = verify_destinations(contract, ctx, content)
        disclosure.enforce(ctx, contract, destinations)
        destination = {d.path: d.value for d in destinations}
        return build_plan(ctx, contract, content=content, destination=destination)

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        return authorize_plan(plan, ctx, connection=None)

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"version": 0}

    def committed_output(self, ctx: StepContext, plan: EffectPlan, invocation_id: str) -> Mapping[str, Any] | None:
        from src.repositories import workflow_events_repo

        recorded = workflow_events_repo().artifact_write(ctx.artifact_id, invocation_id)
        if recorded is None:
            return None
        artifact_id = plan.payload["input"]["artifact"]
        return {"version": recorded, "ref": f"{artifact_id}:{recorded}"}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        from src.artifacts.service import service
        from src.repositories import artifacts_repo, workflow_events_repo
        from src.workflows.lifecycle import refuse_generic_publish

        try:
            fresh = self.plan(ctx)
            if digest_of(fresh.payload) != digest_of(plan.payload) or digest_of(fresh.destination) != digest_of(
                plan.destination
            ):
                raise ActionBlocked("the action changed between planning and sending", code="plan_changed")
            subject = reauthorize(plan, ctx, self.authorize(plan, ctx))
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        artifact_id = content["artifact"]
        events = workflow_events_repo()
        recorded = events.artifact_write(ctx.artifact_id, attempt.invocation_id)
        if recorded is not None:
            return SendResult(
                "accepted",
                output={"version": recorded},
                provider_ref=f"{artifact_id}:{recorded}",
                response_digest=digest_of({"artifact": artifact_id, "version": recorded}),
            )
        versions = artifacts_repo().list_versions(artifact_id, states=("live", "reserved"))
        newest = max((int(v["number"]) for v in versions), default=None)
        if newest is None:
            return SendResult("rejected", error="the artifact has no version to build on")

        def remember(conn: Any, written_artifact_id: str, number: int) -> None:
            events.record_artifact_write_in(
                conn,
                workflow_artifact_id=ctx.artifact_id,
                invocation_id=attempt.invocation_id,
                version_number=number,
                run_id=ctx.run_id,
            )

        try:
            refuse_generic_publish(artifact_id)
            written = service().submit_version(
                actor={"id": subject},
                artifact_id=artifact_id,
                content={"markdown": content["markdown"]},
                note=content.get("note"),
                base_version=newest,
                title=None,
                design_system_ref=None,
                require_head=True,
                in_version_txn=remember,
            )
        except ArtifactError as exc:
            return SendResult("rejected", error=f"{exc.__class__.__name__}: {str(exc)[:300]}")
        number = int(written["number"])
        return SendResult(
            "accepted",
            output={"version": number},
            provider_ref=f"{artifact_id}:{number}",
            response_digest=digest_of({"artifact": artifact_id, "version": number}),
        )
