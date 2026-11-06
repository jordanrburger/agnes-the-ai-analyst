from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

SWITCH = "plain_approval_cards"

VALUE_MAX_CHARS = 120
MAX_MAIN_ARGUMENTS = 3

_SECRET_NAME = re.compile(
    r"(password|passwd|secret|token|api[-_]?key|authorization|cookie|credential|signature|header)", re.IGNORECASE
)
_MAIN_ARGUMENT_ORDER = (
    "name",
    "title",
    "channel",
    "channel_id",
    "to",
    "recipient",
    "recipients",
    "email",
    "agent",
    "agent_id",
    "slug",
    "path",
    "file_path",
    "url",
    "query",
    "subject",
    "text",
    "message",
    "body",
    "content",
    "prompt",
)
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
FIRST_PARTY_SERVERS = frozenset({"agnes", "agnes-foundation", "host"})
_MESSAGE_TOOLS = frozenset({"send_message", "post_message", "chat_post_message"})


def _one_line(value: str) -> str:
    from src.secret_masking import mask_secret_headers

    masked = mask_secret_headers(value)
    text = masked if isinstance(masked, str) else value
    return " ".join(_LINE_BREAK.sub(" ↵ ", text).split())


def _bounded(value: str, limit: int = VALUE_MAX_CHARS) -> str:
    flat = _one_line(value)
    return flat if len(flat) <= limit else f"{flat[: limit - 1].rstrip()}…"


def _humanize(name: str) -> str:
    words = re.sub(r"[_\-.]+", " ", name).strip()
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", words).lower()
    return words


def _sentence_case(text: str) -> str:
    return f"{text[:1].upper()}{text[1:]}" if text else text


def _scalar(value: Any) -> str | None:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str) and value.strip():
        return value
    if isinstance(value, list):
        items = [s for s in (_scalar(v) for v in value) if s]
        return ", ".join(items) if items else None
    return None


def split_tool(tool: str | None) -> tuple[str, str | None, str]:
    if not isinstance(tool, str) or not tool:
        return "builtin", None, ""
    if not tool.startswith("mcp__"):
        return "builtin", None, tool
    parts = tool.split("__", 2)
    if len(parts) != 3 or not parts[2]:
        return "connected", None, tool
    server, name = parts[1], parts[2]
    if server not in FIRST_PARTY_SERVERS:
        return "connected", server, name
    if "." in name:
        source, _, bare = name.partition(".")
        return "connected", source, bare
    return _resolve_flat_name(name)


def _resolve_flat_name(name: str) -> tuple[str, str | None, str]:
    try:
        from app.api.mcp.foundation_tools import is_reserved_tool_name
        from app.api.mcp.tools_generator import passthrough_catalog

        if is_reserved_tool_name(name):
            return "agnes", None, name
        catalog = passthrough_catalog()
        row = catalog.serveable.get(name)
        source = catalog.sources.get(row["source_id"]) if row else None
    except Exception:
        logger.debug("plain approval sentence: passthrough lookup failed for %s", name, exc_info=True)
        return "connected", None, name
    if row is None:
        return "agnes", None, name
    return "connected", (source or {}).get("name") or None, name


def _source_label(source: str | None) -> str | None:
    if not source:
        return None
    return " ".join(w.capitalize() for w in _humanize(source).split())


def _strip_source(name: str, source: str | None) -> str:
    if source:
        prefix = re.sub(r"[^a-z0-9]+", "_", source.lower()).strip("_") + "_"
        if name.lower().startswith(prefix):
            return name[len(prefix) :]
    return name


class _Sentence:
    def __init__(self) -> None:
        self.parts: list[dict] = []
        self.notes: list[str] = []

    def note(self, text: str) -> _Sentence:
        self.notes.append(text)
        return self

    def text(self, text: str) -> _Sentence:
        self.parts.append({"text": text})
        return self

    def strong(self, text: str) -> _Sentence:
        self.parts.append({"text": text, "strong": True})
        return self

    def quoted(self, text: str) -> _Sentence:
        self.parts.append({"text": "“"})
        self.parts.append({"text": _bounded(text), "quote": True})
        self.parts.append({"text": "”"})
        return self


