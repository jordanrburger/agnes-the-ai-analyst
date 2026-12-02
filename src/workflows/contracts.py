from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal

from src.workflows import presets as preset_files
from src.workflows import web_sources
from src.workflows.dsl import EditorIcon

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
    markdown: bool = False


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
    earlier_fingerprints: tuple[str, ...] = ()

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

    def pin_matches(self, pinned: str | None) -> bool:
        return pinned is not None and (pinned == self.fingerprint() or pinned in self.earlier_fingerprints)

    def public(self) -> dict[str, Any]:
        body = self.definition()
        body["inputs"] = [
            {**shown, **_input_view(self, field)} for shown, field in zip(body["inputs"], self.inputs, strict=True)
        ]
        body["destinations"] = [
            {**shown, **_input_text(self.name, field.path.removesuffix("[]"))}
            for shown, field in zip(body["destinations"], self.destinations, strict=True)
        ]
        service, about = _ABOUT[self.name]
        name, icon, _summary = _SERVICES[service]
        return {
            **body,
            "title": self.title,
            "service": name,
            "service_icon": icon,
            "description": about,
            "fingerprint": self.fingerprint(),
        }


_SERVICES: dict[str, tuple[str, EditorIcon, str]] = {
    "data": ("Agnes data", "data", "Query tables, find who to contact, search collections"),
    "connections": ("Connections", "connection", "Call a tool of a connected system"),
    "email": ("Email", "email", "Send an email, read the replies"),
    "slack": ("Slack", "slack", "Read and post messages"),
    "jira": ("Jira", "jira", "Create an issue"),
    "linear": ("Linear", "linear", "Read issues and comments, comment"),
    "artifacts": ("Artifacts", "artifact", "Publish a new version"),
    "web": ("Web pages", "web", "Read public pages"),
    "phone": ("Phone", "phone", "Call someone and ask questions"),
    "agents": ("Agents", "agent", "Hand a task to an agent"),
    "apps": ("Apps", "app", "Run a job of an app"),
}


def group_label(name: str) -> str:
    return _SERVICES[_ABOUT[name][0]][0]


def action_groups(names: list[str]) -> list[dict[str, Any]]:
    members: dict[str, list[str]] = {}
    for name in dict.fromkeys(names):
        members.setdefault(_ABOUT[name][0], []).append(name)
    return [
        {"label": label, "icon": icon, "description": summary, "actions": members[key]}
        for key, (label, icon, summary) in _SERVICES.items()
        if key in members
    ]


_ABOUT: dict[str, tuple[str, str]] = {
    "linear.read_comments": ("linear", "Lists the comments in a Linear project, or only those added since a time."),
    "linear.create_comment": ("linear", "Adds a comment to one Linear issue."),
    "slack.post_message": ("slack", "Posts a message in a Slack channel."),
    "jira.create_issue": ("jira", "Creates an issue in a Jira project."),
    "artifact.update": ("artifacts", "Replaces an artifact's content with a new version written in Markdown."),
    "agnes.query": ("data", "Runs one SQL query over Agnes tables with the owner's access and returns the rows."),
    "tool.read": ("connections", "Calls one tool you pick from a connection; the tool only reads."),
    "tool.write": ("connections", "Calls one tool you pick from a connection; the tool changes something."),
    "agnes.recipients": ("data", "Runs one SQL query that returns the people this run may contact."),
    "agnes.search_collection": ("data", "Finds the passages in a collection's documents that best match a question."),
    "web.fetch": ("web", "Reads up to five public pages from the workflow's web domains, without signing in."),
    "agent.start": ("agents", "Hands a task to an agent, which works on it on its own."),
    "email.send": ("email", "Sends an email in the name of a person who agreed to it."),
    "phone.call": ("phone", "An agent rings a phone number, asks up to five questions and returns the answers."),
    "email.find_replies": ("email", "Reads the direct replies to an email an earlier step sent."),
    "app.run_job": ("apps", "Starts one job of an app that runs as a service account and waits for it to finish."),
}


