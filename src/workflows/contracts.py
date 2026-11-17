from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal

from src.workflows import web_sources

Effect = Literal["read", "write"]
Retry = Literal["safe", "keyed", "once"]
CredentialSource = Literal["owner_connection", "consenter_connection", "owner_service"]

EFFECTS = ("read", "write")
RETRIES = ("safe", "keyed", "once")
CREDENTIAL_SOURCES = ("owner_connection", "consenter_connection", "owner_service")


@dataclass(frozen=True)
class DestinationField:
    path: str
    binding_kinds: tuple[str, ...]
    allow_literal: bool = True
    required: bool = True


@dataclass(frozen=True)
class InputField:
    name: str
    required: bool = True
    destination: bool = False
    schema: str = "string"


@dataclass(frozen=True)
class ActionContract:
    name: str
    title: str
    provider: str
    effect: Effect
    credential_source: CredentialSource
    retry: Retry
    destinations: tuple[DestinationField, ...]
    inputs: tuple[InputField, ...]
    output_schema: dict[str, Any]
    via: Literal["call", "agent_step"] = "call"
    source_label: str | None = None
    audience_kind: str | None = None
    mcp_tool: str | None = None
    mcp_destination_args: tuple[tuple[str, str], ...] = ()
    mcp_forbidden_args: tuple[str, ...] = ()
    sender_binding: str | None = None
    requires_person_approval: bool = False
    switch: str | None = None
    derived_sources: bool = False
    asynchronous: bool = False
    policy_revision: int | None = None

    def definition(self) -> dict[str, Any]:
        body = self._base_definition()
        if self.sender_binding is not None:
            body["sender_binding"] = self.sender_binding
        if self.requires_person_approval:
            body["requires_person_approval"] = True
        if self.derived_sources:
            body["derived_sources"] = True
        if self.asynchronous:
            body["asynchronous"] = True
        if self.policy_revision is not None:
            body["policy_revision"] = self.policy_revision
        return body

    def _base_definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "provider": self.provider,
            "effect": self.effect,
            "credential_source": self.credential_source,
            "retry": self.retry,
            "via": self.via,
            "destinations": [
                {
                    "path": d.path,
                    "binding_kinds": list(d.binding_kinds),
                    "allow_literal": d.allow_literal,
                    **({} if d.required else {"required": False}),
                }
                for d in self.destinations
            ],
            "inputs": [{"name": i.name, "required": i.required, "type": i.schema} for i in self.inputs],
            "output_schema": self.output_schema,
            "source_label": self.source_label,
            "audience_kind": self.audience_kind,
        }

    def fingerprint(self) -> str:
        payload = json.dumps(self.definition(), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def public(self) -> dict[str, Any]:
        return {**self.definition(), "title": self.title, "fingerprint": self.fingerprint()}


_LINEAR_COMMENTS = {
    "type": "object",
    "properties": {
        "comments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "issue_id": {"type": "string"},
                    "author": {"type": "string"},
                    "text": {"type": "string"},
                    "revision": {"type": "string"},
                },
                "required": ["id", "text"],
            },
        }
    },
    "required": ["comments"],
}

_LINEAR_ISSUES = {
    "type": "object",
    "properties": {
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "identifier": {"type": "string"},
                    "title": {"type": "string"},
                    "state": {"type": "string"},
                    "revision": {"type": "string"},
                },
                "required": ["id", "title"],
            },
        }
    },
    "required": ["issues"],
}

_QUERY_RESULT = {
    "type": "object",
    "properties": {
        "columns": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "array"}},
        "row_count": {"type": "integer"},
        "truncated": {"type": "boolean"},
        "sources": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["columns", "rows", "row_count", "truncated", "sources"],
}

_TOOL_RESULT = {
    "type": "object",
    "properties": {
        "data": {},
        "text": {"type": "string"},
    },
}

TOOL_READ = "tool.read"
TOOL_WRITE = "tool.write"
GENERIC_TOOLS = frozenset({TOOL_READ, TOOL_WRITE})


_RECIPIENTS_RESULT = {
    "type": "object",
    "properties": {
        "recipients": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "email": {"type": ["string", "null"]},
                    "phone": {"type": ["string", "null"]},
                    "name": {"type": ["string", "null"]},
                },
                "required": ["key"],
            },
        },
        "count": {"type": "integer"},
        "skipped": {"type": "array", "items": {"type": "object"}},
        "sources": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["recipients", "count", "skipped", "sources"],
}

_SEARCH_RESULT = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "filename": {"type": ["string", "null"]},
                    "score": {"type": "number"},
                },
                "required": ["text"],
            },
        },
        "sources": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["results", "sources"],
}

