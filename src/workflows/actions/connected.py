from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows import presets
from src.workflows.actions import disclosure
from src.workflows.actions.common import (
    authorize_plan,
    build_plan,
    contract_for,
    digest_of,
    find_connection,
    reauthorize,
    rendered_input,
    require_switch,
    validate_input,
    verify_destinations,
)
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.actions.mcp import NotSent, call_connected_tool, first_value, strict_list, text_of
from src.workflows.engine.executors import AttemptRef, EffectPlan, SendResult, StepContext

LINEAR_LIST_ISSUES = "list_issues"
LINEAR_LIST_COMMENTS = "list_comments"
LINEAR_CREATE_COMMENT = "save_comment"
SLACK_POST_MESSAGE = "slack_send_message"
JIRA_CREATE_ISSUE = "createJiraIssue"

MAX_ISSUES = 50
MAX_COMMENTS_PER_ISSUE = 50
MAX_COMMENTS = 200

LIMITS: dict[str, dict[str, int]] = {
    "linear.create_comment": {"body": 20000},
    "slack.post_message": {"text": 39000},
    "jira.create_issue": {"summary": 255, "description": 30000},
}

PROVIDERS = {
    **{name: preset.provider for name, preset in contract_registry.PRESETS.items()},
    "linear.read_comments": "linear",
    "linear.create_comment": "linear",
    "slack.post_message": "slack",
    "jira.create_issue": "jira",
}

TOOLS = {
    **{name: preset.tool for name, preset in contract_registry.PRESETS.items()},
    "linear.read_comments": LINEAR_LIST_COMMENTS,
    "linear.create_comment": LINEAR_CREATE_COMMENT,
    "slack.post_message": SLACK_POST_MESSAGE,
    "jira.create_issue": JIRA_CREATE_ISSUE,
}


def _plan(ctx: StepContext) -> tuple[EffectPlan, dict[str, Any]]:
    require_switch()
    contract = contract_for(ctx)
    provider = PROVIDERS.get(contract.name)
    if provider is None:
        raise ActionRefused(f"{contract.name} is not a connected-source action", code="unknown_contract")
    content = validate_input(contract, rendered_input(ctx), limits=LIMITS.get(contract.name))
    preset = contract_registry.PRESETS.get(contract.name)
    if preset is not None:
        presets.arguments(preset, content)
    destinations = verify_destinations(contract, ctx, content)
    source = find_connection(ctx, provider)
    disclosure.enforce(ctx, contract, destinations)
    destination = {d.path: d.value for d in destinations}
    destination["connection"] = str(source["id"])
    destination["tool"] = TOOLS[contract.name]
    return build_plan(ctx, contract, content=content, destination=destination), source


class UnrecognisedReply(Exception):
    pass


def _reply_error(reply: Any) -> str:
    return (reply.error_text or "the connected source reported an error")[:300]


class _Base:
    def plan(self, ctx: StepContext) -> EffectPlan:
        return _plan(ctx)[0]

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        return authorize_plan(plan, ctx, connection=str(plan.destination.get("connection")))

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"ref": "simulated:" + digest_of(plan.payload)[7:19]}

    def _prepare(self, ctx: StepContext, plan: EffectPlan) -> tuple[dict[str, Any], str]:
        fresh, source = _plan(ctx)
        if digest_of(fresh.payload) != digest_of(plan.payload) or digest_of(fresh.destination) != digest_of(
            plan.destination
        ):
            raise ActionBlocked("the action changed between planning and sending", code="plan_changed")
        subject = reauthorize(plan, ctx, self.authorize(plan, ctx))
        return source, subject

    def _recheck(self, ctx: StepContext, plan: EffectPlan, subject: str, attempt: AttemptRef) -> Callable[[], None]:
        def check() -> None:
            from src.workflows import approvals

            try:
                _, current = self._prepare(ctx, plan)
                if current != subject:
                    raise ActionBlocked(
                        "the credential subject changed since the action was planned", code="plan_changed"
                    )
                problem = approvals.approver_problem(ctx, attempt.invocation_id, plan)
                if problem:
                    raise ActionBlocked(problem, code="approver_unavailable")
            except ActionBlocked:
                raise
            except ActionRefused as exc:
                raise ActionBlocked(exc.message, code=exc.code) from None
            except Exception as exc:  # noqa: BLE001
                raise ActionBlocked(f"the action could not be rechecked: {type(exc).__name__}") from None

        return check


class PresetRead(_Base):
    def __init__(self, preset: presets.Preset) -> None:
        self.preset = preset

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source, subject = self._prepare(ctx, plan)
            arguments = presets.arguments(self.preset, plan.payload["input"])
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        try:
            reply = call_connected_tool(
                source,
                self.preset.tool,
                arguments,
                subject_user_id=subject,
                recheck=self._recheck(ctx, plan, subject, attempt),
            )
        except NotSent as exc:
            return SendResult(exc.outcome, error=str(exc))
        if reply.is_error:
            return SendResult("rejected", error=_reply_error(reply), response_digest=reply.digest)
        try:
            output = presets.map_reply(self.preset, reply.data, contract_registry.group_label(self.preset.name))
        except presets.UnreadableReply as exc:
            return SendResult("rejected", error=str(exc), response_digest=reply.digest)
        return SendResult("accepted", output=output, response_digest=reply.digest)


def preset_executor(name: str) -> PresetRead:
    return PresetRead(contract_registry.PRESETS[name])


