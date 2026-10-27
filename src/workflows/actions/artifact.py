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
NOTE_MARKER = "[workflow:"


def marker_for(invocation_id: str) -> str:
    return f"{NOTE_MARKER}{invocation_id}]"


def written_version(
    versions: list[dict[str, Any]], invocation: Mapping[str, Any] | None, marker: str, subject: str
) -> int | None:
    for version in versions:
        if version.get("state") != "live" or version.get("finalized_at") is None:
            continue
        if version.get("author_user_id") != subject or not str(version.get("note") or "").endswith(marker):
            continue
        started = invocation.get("created_at") if invocation else None
        reserved = version.get("reserved_at")
        if started is not None and reserved is not None and reserved < started:
            continue
        return int(version["number"])
    return None


class ArtifactUpdate:
    def plan(self, ctx: StepContext) -> EffectPlan:
        require_switch()
        contract = contract_for(ctx)
        content = validate_input(
            contract, rendered_input(ctx), limits={"markdown": MAX_MARKDOWN_CHARS, "note": MAX_NOTE_CHARS}
        )
        destinations = verify_destinations(contract, ctx, content)
        disclosure.enforce(ctx, contract, destinations)
        destination = {d.path: d.value for d in destinations}
        return build_plan(ctx, contract, content=content, destination=destination)

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        return authorize_plan(plan, ctx, operation="artifact.update", connection=None)

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"version": 0}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        from src.artifacts.service import service
        from src.repositories import artifacts_repo, workflow_dispatch_repo
        from src.workflows.lifecycle import refuse_generic_publish

        try:
            fresh = self.plan(ctx)
            if digest_of(fresh.payload) != digest_of(plan.payload) or digest_of(fresh.destination) != digest_of(
                plan.destination
            ):
                raise ActionBlocked("the action changed between planning and sending", code="plan_changed")
            subject = reauthorize(plan, ctx, self.authorize(plan, ctx))
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        artifact_id = content["artifact"]
        marker = marker_for(attempt.invocation_id)
        versions = artifacts_repo().list_versions(artifact_id, states=("live", "reserved"))
        done = written_version(
            versions, workflow_dispatch_repo().get_invocation(attempt.invocation_id), marker, subject
        )
        if done is not None:
            return SendResult(
                "accepted",
                output={"version": done},
                provider_ref=f"{artifact_id}:{done}",
                response_digest=digest_of({"artifact": artifact_id, "version": done}),
            )
        if any(marker in str(v.get("note") or "") for v in versions):
            return SendResult("unknown", error="an earlier attempt left a version that is not finished")
        newest = max((int(v["number"]) for v in versions), default=None)
        if newest is None:
            return SendResult("rejected", error="the artifact has no version to build on")
        note = " ".join(part for part in (content.get("note"), marker) if part)
        try:
            refuse_generic_publish(artifact_id)
            written = service().submit_version(
                actor={"id": subject},
                artifact_id=artifact_id,
                content={"markdown": content["markdown"]},
                note=note,
                base_version=newest,
                title=None,
                design_system_ref=None,
                require_head=True,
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