_WEB_PAGES = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "final_url": {"type": "string"},
                    "status": {"enum": ["ok", "error"]},
                    "error_code": {"type": "string"},
                    "title": {"type": "string"},
                    "text": {"type": "string"},
                    "links": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"text": {"type": "string"}, "url": {"type": "string"}},
                            "required": ["text", "url"],
                        },
                    },
                    "truncated": {"type": "boolean"},
                    "fetched_at": {"type": "string"},
                    "content_digest": {"type": "string"},
                },
                "required": ["url", "final_url", "status", "title", "text", "links", "truncated", "fetched_at"],
            },
        },
        "sources": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["results", "sources"],
}

_ACK = {
    "type": "object",
    "properties": {"ref": {"type": "string"}},
    "required": ["ref"],
}

_CONTRACTS: tuple[ActionContract, ...] = (
    ActionContract(
        name="linear.read_issues",
        title="Linear: read issues",
        provider="linear",
        effect="read",
        credential_source="owner_connection",
        retry="safe",
        destinations=(DestinationField("project", ("linear_project",)),),
        inputs=(InputField("project", destination=True), InputField("since", required=False)),
        output_schema=_LINEAR_ISSUES,
        source_label="linear_project",
        mcp_tool="list_issues",
        mcp_destination_args=(("project", "project"),),
    ),
    ActionContract(
        name="linear.read_comments",
        title="Linear: read comments",
        provider="linear",
        effect="read",
        credential_source="owner_connection",
        retry="safe",
        destinations=(DestinationField("project", ("linear_project",)),),
        inputs=(InputField("project", destination=True), InputField("since", required=False)),
        output_schema=_LINEAR_COMMENTS,
        source_label="linear_project",
        mcp_tool="list_comments",
        mcp_destination_args=(("project", "projectId"),),
        mcp_forbidden_args=(
            "issueId",
            "documentId",
            "milestoneId",
            "initiativeId",
            "statusUpdateId",
            "statusUpdateType",
        ),
    ),
    ActionContract(
        name="linear.create_comment",
        title="Linear: comment on an issue",
        provider="linear",
        effect="write",
        credential_source="owner_connection",
        retry="once",
        destinations=(DestinationField("issue", ("linear_issue",)),),
        inputs=(InputField("issue", destination=True), InputField("body")),
        output_schema=_ACK,
        audience_kind="linear_issue",
        mcp_tool="save_comment",
    ),
    ActionContract(
        name="slack.post_message",
        title="Slack: post a message",
        provider="slack",
        effect="write",
        credential_source="owner_connection",
        retry="once",
        destinations=(DestinationField("channel", ("slack_channel",)),),
        inputs=(InputField("channel", destination=True), InputField("text")),
        output_schema=_ACK,
        audience_kind="slack_channel",
        mcp_tool="slack_send_message",
    ),
    ActionContract(
        name="jira.create_issue",
        title="Jira: create an issue",
        provider="jira",
        effect="write",
        credential_source="owner_connection",
        retry="once",
        destinations=(DestinationField("project", ("jira_project",), allow_literal=False),),
        inputs=(
            InputField("project", destination=True),
            InputField("summary"),
            InputField("description", required=False),
        ),
        output_schema={
            "type": "object",
            "properties": {"ref": {"type": "string"}, "key": {"type": "string"}},
            "required": ["ref", "key"],
        },
        audience_kind="jira_project",
        mcp_tool="createJiraIssue",
    ),
    ActionContract(
        name="artifact.update",
        title="Artifact: publish a new version",
        provider="agnes",
        effect="write",
        credential_source="owner_service",
        retry="keyed",
        destinations=(DestinationField("artifact", ("artifact",)),),
        inputs=(
            InputField("artifact", destination=True),
            InputField("markdown"),
            InputField("note", required=False),
        ),
        output_schema={
            "type": "object",
            "properties": {"version": {"type": "integer"}},
            "required": ["version"],
        },
        audience_kind="artifact",
    ),
    ActionContract(
        name="agnes.query",
        title="Agnes data: run a fixed query",
        provider="agnes",
        effect="read",
        credential_source="owner_service",
        retry="safe",
        destinations=(),
        inputs=(InputField("sql"),),
        output_schema=_QUERY_RESULT,
        source_label="agnes_table",
        switch="workflow_data_reads",
    ),
    ActionContract(
        name=TOOL_READ,
        title="Connected tool: read with a tool the author picks",
        provider="connection",
        effect="read",
        credential_source="owner_connection",
        retry="safe",
        destinations=(DestinationField("connection", ("connection",), allow_literal=False),),
        inputs=(
            InputField("connection", destination=True),
            InputField("tool"),
            InputField("arguments", required=False, schema="object"),
        ),
        output_schema=_TOOL_RESULT,
        source_label="connection",
    ),
    ActionContract(
        name=TOOL_WRITE,
        title="Connected tool: change something with a tool the author picks",
        provider="connection",
        effect="write",
        credential_source="owner_connection",
        retry="once",
        destinations=(DestinationField("connection", ("connection",), allow_literal=False),),
        inputs=(
            InputField("connection", destination=True),
            InputField("tool"),
            InputField("arguments", required=False, schema="object"),
        ),
        output_schema=_TOOL_RESULT,
        audience_kind="connection",
    ),
    ActionContract(
        name="agnes.recipients",
        title="Agnes data: a list of people to contact",
        provider="agnes",
        effect="read",
        credential_source="owner_service",
        retry="safe",
        destinations=(),
        inputs=(
            InputField("sql"),
            InputField("key"),
            InputField("email", required=False),
            InputField("phone", required=False),
            InputField("name", required=False),
            InputField("max", schema="integer"),
        ),
        output_schema=_RECIPIENTS_RESULT,
        source_label="agnes_table",
        requires_person_approval=True,
        switch="workflow_data_reads",
    ),
    ActionContract(
        name="agnes.search_collection",
        title="Agnes data: search a collection",
        provider="agnes",
        effect="read",
        credential_source="owner_service",
        retry="safe",
        destinations=(DestinationField("collection", ("collection",), allow_literal=False),),
        inputs=(
            InputField("collection", destination=True),
            InputField("query"),
            InputField("top_k", required=False, schema="integer"),
        ),
        output_schema=_SEARCH_RESULT,
        source_label="collection",
        switch="workflow_data_reads",
    ),
    ActionContract(
        name="web.fetch",
        title="Web: read public pages",
        provider="agnes",
        effect="read",
        credential_source="owner_service",
        retry="safe",
        destinations=(DestinationField("domains[]", ("web_domain",), allow_literal=False),),
        inputs=(
            InputField("domains", destination=True, schema="string_list"),
            InputField("urls", schema="string_list"),
        ),
        output_schema=_WEB_PAGES,
        source_label="web",
        switch="workflow_web_reads",
        policy_revision=web_sources.POLICY_REVISION,
    ),
    ActionContract(
        name="agent.start",
        title="Agent: start a run",
        provider="agnes",
        effect="write",
        credential_source="owner_service",
        retry="once",
        destinations=(DestinationField("agent", ("agent",)),),
        inputs=(InputField("agent", destination=True), InputField("task")),
        output_schema={"type": "object"},
        via="agent_step",
    ),
)