class LinearReadComments(_Base):
    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source, subject = self._prepare(ctx, plan)
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        listing: dict[str, Any] = {"project": content["project"], "limit": MAX_ISSUES}
        if "since" in content:
            listing["updatedAt"] = content["since"]
        comments: list[dict[str, Any]] = []
        digests: list[str] = []
        try:
            recheck = self._recheck(ctx, plan, subject, attempt)
            issues = call_connected_tool(source, LINEAR_LIST_ISSUES, listing, subject_user_id=subject, recheck=recheck)
            digests.append(issues.digest)
            if issues.is_error:
                return SendResult("rejected", error=_reply_error(issues), response_digest=issues.digest)
            for issue in normalize_issues(issues.data)[:MAX_ISSUES]:
                reply = call_connected_tool(
                    source,
                    LINEAR_LIST_COMMENTS,
                    {"issueId": issue["id"], "limit": MAX_COMMENTS_PER_ISSUE},
                    subject_user_id=subject,
                    recheck=recheck,
                )
                digests.append(reply.digest)
                if reply.is_error:
                    return SendResult("rejected", error=_reply_error(reply), response_digest=reply.digest)
                comments.extend(normalize_comments(reply.data, issue["id"], content.get("since")))
                if len(comments) >= MAX_COMMENTS:
                    break
        except NotSent as exc:
            return SendResult(exc.outcome, error=str(exc))
        except UnrecognisedReply as exc:
            return SendResult("rejected", error=str(exc), response_digest=digest_of(digests))
        return SendResult("accepted", output={"comments": comments[:MAX_COMMENTS]}, response_digest=digest_of(digests))


class LinearCreateComment(_Base):
    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source, subject = self._prepare(ctx, plan)
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        arguments = {"issueId": content["issue"], "body": content["body"]}
        return _write(
            source,
            subject,
            LINEAR_CREATE_COMMENT,
            arguments,
            linear_envelope,
            self._recheck(ctx, plan, subject, attempt),
        )


class SlackPostMessage(_Base):
    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source, subject = self._prepare(ctx, plan)
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        arguments = {"channel_id": content["channel"], "message": content["text"]}
        return _write(
            source, subject, SLACK_POST_MESSAGE, arguments, slack_envelope, self._recheck(ctx, plan, subject, attempt)
        )


def slack_envelope(data: Any) -> tuple[str, str | None, str | None]:
    if not isinstance(data, dict) or not isinstance(data.get("ok"), bool):
        return "unknown", None, "the Slack reply was not understood"
    if data["ok"] is False:
        code = str(data.get("error") or "unknown_error")
        return (
            "rejected",
            None,
            "Slack refused the message: " + "".join(c for c in code if c.isalnum() or c == "_")[:60],
        )
    ts = data.get("ts") or data.get("message_ts")
    if isinstance(data.get("message"), dict):
        ts = ts or data["message"].get("ts")
    if not isinstance(ts, str | int | float) or isinstance(ts, bool) or str(ts) == "":
        return "unknown", None, "Slack said ok but returned no message id"
    return "accepted", str(ts), None


def linear_envelope(data: Any) -> tuple[str, str | None, str | None]:
    if not isinstance(data, dict):
        return "unknown", None, "the Linear reply was not understood"
    if data.get("success") is False or data.get("error"):
        return "rejected", None, "Linear refused the comment"
    candidate = data.get("id")
    if not candidate and isinstance(data.get("comment"), dict):
        candidate = data["comment"].get("id")
    if not isinstance(candidate, str) or not candidate:
        return "unknown", None, "Linear returned no comment id"
    return "accepted", candidate, None


def _write(
    source: dict[str, Any],
    subject: str,
    tool: str,
    arguments: dict[str, Any],
    envelope: Any,
    recheck: Callable[[], None],
) -> SendResult:
    try:
        reply = call_connected_tool(source, tool, arguments, subject_user_id=subject, recheck=recheck)
    except NotSent as exc:
        return SendResult(exc.outcome, error=str(exc))
    if reply.is_error:
        return SendResult("rejected", error=_reply_error(reply), response_digest=reply.digest)
    outcome, ref, error = envelope(reply.data)
    if outcome != "accepted":
        return SendResult(outcome, error=error, response_digest=reply.digest)
    return SendResult(
        "accepted",
        output={"ref": ref},
        provider_ref=ref,
        response_digest=reply.digest,
        cost_usd=Decimal(0),
    )


def normalize_issues(data: Any) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    items = strict_list(data, "issues")
    if items is None:
        raise UnrecognisedReply("the Linear reply was not a list of issues")
    for item in items:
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
    if items and not issues:
        raise UnrecognisedReply("none of the issues in the Linear reply could be read")
    return issues


def normalize_comments(data: Any, issue_id: str, since: Any) -> list[dict[str, Any]]:
    comments: list[dict[str, Any]] = []
    items = strict_list(data, "comments")
    if items is None:
        raise UnrecognisedReply("the Linear reply was not a list of comments")
    readable = 0
    for item in items:
        identifier = first_value(item, "id")
        body = first_value(item, "body", "text")
        if identifier is None or body is None:
            continue
        readable += 1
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
    if items and not readable:
        raise UnrecognisedReply("none of the comments in the Linear reply could be read")
    return comments


def executors() -> dict[str, Any]:
    return {
        **{name: PresetRead(preset) for name, preset in contract_registry.PRESETS.items()},
        "linear.read_comments": LinearReadComments(),
        "linear.create_comment": LinearCreateComment(),
        "slack.post_message": SlackPostMessage(),
    }
