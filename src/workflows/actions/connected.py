from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from src.workflows.actions import disclosure
from src.workflows.actions.common import (
    authorize,
    build_plan,
    contract_for,
    digest_of,
    find_connection,
    rendered_input,
    require_switch,
    validate_input,
    verify_destinations,
)
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.actions.mcp import NotSent, as_list, call_connected_tool, first_value, text_of
from src.workflows.engine.executors import AttemptRef, EffectPlan, SendResult, StepContext

LINEAR_LIST_ISSUES = "list_issues"
LINEAR_LIST_COMMENTS = "list_comments"
LINEAR_CREATE_COMMENT = "create_comment"
SLACK_POST_MESSAGE = "slack_send_message"

MAX_ISSUES = 50
MAX_COMMENTS_PER_ISSUE = 50
MAX_COMMENTS = 200

LIMITS: dict[str, dict[str, int]] = {
    "linear.create_comment": {"body": 20000},
    "slack.post_message": {"text": 39000},
}

PROVIDERS = {
    "linear.read_issues": "linear",
    "linear.read_comments": "linear",
    "linear.create_comment": "linear",
    "slack.post_message": "slack",
}

TOOLS = {
    "linear.read_issues": LINEAR_LIST_ISSUES,
    "linear.read_comments": LINEAR_LIST_COMMENTS,
    "linear.create_comment": LINEAR_CREATE_COMMENT,
    "slack.post_message": SLACK_POST_MESSAGE,
}


def _plan(ctx: StepContext) -> tuple[EffectPlan, dict[str, Any]]:
    require_switch()
    contract = contract_for(ctx)
    provider = PROVIDERS.get(contract.name)
    if provider is None:
        raise ActionRefused(f"{contract.name} is not a connected-source action", code="unknown_contract")
    content = validate_input(contract, rendered_input(ctx), limits=LIMITS.get(contract.name))
    destinations = verify_destinations(contract, ctx, content)
    source = find_connection(ctx, provider)
    disclosure.enforce(ctx, contract, destinations)
    decision = authorize(
        ctx,
        contract,
        operation=TOOLS[contract.name],
        connection=str(source["id"]),
        resources=tuple(d.value for d in destinations),
        content=content,
    )
    destination = {d.path: d.value for d in destinations}
    destination["connection"] = str(source["id"])
    destination["tool"] = TOOLS[contract.name]
    plan = build_plan(ctx, contract, content=content, destination=destination, decision=decision)
    return plan, source


def _reply_error(reply: Any) -> str:
    return (reply.error_text or reply.text or "the connected source reported an error")[:500]


class _Base:
    def plan(self, ctx: StepContext) -> EffectPlan:
        return _plan(ctx)[0]

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"ref": "simulated:" + digest_of(plan.payload)[7:19]}

    def _deliver(
        self, ctx: StepContext, plan: EffectPlan, tool: str, arguments: dict[str, Any], source: dict[str, Any]
    ) -> Any:
        return call_connected_tool(source, tool, arguments, subject_user_id=plan.credential_subject_user_id)

    def _recheck(self, ctx: StepContext, plan: EffectPlan) -> dict[str, Any]:
        fresh, source = _plan(ctx)
        if (
            digest_of(fresh.payload) != digest_of(plan.payload)
            or digest_of(fresh.destination) != digest_of(plan.destination)
            or fresh.credential_subject_user_id != plan.credential_subject_user_id
            or fresh.consent_id != plan.consent_id
        ):
            raise ActionBlocked("the action changed between planning and sending", code="plan_changed")
        return source


class LinearReadIssues(_Base):
    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source = self._recheck(ctx, plan)
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        arguments: dict[str, Any] = {"project": content["project"], "limit": MAX_ISSUES}
        if "since" in content:
            arguments["updatedAt"] = content["since"]
        try:
            reply = self._deliver(ctx, plan, LINEAR_LIST_ISSUES, arguments, source)
        except NotSent as exc:
            return SendResult("rejected", error=str(exc))
        if reply.is_error:
            return SendResult("rejected", error=_reply_error(reply), response_digest=reply.digest)
        return SendResult("accepted", output={"issues": normalize_issues(reply.data)}, response_digest=reply.digest)