_EMAIL_REPLIES = {
    "type": "object",
    "properties": {
        "replies": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "from": {"type": "string"},
                    "received_at": {"type": "string"},
                    "subject": {"type": "string"},
                    "text": {"type": "string"},
                    "truncated": {"type": "boolean"},
                    "html_only": {"type": "boolean"},
                    "uid": {"type": "integer"},
                },
                "required": ["from", "text"],
            },
        },
        "excluded": {"type": "object"},
        "complete": {"type": "boolean"},
        "has_more": {"type": "boolean"},
    },
    "required": ["replies", "complete", "has_more"],
}

_PHONE_QUOTE = {
    "type": "object",
    "properties": {
        "speaker": {"type": "string"},
        "text": {"type": "string"},
        "chunk_id": {"type": "integer"},
        "start": {"type": "integer"},
        "end": {"type": "integer"},
        "label": {"type": "string"},
    },
    "required": ["speaker", "text", "chunk_id", "label"],
}

PHONE_SWITCH = "workflow_phone_calls"
PHONE_OUTCOMES = ("answered", "no_answer", "busy", "voicemail", "wrong_person", "declined", "failed", "unknown")

_PHONE_RESULT = {
    "type": "object",
    "properties": {
        "call_id": {"type": "string"},
        "outcome": {"type": "string", "enum": list(PHONE_OUTCOMES)},
        "reason": {"type": ["string", "null"]},
        "provider_status": {"type": ["string", "null"]},
        "summary": {"type": ["string", "null"]},
        "quotes": {"type": "array", "items": _PHONE_QUOTE},
        "transcript_url": {"type": ["string", "null"]},
        "duration_s": {"type": ["integer", "null"]},
        "processing_failed": {"type": "boolean"},
        "placement_uncertain": {"type": "boolean"},
    },
    "required": ["call_id", "outcome", "quotes", "processing_failed", "placement_uncertain"],
}

APP_JOB_CONTRACT = "app.run_job"
APP_JOB_SWITCH = "data_app_jobs"
APP_JOB_STATUSES = ("succeeded", "failed", "timed_out", "lost")
_APP_JOB_RESULT = {
    "type": "object",
    "properties": {
        "job_run_id": {"type": "string"},
        "status": {"type": "string", "enum": list(APP_JOB_STATUSES)},
        "exit_code": {"type": ["integer", "null"]},
        "summary": {"type": "string"},
        "started_at": {"type": ["string", "null"]},
        "finished_at": {"type": ["string", "null"]},
    },
    "required": ["job_run_id", "status"],
}