_INPUT_TEXT: dict[str, tuple[str, str]] = {
    "since": ("Since", "Only what changed after this time, usually the previous successful run."),
    "issue": ("Issue", "The Linear issue to comment on."),
    "channel": ("Channel", "The Slack channel to post in."),
    "text": ("Message", "What is posted; it may use values from earlier steps."),
    "summary": ("Summary", "The new issue's title."),
    "description": ("Description", "The new issue's longer text."),
    "artifact": ("Artifact", "The Artifact that gets a new version."),
    "markdown": ("Content", "The new version's content, in Markdown."),
    "note": ("Version note", "A short note saved with the new version."),
    "sql": ("Query", "The SQL query that reads Agnes data; it is fixed in the definition."),
    "connection": ("Connection", "The connection whose tool is called."),
    "tool": ("Tool", "The name of the connection's tool to call."),
    "arguments": ("Arguments", "What the tool is called with."),
    "key": ("Key column", "The column that names each person once."),
    "email": ("Email column", "The column with each person's email address."),
    "phone": ("Phone column", "The column with each person's phone number."),
    "name": ("Name column", "The column with each person's name."),
    "max": ("Most people", "The most people one run may contact, 1 to 500."),
    "collection": ("Collection", "The collection to search."),
    "query": ("Search for", "What to search for, in plain words; it may use values from earlier steps."),
    "top_k": ("Results", "How many of the best matches to return, 1 to 20."),
    "domains": ("Web domains", "The domains the step may read pages from."),
    "urls": ("Pages", "The addresses of the pages to read, one per line."),
    "agent": ("Agent", "The agent that does the work."),
    "task": ("Task", "What the agent is asked to do."),
    "to": ("To", "Who gets the email."),
    "cc": ("Copy to", "Who gets a copy of the email."),
    "subject": ("Subject", "The email's subject line."),
    "questions": ("Questions", "What the agent asks, one question per line, at most 5."),
    "brief": ("Brief", "What the agent knows before the call: who it calls and why."),
    "language": ("Language", "The language of the call: cs or en."),
    "send": ("Sent email", "The email step whose replies are read, such as $send.output."),
    "app": ("App", "The service app whose job runs."),
    "job": ("Job", "The name of the app's job to run."),
    "params": (
        "Params",
        "Values for the params the job declares in its jobs.json; they may use values from earlier steps.",
    ),
    "from": ("Replies from", "Who the replies come from: the people the email was sent to."),
}

_CONTRACT_INPUT_TEXT: dict[tuple[str, str], tuple[str, str]] = {
    ("linear.read_comments", "project"): ("Linear project", "The Linear project whose comments are read."),
    ("jira.create_issue", "project"): ("Jira project", "The Jira project the issue is created in."),
    ("linear.create_comment", "body"): ("Comment", "The comment's text; it may use values from earlier steps."),
    ("email.send", "body"): ("Body", "The email's text; it may use values from earlier steps."),
    ("agnes.recipients", "sql"): ("Query", "The SQL query that returns one row per person to contact."),
    ("phone.call", "to"): ("Phone number", "The person to call."),
    ("phone.call", "agent"): ("Calling agent", "The agent that makes the call and asks the questions."),
}

_INPUT_BINDINGS: dict[tuple[str, str], tuple[str, ...]] = {("phone.call", "agent"): ("agent",)}

_SCHEMA_CONTROLS = {"string": "text_with_refs", "integer": "number", "string_list": "multiline"}
_PICKED_CONTROLS = {
    ("app.run_job", "app"): "service_app",
    ("app.run_job", "job"): "service_job",
    ("app.run_job", "params"): "job_params",
}


def _input_text(contract_name: str, name: str) -> dict[str, str]:
    label, help_text = _CONTRACT_INPUT_TEXT.get((contract_name, name)) or _INPUT_TEXT.get(
        name, (name.replace("_", " ").capitalize(), "")
    )
    return {"label": label, "help": help_text}