class LinearReadComments(_Base):
    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source = self._recheck(ctx, plan)
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        listing: dict[str, Any] = {"project": content["project"], "limit": MAX_ISSUES}
        if "since" in content:
            listing["updatedAt"] = content["since"]
        comments: list[dict[str, Any]] = []
        digests: list[str] = []
        try:
            issues = self._deliver(ctx, plan, LINEAR_LIST_ISSUES, listing, source)
            digests.append(issues.digest)
            if issues.is_error:
                return SendResult("rejected", error=_reply_error(issues), response_digest=issues.digest)
            for issue in normalize_issues(issues.data)[:MAX_ISSUES]:
                reply = self._deliver(
                    ctx, plan, LINEAR_LIST_COMMENTS, {"issueId": issue["id"], "limit": MAX_COMMENTS_PER_ISSUE}, source
                )
                digests.append(reply.digest)
                if reply.is_error:
                    return SendResult("rejected", error=_reply_error(reply), response_digest=reply.digest)
                comments.extend(normalize_comments(reply.data, issue["id"], content.get("since")))
                if len(comments) >= MAX_COMMENTS:
                    break
        except NotSent as exc:
            return SendResult("rejected", error=str(exc))
        return SendResult("accepted", output={"comments": comments[:MAX_COMMENTS]}, response_digest=digest_of(digests))


class LinearCreateComment(_Base):
    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source = self._recheck(ctx, plan)
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        arguments = {"issueId": content["issue"], "body": content["body"]}
        return _write(self, ctx, plan, LINEAR_CREATE_COMMENT, arguments, source, ("id", "commentId"))


class SlackPostMessage(_Base):
    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source = self._recheck(ctx, plan)
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        arguments = {"channel_id": content["channel"], "message": content["text"]}
        return _write(self, ctx, plan, SLACK_POST_MESSAGE, arguments, source, ("ts", "message_ts", "id"))


def _write(
    executor: _Base,
    ctx: StepContext,
    plan: EffectPlan,
    tool: str,
    arguments: dict[str, Any],
    source: dict[str, Any],
    ref_names: tuple[str, ...],
) -> SendResult:
    try:
        reply = executor._deliver(ctx, plan, tool, arguments, source)
    except NotSent as exc:
        return SendResult("rejected", error=str(exc))
    if reply.is_error:
        return SendResult("rejected", error=_reply_error(reply), response_digest=reply.digest)
    ref = first_value(reply.data, *ref_names)
    if ref is None and isinstance(reply.data, dict):
        for nested in ("comment", "message", "result"):
            ref = first_value(reply.data.get(nested), *ref_names)
            if ref is not None:
                break
    provider_ref = str(ref) if ref is not None else None
    return SendResult(
        "accepted",
        output={"ref": provider_ref or reply.digest[:19]},
        provider_ref=provider_ref,
        response_digest=reply.digest,
        cost_usd=Decimal(0),
    )


def normalize_issues(data: Any) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for item in as_list(data, "issues"):
        identifier = first_value(item, "id")
        title = first_value(item, "title")
        if identifier is None or title is None:
            continue
        entry: dict[str, Any] = {"id": str(identifier), "title": str(title)}
        human = first_value(item, "identifier")
        if human is not None:
            entry["identifier"] = str(human)
        state = text_of(first_value(item, "state", "status"))
        if state is not None:
            entry["state"] = state
        revision = first_value(item, "updatedAt", "updated_at", "revision")
        if revision is not None:
            entry["revision"] = str(revision)
        issues.append(entry)
    return issues


def normalize_comments(data: Any, issue_id: str, since: Any) -> list[dict[str, Any]]:
    comments: list[dict[str, Any]] = []
    for item in as_list(data, "comments"):
        identifier = first_value(item, "id")
        body = first_value(item, "body", "text")
        if identifier is None or body is None:
            continue
        revision = first_value(item, "updatedAt", "updated_at", "createdAt", "created_at", "revision")
        if since and revision is not None and str(revision) < str(since):
            continue
        entry: dict[str, Any] = {"id": str(identifier), "issue_id": issue_id, "text": str(body)}
        author = first_value(item, "author", "user")
        author_name = text_of(author) if author is not None else None
        if isinstance(author, dict):
            author_name = text_of(first_value(author, "name", "displayName", "email"))
        if author_name is not None:
            entry["author"] = author_name
        if revision is not None:
            entry["revision"] = str(revision)
        comments.append(entry)
    return comments


def executors() -> dict[str, Any]:
    return {
        "linear.read_issues": LinearReadIssues(),
        "linear.read_comments": LinearReadComments(),
        "linear.create_comment": LinearCreateComment(),
        "slack.post_message": SlackPostMessage(),
    }