EMAIL_SWITCH = "workflow_email_send"
EMAIL_SENDER_BINDING = "sender_person"

_SWITCHED_CONTRACTS: tuple[ActionContract, ...] = (
    ActionContract(
        name="email.send",
        title="Email: send in a person's name",
        provider="agnes",
        effect="write",
        credential_source="owner_service",
        retry="once",
        destinations=(
            DestinationField("to[]", ("email",)),
            DestinationField("cc[]", ("email",), required=False),
        ),
        inputs=(
            InputField("to", destination=True, schema="string_list"),
            InputField("cc", required=False, destination=True, schema="string_list"),
            InputField("subject"),
            InputField("body"),
        ),
        output_schema={
            "type": "object",
            "properties": {"ref": {"type": "string"}, "message_id": {"type": "string"}},
            "required": ["ref", "message_id"],
        },
        audience_kind="email",
        sender_binding=EMAIL_SENDER_BINDING,
        requires_person_approval=True,
        switch=EMAIL_SWITCH,
    ),
    ActionContract(
        name="phone.call",
        title="Phone: an agent calls a person and asks questions",
        provider="agnes",
        effect="write",
        credential_source="owner_service",
        retry="once",
        destinations=(DestinationField("to", ("phone",), allow_literal=False),),
        inputs=(
            InputField("to", destination=True),
            InputField("agent"),
            InputField("questions", schema="string_list"),
            InputField("brief"),
            InputField("language"),
        ),
        output_schema=_PHONE_RESULT,
        audience_kind="phone",
        requires_person_approval=True,
        switch=PHONE_SWITCH,
        asynchronous=True,
    ),
    ActionContract(
        name="email.find_replies",
        title="Email: read the direct replies to a sent message",
        provider="agnes",
        effect="read",
        credential_source="owner_service",
        retry="safe",
        destinations=(DestinationField("from[]", ("email",)),),
        inputs=(InputField("send", schema="object"),),
        output_schema=_EMAIL_REPLIES,
        source_label="email_reply",
        switch=EMAIL_SWITCH,
        derived_sources=True,
    ),
    ActionContract(
        name=APP_JOB_CONTRACT,
        title="Service app: run its job and wait for the result",
        provider="agnes",
        effect="write",
        credential_source="owner_service",
        retry="once",
        destinations=(),
        inputs=(InputField("app"), InputField("job")),
        output_schema=_APP_JOB_RESULT,
        switch=APP_JOB_SWITCH,
        asynchronous=True,
    ),
)

REGISTRY: dict[str, ActionContract] = {c.name: c for c in (*_CONTRACTS, *_SWITCHED_CONTRACTS)}


def switch_on(contract: ActionContract) -> bool:
    return _available(contract.name)


_GATED_BY_JIRA = frozenset({"jira.create_issue"})


def _available(name: str) -> bool:
    if name in _GATED_BY_JIRA:
        from app.instance_config import get_workflow_jira_actions_enabled

        return get_workflow_jira_actions_enabled()
    contract = REGISTRY.get(name)
    if contract is not None and contract.switch is not None:
        from app.switches import switch_value

        if contract.switch == PHONE_SWITCH and not switch_value("voice_calls"):
            return False
        return bool(switch_value(contract.switch))
    return True


def get_contract(name: str) -> ActionContract | None:
    return REGISTRY.get(name) if _available(name) else None


def in_flight_contract(name: str) -> ActionContract | None:
    contract = REGISTRY.get(name)
    return contract if contract is not None and contract.asynchronous else None


def available_contract(name: str) -> ActionContract | None:
    return get_contract(name)


def list_contracts() -> list[ActionContract]:
    return [c for c in (*_CONTRACTS, *_SWITCHED_CONTRACTS) if _available(c.name)]


def fingerprints_for(names: set[str] | list[str]) -> dict[str, str]:
    return {name: REGISTRY[name].fingerprint() for name in sorted(set(names)) if name in REGISTRY and _available(name)}


@dataclass(frozen=True)
class Drift:
    name: str
    code: Literal["removed", "changed"]
    pinned: str
    current: str | None

    def public(self) -> dict[str, Any]:
        return {"name": self.name, "code": self.code, "pinned": self.pinned, "current": self.current}


def detect_drift(pinned: dict[str, str]) -> list[Drift]:
    out: list[Drift] = []
    for name in sorted(pinned):
        contract = get_contract(name)
        if contract is None:
            out.append(Drift(name, "removed", pinned[name], None))
            continue
        current = contract.fingerprint()
        if current != pinned[name]:
            out.append(Drift(name, "changed", pinned[name], current))
    return out
