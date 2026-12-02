from __future__ import annotations

import logging
import re
import shlex
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

VALUE_MAX_CHARS = 120
MAX_MAIN_ARGUMENTS = 3
DESCRIPTION_MAX_CHARS = 200

_SECRET_NAME = re.compile(
    r"(password|passwd|secret|token|authorization|cookie|credential|signature|header|key)",
    re.IGNORECASE,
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
FIRST_PARTY_SERVERS = frozenset({"agnes", "agnes-foundation"})
ENGINE_FIRST_PARTY_SERVERS = frozenset({"host"})
_MESSAGING_SERVICES = frozenset({"slack", "telegram", "teams", "discord"})
_MESSAGE_TOOLS = frozenset({"send_message", "post_message", "chat_post_message"})


def _one_line(value: str) -> str:
    from src.secret_masking import mask_secret_headers

    masked = mask_secret_headers(value)
    text = masked if isinstance(masked, str) else value
    return " ".join(_LINE_BREAK.sub(" ", text).split())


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


def split_tool(tool: str | None, *, engine: bool = False) -> tuple[str, str | None, str]:
    if not isinstance(tool, str) or not tool:
        return "builtin", None, ""
    if not tool.startswith("mcp__"):
        return "builtin", None, tool
    parts = tool.split("__", 2)
    if len(parts) != 3 or not parts[2]:
        return "connected", None, tool
    server, name = parts[1], parts[2]
    if server not in (ENGINE_FIRST_PARTY_SERVERS if engine else FIRST_PARTY_SERVERS):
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


_OPAQUE_ID = re.compile(
    r"^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{24,})$",
    re.IGNORECASE,
)


def _opaque(value: str) -> bool:
    return bool(_OPAQUE_ID.match(value.strip()))


def _arg(args: dict, *names: str) -> str | None:
    for name in names:
        value = _scalar(args.get(name))
        if value and not _SECRET_NAME.search(name) and not _opaque(value):
            return value
    return None


Described = tuple[str, _Sentence]
Describer = Callable[[dict, str | None], Described]


_FLAGS = re.compile(r"^-{1,2}[A-Za-z][\w-]*$")
_PLAIN_COMMAND = re.compile(r"^[\w ./=:,@+%'\"-]+$")
_SCRIPT_FALLBACK = "Run a shell script in your workspace"
_SIMPLE_READERS = {
    "ls": "List the files in",
    "cat": "Read the file",
    "head": "Read the start of the file",
    "tail": "Read the end of the file",
    "mkdir": "Create the folder",
    "touch": "Create the file",
}


def _plain_command(command: str) -> str:
    if not _PLAIN_COMMAND.fullmatch(command):
        return _SCRIPT_FALLBACK
    try:
        words = shlex.split(command)
    except ValueError:
        return _SCRIPT_FALLBACK
    if not words:
        return _SCRIPT_FALLBACK
    program = words[0]
    flags = [w for w in words[1:] if _FLAGS.match(w)]
    operands = [w for w in words[1:] if not _FLAGS.match(w)]
    if program == "rm" and len(operands) == 1:
        recursive = any(f == "--recursive" or (not f.startswith("--") and re.search(r"[rR]", f)) for f in flags)
        target = _bounded(operands[0], 80)
        return f"Delete the folder {target} and everything in it" if recursive else f"Delete the file {target}"
    if program in _SIMPLE_READERS and len(operands) == 1 and not flags:
        return f"{_SIMPLE_READERS[program]} {_bounded(operands[0], 80)}"
    if program in {"mv", "cp"} and len(operands) == 2 and not flags:
        verb = "Move" if program == "mv" else "Copy"
        return f"{verb} {_bounded(operands[0], 60)} to {_bounded(operands[1], 60)}"
    return _SCRIPT_FALLBACK


def _bash(args: dict, _source: str | None) -> Described:
    command = _arg(args, "command")
    described = _arg(args, "description")
    if described:
        text = _sentence_case(_bounded(described, DESCRIPTION_MAX_CHARS).rstrip(".:"))
        return "Run a command", _Sentence().text(text)
    return "Run a command", _Sentence().text(_plain_command(command) if command else "Run a command in your workspace")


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
    s = _Sentence().strong("Create the agent" if name else "Create an agent")
    if name:
        s.text(" ").quoted(name)
    purpose = _arg(args, "description", "role", "instructions")
    if purpose:
        s.text(", which will ").quoted(purpose)
    return "Create an agent", s


def _agent_change(args: dict, _source: str | None) -> Described:
    agent = _arg(args, "agent_id", "agent", "slug")
    patch = args.get("patch")
    fields = sorted(k for k in patch if isinstance(k, str)) if isinstance(patch, dict) else []
    s = _Sentence().strong("Change the agent")
    if agent:
        s.text(" ").quoted(agent)
    if fields:
        s.text(": update its ").text(_bounded(", ".join(_humanize(f) for f in fields), 80))
    return "Change an agent", s


def _schedule(args: dict, _source: str | None) -> Described:
    action = (_arg(args, "action") or "create").lower()
    when = _arg(args, "cadence", "cron", "schedule", "every", "when")
    new_name = _arg(args, "name", "title")
    task = new_name or _arg(args, "prompt", "task")
    existing = _arg(args, "schedule_id")
    verbs = {
        "create": "Schedule",
        "update": "Change the schedule",
        "pause": "Pause the schedule",
        "resume": "Resume the schedule",
        "delete": "Delete the schedule",
    }
    verb = verbs.get(action, "Change the schedule")
    s = _Sentence().strong(verb)
    if action == "create":
        s.text(" ").quoted(task) if task else s.text(" a recurring task")
    elif existing or task:
        s.text(" ").quoted(existing or task or "")
    if action == "update":
        changes = []
        if new_name and existing:
            changes.append(f"rename it to “{_bounded(new_name, 60)}”")
        if _arg(args, "prompt") and existing:
            changes.append("change what it asks the agent")
        if when:
            changes.append(f"run {_bounded(when, 60)}")
        if changes:
            s.text(": ").text(", ".join(changes))
    elif when and action == "create":
        s.text(" to run ").text(_bounded(when, 60))
    return verb if action != "create" else "Schedule a task", s


def _ask_agent(args: dict, _source: str | None) -> Described:
    agent = _arg(args, "slug", "agent")
    prompt = _arg(args, "prompt", "text")
    s = _Sentence().strong("Ask the agent" if agent else "Ask another agent")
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


def _file(headline: str, verb: str) -> Describer:
    def describe(args: dict, _source: str | None) -> Described:
        path = _arg(args, "file_path", "path", "notebook_path")
        s = _Sentence().strong(verb)
        if path:
            s.text(" ").text(_bounded(path, 100))
        return headline, s

    return describe


def _web(args: dict, _source: str | None) -> Described:
    url = _arg(args, "url")
    s = _Sentence().strong("Read the web page")
    if url:
        s.text(" ").text(_bounded(url, 100))
    return "Read a web page", s


_DESTRUCTIVE_WORDS = frozenset({"delete", "remove", "purge", "drop", "trash", "unset", "revoke"})
_DANGLING = re.compile(r" (?:for|to|from|of|with|in|on|about|as|by)$")
_PLACEHOLDER = re.compile(r"( ?)\{(\w+)(?:\|([^}]*))?\}")


def phrase_describer(template: str) -> Describer:
    def describe(args: dict, _source: str | None) -> Described:
        s = _Sentence()
        headline = []
        at = 0
        for match in _PLACEHOLDER.finditer(template):
            space, key, fallback = match.groups()
            lead = template[at : match.start()]
            value = _arg(args, key)
            if value:
                s.text(f"{lead}{space}").quoted(value)
                headline.append(f"{lead}{space}“{_bounded(value, 60)}”")
            else:
                filler = f"{space}{fallback}" if fallback else ""
                kept = lead if fallback else _DANGLING.sub("", lead)
                s.text(f"{kept}{filler}")
                headline.append(f"{kept}{filler}")
            at = match.end()
        s.text(template[at:])
        headline.append(template[at:])
        s.parts = [part for part in s.parts if part["text"]]
        return "".join(headline), s

    return describe


BUILTIN_WORDINGS: dict[str, Describer] = {
    "Read": phrase_describer("Read the file {file_path|in your workspace}"),
    "Glob": phrase_describer("List the files matching {pattern}"),
    "Grep": phrase_describer("Search the files for {pattern}"),
    "LS": phrase_describer("List the files in {path|your workspace}"),
    "WebSearch": phrase_describer("Search the web for {query}"),
    "Task": phrase_describer("Hand part of this to a helper: {description}"),
    "Agent": phrase_describer("Hand part of this to a helper: {description}"),
    "TodoWrite": phrase_describer("Update the plan of steps"),
    "Skill": phrase_describer("Use the skill {skill}"),
    "EnterPlanMode": phrase_describer("Plan the approach first"),
    "ExitPlanMode": phrase_describer("Show you the plan"),
    "Bash": _bash,
    "Write": _file("Write a file", "Create or overwrite the file"),
    "Edit": _file("Edit a file", "Change the file"),
    "MultiEdit": _file("Edit a file", "Change the file"),
    "NotebookEdit": _file("Edit a file", "Change the notebook"),
    "WebFetch": _web,
}

AGNES_WORDINGS: dict[str, Describer] = {
    "create_agent_from_conversation": _create_agent,
    "agent_create": _create_agent,
    "agent_creation_undo": _delete("agent"),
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
        k: v
        for k, v in args.items()
        if isinstance(k, str)
        and not _SECRET_NAME.search(k)
        and (shown := _scalar(v)) is not None
        and not _opaque(shown)
    }
    ranked = [k for k in _MAIN_ARGUMENT_ORDER if k in usable]
    rest = [k for k in usable if k not in ranked and not isinstance(usable[k], bool)]
    ordered = ranked + rest
    chosen = ordered[:MAX_MAIN_ARGUMENTS]
    omitted = sum(1 for k, v in args.items() if v is not None and k not in chosen)
    return [(_humanize(k), _scalar(usable[k]) or "") for k in chosen], omitted


_VERBS = {
    "get": "Look up",
    "list": "List",
    "read": "Read",
    "search": "Search",
    "find": "Find",
    "fetch": "Fetch",
    "query": "Query",
    "create": "Create",
    "add": "Add",
    "update": "Change",
    "modify": "Change",
    "edit": "Change",
    "set": "Change",
    "delete": "Delete",
    "remove": "Remove",
    "trash": "Delete",
    "send": "Send",
    "post": "Post",
    "run": "Run",
    "call": "Call",
    "execute": "Run",
    "trigger": "Trigger",
    "share": "Share",
    "publish": "Publish",
    "deploy": "Deploy",
    "stop": "Stop",
    "cancel": "Cancel",
    "start": "Start",
    "pause": "Pause",
    "resume": "Resume",
    "duplicate": "Duplicate",
    "download": "Download",
    "approve": "Approve",
}
_TARGET_KEYS = ("name", "title", "subject", "path", "file_path", "url", "slug", "query", "id")


def _generic(name: str, source: str | None, args: dict) -> Described:
    words = (_humanize(name) or "use a tool").split()
    if words[0] not in _VERBS and len(words) > 1 and words[-1] in _VERBS:
        words = [words[-1], *words[:-1]]
    owner_key = next((k for k in _AGENT_REF_KEYS if _arg(args, k)), None) if name.startswith("agent_") else None
    if owner_key and words[0] not in _VERBS:
        words = ["get", *words]
    verb = _VERBS.get(words[0])
    if verb and owner_key and len(words) > 1 and words[1] == "agent":
        words = [words[0], *words[2:]]
    if words[0] == "list" and len(words) > 1 and not words[-1].endswith("s"):
        words = [*words[:-1], f"{words[-1]}s"]
    noun = " ".join(words[1:] if verb else words)
    headline = _sentence_case(f"{verb} {noun}".strip() if verb else " ".join(words))
    s = _Sentence().strong(verb or _sentence_case(words[0]))
    rest = noun if verb else " ".join(words[1:])
    if rest:
        s.text(f" the {rest}" if verb else f" {rest}")
    owner = _arg(args, owner_key) if owner_key else None
    if owner:
        s.text(" of the agent " if rest else " the agent ").quoted(owner)
    target = None if owner else next((v for k in _TARGET_KEYS if (v := _arg(args, k))), None)
    if target:
        s.text(" ").quoted(target)
    service = _source_label(source)
    if service:
        s.text(f" in {service}")
    shown = owner or target
    others = {
        k: v
        for k, v in args.items()
        if (shown is None or _scalar(v) != shown) and not (isinstance(v, str) and _opaque(v))
    }
    main, omitted = _main_arguments(others)
    details = [f"{key} “{_bounded(value, 60)}”" for key, value in main]
    if details:
        s.note(f"Also: {', '.join(details)}")
    if omitted:
        s.note(f"{omitted} more {'detail' if omitted == 1 else 'details'} under Details.")
    return headline, s


def _describer(origin: str, source: str | None, name: str) -> Describer | None:
    if origin == "builtin":
        return BUILTIN_WORDINGS.get(name)
    bare = _strip_source(name, source)
    if bare in _MESSAGE_TOOLS or (origin == "agnes" and name in {f"slack_{t}" for t in _MESSAGE_TOOLS}):
        return _send_message
    if origin != "agnes":
        return None
    own = AGNES_WORDINGS.get(name)
    if own is not None:
        return own
    tool = _first_party_name(name)
    from app.chat.approval_phrases import PHRASES

    template = PHRASES.get(tool)
    if not template:
        return None

    def describe(args: dict, source: str | None) -> Described:
        variant = _variant(tool, args)
        return phrase_describer(variant[0] if variant else template)(args, source)

    return describe


def _first_party_name(name: str) -> str:
    from app.api.mcp.foundation_tools import RETIRED_TOOL_ALIASES

    return RETIRED_TOOL_ALIASES.get(name, name)


def _variant(tool: str, args: dict) -> tuple[str, bool] | None:
    from app.chat.approval_phrases import VARIANTS

    for flags, text, destructive in VARIANTS.get(tool, ()):
        if all(args.get(key) is value for key, value in flags.items()):
            return text, destructive
    return None


def _destructive(origin: str, name: str, args: dict) -> bool:
    if origin == "builtin":
        return False
    tool = _first_party_name(name) if origin == "agnes" else name
    variant = _variant(tool, args) if origin == "agnes" else None
    if variant is not None:
        return variant[1]
    return any(word in _DESTRUCTIVE_WORDS for word in _humanize(tool).split())


_AGENT_REF_KEYS = ("agent", "agent_id", "agent_slug", "slug")


def _with_agent_names(name: str, args: dict, user_email: str | None) -> dict:
    refs = _AGENT_REF_KEYS if name.startswith("agent") else ("agent", "agent_id")
    keys = [k for k in refs if isinstance(args.get(k), str) and args[k].strip()]
    if not user_email or not keys:
        return args
    try:
        from src.repositories import agents_repo, users_repo

        user = users_repo().get_by_email(user_email)
        if user is None:
            return args
        named = dict(args)
        for key in keys:
            row = agents_repo().get_runnable_by_slug(user["id"], args[key].strip())
            if row and isinstance(row.get("name"), str) and row["name"].strip():
                named[key] = row["name"].strip()
        return named
    except Exception:
        logger.debug("plain approval sentence: agent name lookup failed for %s", name, exc_info=True)
        return args


def build_plain_preview(
    tool: str | None, arguments: dict | None, *, engine: bool = False, user_email: str | None = None
) -> dict:
    origin, source, name = split_tool(tool, engine=engine)
    if source is None and origin != "builtin":
        prefix = name.partition("_")[0]
        source = prefix if prefix in _MESSAGING_SERVICES else None
    args = arguments if isinstance(arguments, dict) else {}
    if origin == "agnes":
        args = _with_agent_names(name, args, user_email)
    describe = _describer(origin, source, name)
    headline, sentence = describe(args, source) if describe else _generic(_strip_source(name, source), source, args)
    facts: list[dict[str, str]] = []
    allow_label: str | None = None
    app_label: str | None = None
    if origin == "agnes" and _first_party_name(name) == "data_app_action_call":
        from src.data_apps.views_service import action_approval_preview

        wording = action_approval_preview(args.get("slug"), args.get("action"), args.get("parameters"))
        if wording:
            # The app's own words for its write, filled with the values the agent passed.
            headline = wording["headline"]
            sentence = _Sentence().strong(headline)
            facts = list(wording["facts"])
            allow_label = wording["allow_label"]
            app_label = wording["app"]
            for note in wording["notes"]:
                sentence.notes.append(note)
            sentence.notes.append(f"Runs in {wording['app']} as you.")
    if not headline.endswith("?"):
        sentence.text(".")
    return {
        "kind": "action",
        "tool": name or "tool",
        "headline": headline,
        "destructive": _destructive(origin, name, args),
        "readable": False,
        "artifact_title": None,
        "artifact_url": None,
        "sentence": sentence.parts,
        "facts": facts,
        "allow_label": allow_label,
        # The app the write runs in, for the card's header (the note above says the same in words).
        "app_label": app_label,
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


def arguments_for_sentence(frame: dict) -> dict | None:
    from app.chat.approval_preview import arguments_of

    arguments = arguments_of(frame)
    if arguments is not None:
        return arguments
    command = frame.get("command")
    if frame.get("tool") == "Bash" and isinstance(command, str):
        return {"command": command}
    return None


def attach_plain_preview(
    frame: dict, arguments: dict | None, *, engine: bool = False, user_email: str | None = None
) -> None:
    if frame.get("plan") or isinstance(frame.get("preview"), dict):
        return
    if frame.get("command_cut") and isinstance(arguments, dict):
        origin, _, name = split_tool(frame.get("tool"), engine=engine)
        if origin == "builtin" and name == "Bash":
            arguments = {**arguments, "description": None}
    frame["preview"] = build_plain_preview(frame.get("tool"), arguments, engine=engine, user_email=user_email)


__all__ = [
    "AGNES_WORDINGS",
    "BUILTIN_WORDINGS",
    "ENGINE_FIRST_PARTY_SERVERS",
    "FIRST_PARTY_SERVERS",
    "MAX_MAIN_ARGUMENTS",
    "VALUE_MAX_CHARS",
    "arguments_for_sentence",
    "attach_plain_preview",
    "build_plain_preview",
    "phrase_describer",
    "split_tool",
]