def _arg(args: dict, *names: str) -> str | None:
    for name in names:
        value = _scalar(args.get(name))
        if value and not _SECRET_NAME.search(name):
            return value
    return None


Described = tuple[str, _Sentence]
Describer = Callable[[dict, str | None], Described]


def _bash(args: dict, _source: str | None) -> Described:
    command = _arg(args, "command")
    described = _arg(args, "description")
    s = _Sentence().strong("Run a command").text(" in your workspace")
    if command:
        s.text(": ").quoted(command)
    if described:
        s.note(f"The agent describes it as: “{_bounded(described)}”")
    return "Run a command", s


def _send_message(args: dict, source: str | None) -> Described:
    service = _source_label(source)
    target = _arg(args, "channel", "channel_id", "channel_name", "chat_id", "to", "recipient", "user", "user_id")
    text = _arg(args, "text", "message", "body", "content", "markdown_text")
    headline = f"Send a {service} message" if service else "Send a message"
    s = _Sentence().strong(headline)
    if target:
        s.text(" to ").text(_bounded(target, 60))
    if text:
        s.text(": ").quoted(text)
    return headline, s


def _create_agent(args: dict, _source: str | None) -> Described:
    name = _arg(args, "name")
    s = _Sentence().strong("Create an agent")
    if name:
        s.text(" named ").quoted(name)
    purpose = _arg(args, "description", "role", "instructions")
    if purpose:
        s.text(" to ").quoted(purpose)
    return "Create an agent", s


def _agent_change(args: dict, _source: str | None) -> Described:
    agent = _arg(args, "agent_id", "agent", "slug")
    patch = args.get("patch")
    fields = sorted(k for k in patch if isinstance(k, str)) if isinstance(patch, dict) else []
    s = _Sentence().strong("Propose a change")
    if fields:
        s.text(" to ").text(_bounded(", ".join(_humanize(f) for f in fields), 80))
    s.text(" of the agent")
    if agent:
        s.text(" ").quoted(agent)
    return "Change an agent", s


def _schedule(args: dict, _source: str | None) -> Described:
    when = _arg(args, "cron", "schedule", "every", "when")
    task = _arg(args, "prompt", "task", "name", "title")
    s = _Sentence().strong("Propose a schedule")
    if task:
        s.text(" for ").quoted(task)
    if when:
        s.text(", running ").text(_bounded(when, 60))
    return "Propose a schedule", s


def _ask_agent(args: dict, _source: str | None) -> Described:
    agent = _arg(args, "slug", "agent")
    prompt = _arg(args, "prompt", "text")
    s = _Sentence().strong("Ask another agent")
    if agent:
        s.text(" ").quoted(agent)
    if prompt:
        s.text(": ").quoted(prompt)
    return "Ask another agent", s


def _delete(noun: str) -> Describer:
    def describe(args: dict, _source: str | None) -> Described:
        target = _arg(args, "name", "title", f"{noun.replace(' ', '_')}_id", "id", "slug")
        s = _Sentence().strong(f"Delete the {noun}")
        if target:
            s.text(" ").quoted(target)
        return f"Delete the {noun}", s

    return describe


def _file(verb: str) -> Describer:
    def describe(args: dict, _source: str | None) -> Described:
        path = _arg(args, "file_path", "path", "notebook_path")
        s = _Sentence().strong(f"{verb} a file")
        if path:
            s.text(" ").quoted(path)
        return f"{verb} a file", s

    return describe


def _web(args: dict, _source: str | None) -> Described:
    url = _arg(args, "url")
    s = _Sentence().strong("Open a web page")
    if url:
        s.text(" ").quoted(url)
    return "Open a web page", s


BUILTIN_WORDINGS: dict[str, Describer] = {
    "Bash": _bash,
    "Write": _file("Write"),
    "Edit": _file("Edit"),
    "MultiEdit": _file("Edit"),
    "NotebookEdit": _file("Edit"),
    "WebFetch": _web,
}

