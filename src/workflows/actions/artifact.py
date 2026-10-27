from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.artifacts.errors import ArtifactError
from src.workflows.actions import disclosure
from src.workflows.actions.common import (
    authorize,
    build_plan,
    contract_for,
    digest_of,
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


class ArtifactUpdate:
    def plan(self, ctx: StepContext) -> EffectPlan:
        require_switch()
        contract = contract_for(ctx)
        content = validate_input(
            contract, rendered_input(ctx), limits={"markdown": MAX_MARKDOWN_CHARS, "note": MAX_NOTE_CHARS}
        )
        destinations = verify_destinations(contract, ctx, content)
        disclosure.enforce(ctx, contract, destinations)
        decision = authorize(
            ctx,
            contract,
            operation="artifact.update",
            connection=None,
            resources=tuple(d.value for d in destinations),
            content=content,
        )
        destination = {d.path: d.value for d in destinations}
        return build_plan(ctx, contract, content=content, destination=destination, decision=decision)

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"version": 0}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        from src.artifacts.service import service
        from src.repositories import artifacts_repo
        from src.workflows.lifecycle import refuse_generic_publish

        try:
            fresh = self.plan(ctx)
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        if (
            digest_of(fresh.payload) != digest_of(plan.payload)
            or digest_of(fresh.destination) != digest_of(plan.destination)
            or fresh.credential_subject_user_id != plan.credential_subject_user_id
        ):
            return SendResult(
                "rejected", error=ActionBlocked("the action changed between planning and sending").message
            )
        subject = plan.credential_subject_user_id
        if not subject:
            return SendResult("rejected", error="no credential subject was named")
        content = plan.payload["input"]
        artifact_id = content["artifact"]
        marker = marker_for(attempt.invocation_id)
        repo = artifacts_repo()
        versions = repo.list_versions(artifact_id, states=("live", "reserved"))
        for version in versions:
            if marker in str(version.get("note") or ""):
                number = int(version["number"])
                return SendResult(
                    "accepted",
                    output={"version": number},
                    provider_ref=f"{artifact_id}:{number}",
                    response_digest=digest_of({"artifact": artifact_id, "version": number}),
                )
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