def _input_view(contract: ActionContract, field: InputField) -> dict[str, Any]:
    view: dict[str, Any] = _input_text(contract.name, field.name)
    kinds = _INPUT_BINDINGS.get((contract.name, field.name), ())
    if field.destination:
        kinds = next((d.binding_kinds for d in contract.destinations if d.path.removesuffix("[]") == field.name), ())
    if field.destination or kinds:
        view["control"] = "binding"
        view["binding_kinds"] = list(kinds)
    elif field.name == "sql":
        view["control"] = "code"
    elif (contract.name, field.name) in _PICKED_CONTROLS:
        view["control"] = _PICKED_CONTROLS[(contract.name, field.name)]
    else:
        view["control"] = _SCHEMA_CONTROLS.get(field.schema)
    return view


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
        name="linear.read_comments",
        title="Read Linear comments",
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
        title="Comment on a Linear issue",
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
        title="Post a Slack message",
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
        title="Create a Jira issue",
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
        title="Publish a new version of an artifact",
        provider="agnes",
        effect="write",
        credential_source="owner_service",
        retry="keyed",
        destinations=(DestinationField("artifact", ("artifact",)),),
        inputs=(
            InputField("artifact", destination=True),
            InputField("markdown", markdown=True),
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
        title="Run a fixed query",
        provider="agnes",
        effect="read",
        credential_source="owner_service",
        retry="safe",
        destinations=(),
        inputs=(InputField("sql"),),
        output_schema=_QUERY_RESULT,
        source_label="agnes_table",
    ),
    ActionContract(
        name=TOOL_READ,
        title="Read with a tool of a connection",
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
        title="Change something with a tool of a connection",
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
        title="List the people to contact",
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
    ),
    ActionContract(
        name="agnes.search_collection",
        title="Search a collection",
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
    ),
    ActionContract(
        name="web.fetch",
        title="Read public web pages",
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
        policy_revision=web_sources.POLICY_REVISION,
    ),
    ActionContract(
        name="agent.start",
        title="Start an agent run",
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

PHONE_SWITCH = "voice_calls"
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
APP_JOB_FINGERPRINT_BEFORE_PARAMS = "sha256:ac6765c77ce234a0604a688522f42562f3ff52941c4c902977c04b65dfb9f26c"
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

EMAIL_SENDER_BINDING = "sender_person"

_SWITCHED_CONTRACTS: tuple[ActionContract, ...] = (
    ActionContract(
        name="email.send",
        title="Send an email in a person's name",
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
    ),
    ActionContract(
        name="phone.call",
        title="Call a person and ask questions",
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
        title="Read the replies to a sent email",
        provider="agnes",
        effect="read",
        credential_source="owner_service",
        retry="safe",
        destinations=(DestinationField("from[]", ("email",)),),
        inputs=(InputField("send", schema="object"),),
        output_schema=_EMAIL_REPLIES,
        source_label="email_reply",
        derived_sources=True,
    ),
    ActionContract(
        name=APP_JOB_CONTRACT,
        title="Run a job of an app",
        provider="agnes",
        effect="write",
        credential_source="owner_service",
        retry="once",
        destinations=(),
        inputs=(InputField("app"), InputField("job"), InputField("params", required=False, schema="object")),
        output_schema=_APP_JOB_RESULT,
        switch=APP_JOB_SWITCH,
        asynchronous=True,
        earlier_fingerprints=(APP_JOB_FINGERPRINT_BEFORE_PARAMS,),
    ),
)


def preset_contract(preset: preset_files.Preset) -> ActionContract:
    destinations = tuple(i for i in preset.inputs if i.destination is not None)
    return ActionContract(
        name=preset.name,
        title=preset.title,
        provider=preset.provider,
        effect="read",
        credential_source="owner_connection",
        retry="safe",
        destinations=tuple(
            DestinationField(i.name, (str(i.destination),), allow_literal=i.allow_literal) for i in destinations
        ),
        inputs=tuple(
            InputField(i.name, required=i.required, destination=i.destination is not None, schema=i.type)
            for i in preset.inputs
        ),
        output_schema=preset_files.output_schema(preset),
        source_label=preset.source,
        mcp_tool=preset.tool,
        mcp_destination_args=tuple((i.name, i.argument) for i in destinations),
        mcp_forbidden_args=preset.forbidden_arguments,
        earlier_fingerprints=preset.earlier_fingerprints,
    )


def _register_presets(presets: tuple[preset_files.Preset, ...]) -> tuple[ActionContract, ...]:
    taken = {c.name for c in (*_CONTRACTS, *_SWITCHED_CONTRACTS)}
    for preset in presets:
        if preset.name in taken:
            raise preset_files.PresetError(f"{preset.name}: an action of that name exists already")
        if preset.service not in _SERVICES:
            raise preset_files.PresetError(f"{preset.name}: {preset.service!r} is not a service")
        taken.add(preset.name)
        _ABOUT[preset.name] = (preset.service, preset.description)
        for field in preset.inputs:
            if field.label is not None and field.help is not None:
                _CONTRACT_INPUT_TEXT[(preset.name, field.name)] = (field.label, field.help)
            elif field.name not in _INPUT_TEXT:
                raise preset_files.PresetError(f"{preset.name}: input {field.name!r} needs a label and help")
    return tuple(preset_contract(p) for p in presets)


PRESETS: dict[str, preset_files.Preset] = {p.name: p for p in preset_files.load()}
_PRESET_CONTRACTS = _register_presets(tuple(PRESETS.values()))

REGISTRY: dict[str, ActionContract] = {c.name: c for c in (*_PRESET_CONTRACTS, *_CONTRACTS, *_SWITCHED_CONTRACTS)}


def switch_on(contract: ActionContract) -> bool:
    return _available(contract.name)


def _available(name: str) -> bool:
    contract = REGISTRY.get(name)
    if contract is not None and contract.switch is not None:
        from app.switches import switch_value

        return bool(switch_value(contract.switch))
    return True


def get_contract(name: str) -> ActionContract | None:
    return REGISTRY.get(name) if _available(name) else None


def in_flight_contract(name: str) -> ActionContract | None:
    contract = REGISTRY.get(name)
    return contract if contract is not None and contract.asynchronous else None


def available_contract(name: str) -> ActionContract | None:
    return get_contract(name)


def markdown_inputs(name: str | None) -> list[str]:
    contract = REGISTRY.get(name or "")
    return [field.name for field in contract.inputs if field.markdown] if contract else []


def list_contracts() -> list[ActionContract]:
    return [c for c in (*_PRESET_CONTRACTS, *_CONTRACTS, *_SWITCHED_CONTRACTS) if _available(c.name)]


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
        if not contract.pin_matches(pinned[name]):
            out.append(Drift(name, "changed", pinned[name], current))
    return out
