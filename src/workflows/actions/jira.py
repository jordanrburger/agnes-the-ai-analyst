from __future__ import annotations

import re
from collections.abc import Mapping
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from src.workflows.actions.common import digest_of
from src.workflows.actions.connected import JIRA_CREATE_ISSUE, _Base, _reply_error
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.actions.mcp import NotSent, as_list, call_connected_tool, first_value
from src.workflows.dsl import JIRA_PROJECT_PATTERN
from src.workflows.engine.executors import AttemptRef, EffectPlan, SendResult, StepContext

JIRA_ISSUE_TYPES = "getJiraProjectIssueTypesMetadata"
JIRA_ISSUE_TYPE_FIELDS = "getJiraIssueTypeMetaWithFields"

_ISSUE_KEY = re.compile(r"^[A-Z][A-Z0-9_]+-[0-9]+$")
_PROJECT = re.compile(JIRA_PROJECT_PATTERN)

FILLED_BY_THE_ACTION = frozenset({"summary", "description", "project", "issuetype", "reporter"})


def parse_project(value: str) -> tuple[str, str, str]:
    if not isinstance(value, str) or _PROJECT.match(value) is None:
        raise ValueError("a Jira project is '<site id>/<PROJECT KEY>/<issue type name>'")
    site, key, issue_type = value.split("/")
    return site, key, issue_type


def jira_envelope(data: Any) -> tuple[str, str | None, str | None]:
    if not isinstance(data, dict):
        return "unknown", None, "the Jira reply was not understood"
    if data.get("errors") or data.get("errorMessages"):
        return "rejected", None, "Jira refused the issue"
    candidate = data.get("key")
    if not candidate and isinstance(data.get("issue"), dict):
        candidate = data["issue"].get("key")
    if not isinstance(candidate, str) or _ISSUE_KEY.match(candidate) is None:
        return "unknown", None, "Jira returned no issue key"
    return "accepted", candidate, None


def _field_entries(meta: Any) -> list[Mapping[str, Any]] | None:
    if not isinstance(meta, dict):
        return None
    for name in ("fields", "values"):
        value = meta.get(name)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            return [{"fieldId": key, **item} for key, item in value.items() if isinstance(item, dict)]
    return None


def extra_required_fields(meta: Any) -> list[str] | None:
    entries = _field_entries(meta)
    if entries is None:
        return None
    extra: list[str] = []
    for entry in entries:
        identifier = first_value(entry, "fieldId", "key", "id")
        if identifier is None or str(identifier) in FILLED_BY_THE_ACTION:
            continue
        if entry.get("required") is True and not entry.get("hasDefaultValue"):
            extra.append(str(first_value(entry, "name") or identifier))
    return extra


def description_required(meta: Any) -> bool:
    for entry in _field_entries(meta) or []:
        if first_value(entry, "fieldId", "key", "id") == "description":
            return entry.get("required") is True and not entry.get("hasDefaultValue")
    return False


MAX_PAGES = 10
ISSUE_TYPES_PAGE = 200
FIELDS_PAGE = 50


def _pages(
    source: dict[str, Any],
    subject: str,
    tool: str,
    arguments: dict[str, Any],
    page_size: int,
    items_of: Any,
    found: Any = None,
    recheck: Callable[[], None] | None = None,
) -> tuple[list[Any], bool]:
    extra: dict[str, Any] = {"recheck": recheck} if recheck is not None else {}
    items: list[Any] = []
    start = 0
    for _ in range(MAX_PAGES):
        reply = call_connected_tool(
            source,
            tool,
            {**arguments, "startAt": start, "maxResults": page_size},
            subject_user_id=subject,
            **extra,
        )
        if reply.is_error:
            raise RuntimeError(_reply_error(reply))
        batch = items_of(reply.data)
        if batch is None:
            return items, False
        items.extend(batch)
        if found is not None and found(batch):
            return items, True
        effective = page_size
        if isinstance(reply.data, dict):
            echoed = reply.data.get("maxResults")
            if isinstance(echoed, int) and not isinstance(echoed, bool) and echoed > 0:
                effective = echoed
        if not batch or len(batch) < effective:
            return items, True
        start += len(batch)
    return items, False


def fetch_required_fields(
    source: dict[str, Any],
    subject: str,
    site: str,
    project: str,
    issue_type: str,
    recheck: Callable[[], None] | None = None,
) -> tuple[list[str], bool] | None:
    def matches(batch: list[Any]) -> bool:
        return any(first_value(item, "name") == issue_type for item in batch)

    types, complete = _pages(
        source,
        subject,
        JIRA_ISSUE_TYPES,
        {"cloudId": site, "projectIdOrKey": project},
        ISSUE_TYPES_PAGE,
        lambda data: as_list(data, "issueTypes"),
        matches,
        recheck,
    )
    type_id = next((first_value(item, "id") for item in types if first_value(item, "name") == issue_type), None)
    if type_id is None:
        if not complete:
            return None
        raise LookupError(f"the project has no issue type {issue_type!r}")
    entries, complete = _pages(
        source,
        subject,
        JIRA_ISSUE_TYPE_FIELDS,
        {"cloudId": site, "projectIdOrKey": project, "issueTypeId": str(type_id)},
        FIELDS_PAGE,
        _field_entries,
        None,
        recheck,
    )
    if not complete:
        return None
    merged = {"fields": entries}
    extra = extra_required_fields(merged)
    return None if extra is None else (extra, description_required(merged))


class JiraCreateIssue(_Base):
    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        key = "SIM-" + str(int(digest_of(plan.payload)[7:15], 16) % 100000 + 1)
        return {"ref": key, "key": key}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            source, subject = self._prepare(ctx, plan)
            content = plan.payload["input"]
            site, project, issue_type = parse_project(content["project"])
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        except ValueError as exc:
            return SendResult("rejected", error=str(exc))
        recheck = self._recheck(ctx, plan, subject)
        if "description" not in content:
            try:
                needed = fetch_required_fields(source, subject, site, project, issue_type, recheck)
            except ActionBlocked:
                raise
            except NotSent as exc:
                return SendResult("rejected", error=str(exc))
            except Exception:  # noqa: BLE001
                return SendResult("rejected", error="could not check whether the issue type requires a description")
            if needed is None:
                return SendResult("rejected", error="could not check whether the issue type requires a description")
            if needed[1]:
                return SendResult("rejected", error=f"issue type {issue_type} requires a description")
        arguments: dict[str, Any] = {
            "cloudId": site,
            "projectKey": project,
            "issueTypeName": issue_type,
            "summary": content["summary"],
        }
        if "description" in content:
            arguments["description"] = content["description"]
        try:
            reply = call_connected_tool(
                source, JIRA_CREATE_ISSUE, arguments, subject_user_id=subject, recheck=recheck
            )
        except NotSent as exc:
            return SendResult("rejected", error=str(exc))
        if reply.is_error:
            return SendResult("rejected", error=_reply_error(reply), response_digest=reply.digest)
        outcome, key, error = jira_envelope(reply.data)
        if outcome != "accepted":
            return SendResult(outcome, error=error, response_digest=reply.digest)
        return SendResult(
            "accepted",
            output={"ref": key, "key": key},
            provider_ref=key,
            response_digest=reply.digest,
            cost_usd=Decimal(0),
        )