AGNES_WORDINGS: dict[str, Describer] = {
    "create_agent_from_conversation": _create_agent,
    "agent_create": _create_agent,
    "agent_builder_propose": _agent_change,
    "agent_settings_update": _agent_change,
    "agent_schedule_propose": _schedule,
    "agent_ask": _ask_agent,
    "agent_delete": _delete("agent"),
    "agent_template_delete": _delete("template"),
    "data_app_delete": _delete("data app"),
}


def _main_arguments(args: dict) -> tuple[list[tuple[str, str]], int]:
    usable = {
        k: v for k, v in args.items() if isinstance(k, str) and not _SECRET_NAME.search(k) and _scalar(v) is not None
    }
    ranked = [k for k in _MAIN_ARGUMENT_ORDER if k in usable]
    rest = [k for k in usable if k not in ranked and not isinstance(usable[k], bool)]
    ordered = ranked + rest
    chosen = ordered[:MAX_MAIN_ARGUMENTS]
    omitted = sum(1 for k, v in args.items() if v is not None and k not in chosen)
    return [(_humanize(k), _scalar(usable[k]) or "") for k in chosen], omitted


def _generic(name: str, source: str | None, args: dict) -> Described:
    label = _sentence_case(_humanize(name) or "use a tool")
    s = _Sentence().strong(label)
    service = _source_label(source)
    if service:
        s.text(f" in {service}")
    main, omitted = _main_arguments(args)
    for index, (key, value) in enumerate(main):
        s.text(": " if index == 0 else ", ").text(f"{key} ").quoted(value)
    if omitted:
        s.text(f", and {omitted} more {'detail' if omitted == 1 else 'details'}")
    return label, s


def _describer(origin: str, source: str | None, name: str) -> Describer | None:
    if origin == "builtin":
        return BUILTIN_WORDINGS.get(name)
    bare = _strip_source(name, source)
    if bare in _MESSAGE_TOOLS or (origin == "agnes" and name in {f"slack_{t}" for t in _MESSAGE_TOOLS}):
        return _send_message
    return AGNES_WORDINGS.get(name) if origin == "agnes" else None


def build_plain_preview(tool: str | None, arguments: dict | None) -> dict:
    origin, source, name = split_tool(tool)
    args = arguments if isinstance(arguments, dict) else {}
    describe = _describer(origin, source, name)
    headline, sentence = describe(args, source) if describe else _generic(_strip_source(name, source), source, args)
    sentence.text(".")
    return {
        "kind": "action",
        "tool": name or "tool",
        "headline": headline,
        "readable": False,
        "artifact_title": None,
        "artifact_url": None,
        "sentence": sentence.parts,
        "facts": [],
        "warnings": [],
        "refusals": [],
        "notes": sentence.notes,
        "body": None,
        "body_format": None,
        "body_truncated": False,
        "body_total_chars": None,
        "body_label": None,
        "markdown_source": None,
        "markdown_source_truncated": False,
        "markdown_source_total_chars": None,
        "queries": [],
        "queries_omitted": 0,
    }


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def arguments_for_sentence(frame: dict) -> dict | None:
    from app.chat.approval_preview import arguments_of

    arguments = arguments_of(frame)
    if arguments is not None:
        return arguments
    command = frame.get("command")
    if frame.get("tool") == "Bash" and isinstance(command, str):
        return {"command": command}
    return None


def attach_plain_preview(frame: dict, arguments: dict | None) -> None:
    if frame.get("plan") or isinstance(frame.get("preview"), dict):
        return
    frame["preview"] = build_plain_preview(frame.get("tool"), arguments)


__all__ = [
    "AGNES_WORDINGS",
    "BUILTIN_WORDINGS",
    "FIRST_PARTY_SERVERS",
    "MAX_MAIN_ARGUMENTS",
    "SWITCH",
    "VALUE_MAX_CHARS",
    "arguments_for_sentence",
    "attach_plain_preview",
    "build_plain_preview",
    "enabled",
    "split_tool",
]
