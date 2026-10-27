from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal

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
    switch: str | None = None

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "provider": self.provider,
            "effect": self.effect,
            "credential_source": self.credential_source,
            "retry": self.retry,
            "via": self.via,
            "destinations": [
                {"path": d.path, "binding_kinds": list(d.binding_kinds), "allow_literal": d.allow_literal}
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

REGISTRY: dict[str, ActionContract] = {c.name: c for c in _CONTRACTS}


def _switched_on(contract: ActionContract) -> bool:
    if contract.switch is None:
        return True
    from app.switches import switch_value

    return bool(switch_value(contract.switch))


def get_contract(name: str) -> ActionContract | None:
    contract = REGISTRY.get(name)
    if contract is None or not _switched_on(contract):
        return None
    return contract


def list_contracts() -> list[ActionContract]:
    return [c for c in _CONTRACTS if _switched_on(c)]


def fingerprints_for(names: set[str] | list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in sorted(set(names)):
        contract = get_contract(name)
        if contract is not None:
            out[name] = contract.fingerprint()
    return out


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
