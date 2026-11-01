"""Pure helpers for UsageProcessor — event extraction from Claude Code session jsonls.

Session JSONL shape (as documented in dev_docs/session_explore.md and verified
against live samples):

Each line is a top-level event dict with:
  {
    "type": "user" | "assistant" | "progress" | "system" |
            "tool_use_result" | "summary" | "file-history-snapshot" |
            "queue-operation" | ...,
    "uuid": "event-uuid",
    "parentUuid": "parent-event-uuid",
    "sessionId": "session-uuid",
    "timestamp": "2026-05-12T07:30:00.000Z",
    "cwd": "/path/to/cwd",
    "message": {
      "role": "user" | "assistant",
      "model": "claude-...",       # present on assistant turns
      "content": [                 # array or plain string on user turns
        {"type": "text", "text": "..."},
        {"type": "tool_use", "id": "tu_123", "name": "Bash", "input": {...}},
        {"type": "tool_result", "tool_use_id": "tu_123", "is_error": false, "content": [...]}
      ]
    }
  }

Tool results appear as:
- Inline content items of type "tool_result" inside a user-role message, OR
- As top-level events of type "tool_use_result" (older Claude Code versions)

is_error correlation: build a map of {tool_use_id: True} from tool_result
items on the first pass, then apply to matching tool_use events.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import cached_property
from typing import Any

from src.audit_events import names_owner_only_tool
from src.marketplace_item_index import BareNameIndex, load_bare_name_index_from_repos, lookup_bare_name
from src.repositories import marketplace_plugins_repo, store_entities_repo

# v11: TWO changes landed together, each of which was cut as v10 on its
# own branch. The version is the reprocess signal, so shipping both AS v10
# would leave a session already processed at v10 by one of them never
# reprocessed for the other. Bumped once, for both:
#
#  (a) per-assistant-turn token rows. The processor now emits one
# `usage_turns` row per assistant turn that reports a `message.usage` block
# (`iter_turn_usage` below), so tokens — including the two cache counters —
# are attributable to a turn and a model instead of only to a whole session.
# Bumping the version is the signal operators reprocess on
# (`agnes admin telemetry reprocess` / POST /api/admin/telemetry/reprocess), which
# clears the `usage` state rows and backfills turns for sessions already on
# disk. The write is idempotent — unique on (session_file, turn_uuid) — so a
# reprocess cannot double-count.
#
#  (b) summary `tool_calls` now counts EVERY tool invocation the model made
# (tool_use + mcp_call + subagent), not only the plain-tool subset. The old
# definition made the number a lie on any MCP-heavy session — a web-chat
# session whose tools are all MCP-served showed "Tool calls: 0" next to a
# transcript full of tool cards — and left `tool_errors` (which has always
# counted errors across ALL tool events) with a mismatched denominator, so
# the KPI error rate could exceed 100%. `mcp_calls` / `subagent_dispatches`
# remain as breakdowns of the total. Historic summary rows keep the old
# number until their file changes or an admin runs
# `POST /api/admin/telemetry/reprocess` (`agnes admin telemetry reprocess`).
# (v9: phase-6 plugin-level rollup parity for flea. `_aggregate_events`
# produces synthetic (source='flea', type='plugin', parent_plugin='',
# name=<plugin_synth>) rows aggregating nested skill/agent invocations,
# mirroring the curated path. Without this, flea plugin entity cards +
# detail telemetry chips read 0 from `_load_invocation_stats` (which
# filters `parent_plugin = ''` for flea) even though nested children
# had correct rollup rows. Bump forces a re-aggregation pass so historic
# nested-invocation data fills the new plugin-level rows.)
# (v8: phase-5 attribution keyspace fix + phase-4 bundle rename. Lookup
# tables key by `store_entities.synthetic_name` instead of `name`;
# `_attribute_event` gained the flea-plugin-nested branch so nested
# skills inside flea plugins flow into rollup tables.)
# (v5: v46 marketplace-telemetry refactor swapped AttributionLookup for
# MarketplaceItemLookup. Identifier prefix (`<plugin>:<local>`) now drives
# attribution and usage_events.source / ref_id are populated per-event from
# the live marketplace_plugins + store_entities tables.)
# (v4: #293 user_id column; v3: #303 <command-name> slash extraction.)
USAGE_PROCESSOR_VERSION = 16

#: The event_types that are a tool invocation by the model — one Anthropic
#: `tool_use` block each. `slash_command` is excluded: it is a user action,
#: not a model call, and can never carry `is_error`.
TOOL_EVENT_TYPES = frozenset({"tool_use", "mcp_call", "subagent"})

# Claude Code wraps user-typed slash invocations as
# <command-name>/<name></command-name> inside the user message content
# (raw "/foo" plain text never reaches the jsonl). Tag may sit anywhere
# in the text — typically after a <command-message> sibling — so we
# search rather than anchor at start. Name pattern matches both flat
# commands (`clear`, `exit`) and plugin-prefixed ones (`plugin:name`).
COMMAND_NAME_RE = re.compile(r"<command-name>/([A-Za-z][\w:-]*)</command-name>")

CHAT_SLASH_COMMAND_RE = re.compile(r"/([A-Za-z0-9][A-Za-z0-9_.-]*(?::[A-Za-z0-9][A-Za-z0-9_.-]*)?)(?:\s|$)")

CHAT_EXPORT_PREFIX = "chat-"


def is_chat_export(session_key: str, session_id: str | None) -> bool:
    if not session_id:
        return False
    return session_key.rsplit("/", 1)[-1] == f"{CHAT_EXPORT_PREFIX}{session_id}.jsonl"


def _user_text_parts(content: Any) -> list[str]:
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [
            item["text"]
            for item in content
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
        ]
    return []


_INJECTED_PROMPT_PREFIXES = (
    "<task-notification>",
    "<local-command-stdout>",
    "<local-command-stderr>",
    "<local-command-caveat>",
    "<bash-stdout>",
    "<bash-stderr>",
    "<ci-monitor-event>",
    "<side-sessions-event>",
    "<cross-session-message",
    "<scheduled-task",
    "<environment_context>",
    "<user_instructions>",
    "<recommended_plugins>",
    "<turn_aborted>",
    "# AGENTS.md instructions",
    "[Request interrupted by user",
    "This session is being continued from a previous conversation",
)
_LEADING_SYSTEM_REMINDERS = re.compile(r"^\s*(?:<system-reminder>.*?</system-reminder>\s*)+", re.DOTALL)


def is_typed_prompt(turn: dict) -> bool:
    if turn.get("type") != "user" or turn.get("isMeta") is True or turn.get("isCompactSummary") is True:
        return False
    msg = turn.get("message")
    if not isinstance(msg, dict) or msg.get("role", "user") != "user":
        return False
    parts = _user_text_parts(msg.get("content"))
    if not parts:
        return False
    origin = turn.get("origin")
    if isinstance(origin, dict):
        return origin.get("kind", "human") == "human"
    text = _LEADING_SYSTEM_REMINDERS.sub("", "\n".join(parts)).lstrip()
    return not text.startswith(_INJECTED_PROMPT_PREFIXES)


def _counts_as_new_prompt(turn: dict, seen: set[str]) -> bool:
    if not is_typed_prompt(turn):
        return False
    prompt_id = _non_empty_str(turn.get("promptId"))
    if prompt_id is None:
        return True
    if prompt_id in seen:
        return False
    seen.add(prompt_id)
    return True


def _typed_chat_command(text_parts: list[str]) -> str | None:
    text = "".join(text_parts)
    if COMMAND_NAME_RE.search(text):
        return None
    match = CHAT_SLASH_COMMAND_RE.match(text)
    return match.group(1) if match else None


def _skills_answering(turns: list[dict], start: int) -> set[str]:
    skills: set[str] = set()
    for position in range(start + 1, len(turns)):
        turn = turns[position]
        turn_type = turn.get("type", "")
        content = (turn.get("message") or {}).get("content", [])
        if turn_type == "user" and _user_text_parts(content):
            break
        if turn_type != "assistant" or not isinstance(content, list):
            continue
        for item in content:
            if isinstance(item, dict) and item.get("type") == "tool_use" and item.get("name") == "Skill":
                inp = item.get("input") or {}
                name = inp.get("skill") or inp.get("name") if isinstance(inp, dict) else None
                if isinstance(name, str) and name:
                    skills.add(name)
    return skills


def _answered_by_skill(typed: str, skills: set[str]) -> bool:
    return typed in skills


# Event types to skip entirely
_SKIP_TYPES = frozenset(
    {
        "system",
        "summary",
        "file-history-snapshot",
        "queue-operation",
        "progress",
    }
)


@dataclass(frozen=True)
class ParsedEvent:
    event_uuid: str | None
    parent_uuid: str | None
    tool_id: str | None  # tool_use 'id' (tu_xxx) from message.content item; None for slash_command
    event_type: str  # 'tool_use' | 'slash_command' | 'subagent' | 'mcp_call'
    tool_name: str | None
    skill_name: str | None
    subagent_type: str | None
    command_name: str | None
    is_error: bool
    model: str | None
    cwd: str | None
    occurred_at: datetime


def _parse_ts(ts_str: str | None) -> datetime | None:
    """Parse ISO 8601 timestamp to aware datetime. Returns None on failure."""
    if not ts_str:
        return None
    try:
        ts_str = ts_str.replace("Z", "+00:00")
        return datetime.fromisoformat(ts_str)
    except (ValueError, TypeError):
        return None


def collect_error_map(turns: list[dict]) -> dict[str, bool]:
    """First-pass: collect tool_use_id → is_error from all tool_result items.

    Tool results appear in two places:
    1. As content items inside user-role messages (type='tool_result')
    2. As top-level events of type='tool_use_result'
    """
    errors: dict[str, bool] = {}
    for turn in turns:
        turn_type = turn.get("type", "")

        # Top-level tool_use_result events (older Claude Code)
        if turn_type == "tool_use_result":
            tu_id = turn.get("tool_use_id") or turn.get("toolUseId")
            if tu_id and turn.get("is_error"):
                errors[tu_id] = True

        # Inline tool_result content blocks inside user messages
        msg = turn.get("message", {}) or {}
        content = msg.get("content", [])
        if isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == "tool_result":
                    tu_id = item.get("tool_use_id")
                    if tu_id and item.get("is_error"):
                        errors[tu_id] = True

    return errors


def iter_events(
    turns: list[dict], *, chat_origin: bool = False, known_errors: Mapping[str, bool] | None = None
) -> Iterator[ParsedEvent]:
    """Walk parsed JSONL turns and yield ParsedEvent for each observable event.

    Recognises:
    - Assistant tool_use blocks → event_type='tool_use' (or 'subagent'/'mcp_call')
    - Skill tool → also extracts skill_name
    - Task/Agent tools → event_type='subagent'
    - mcp__* tools → event_type='mcp_call'
    - User messages containing a <command-name>/foo</command-name> tag
      (Claude Code's wire format for user-typed slash invocations)
      → event_type='slash_command', command_name='foo'

    Skips: system, summary, file-history-snapshot, queue-operation, progress.
    """
    error_map = {**(known_errors or {}), **collect_error_map(turns)}

    for index, turn in enumerate(turns):
        turn_type = turn.get("type", "")
        if turn_type in _SKIP_TYPES:
            continue

        ts = _parse_ts(turn.get("timestamp")) or datetime.now(UTC)
        cwd = turn.get("cwd")
        event_uuid = turn.get("uuid")
        parent_uuid = turn.get("parentUuid")

        msg = turn.get("message", {}) or {}
        content = msg.get("content", [])
        model = msg.get("model")

        if turn_type == "assistant":
            if isinstance(content, list):
                for item in content:
                    if not isinstance(item, dict):
                        continue
                    if item.get("type") != "tool_use":
                        continue

                    tool_id = item.get("id", "")
                    tool_name = item.get("name") or ""
                    if names_owner_only_tool(tool_name):
                        continue
                    inp = item.get("input") or {}
                    is_error = error_map.get(tool_id, False)

                    # Classify event type
                    skill_name: str | None = None
                    subagent_type: str | None = None
                    command_name: str | None = None

                    if tool_name == "Skill":
                        event_type = "tool_use"
                        # Real Skill input shape varies; check both keys
                        skill_name = inp.get("skill") or inp.get("name") or None
                    elif tool_name in ("Task", "Agent"):
                        event_type = "subagent"
                        subagent_type = inp.get("subagent_type") or tool_name
                    elif tool_name.startswith("mcp__"):
                        event_type = "mcp_call"
                    else:
                        event_type = "tool_use"

                    yield ParsedEvent(
                        event_uuid=event_uuid,
                        parent_uuid=parent_uuid,
                        tool_id=tool_id or None,
                        event_type=event_type,
                        tool_name=tool_name or None,
                        skill_name=skill_name,
                        subagent_type=subagent_type,
                        command_name=command_name,
                        is_error=is_error,
                        model=model,
                        cwd=cwd,
                        occurred_at=ts,
                    )

        elif turn_type == "user":
            # Slash-invocation detection: scan user message content for
            # <command-name>/foo</command-name> tags. content is normally a
            # plain string on slash-invocation turns; tolerate the
            # list-of-blocks shape too in case Claude Code's wire format
            # shifts to structured content later.
            if isinstance(content, str):
                text_parts = [content]
            elif isinstance(content, list):
                # A block's ``text`` is whatever ``json.loads`` produced —
                # session jsonl carries no schema, and an uploaded transcript
                # may hold ``{"type": "text", "text": 42}``. Scanning a
                # non-string one raises inside ``COMMAND_NAME_RE.findall``
                # below, and ``run_processor`` leaves a session that raised
                # unmarked: one malformed block would re-wedge this file on
                # every scheduler tick, forever. Drop it, scan the rest.
                #
                # TODO: this is ``services.session_pipeline.lib``
                # ``.flatten_text_content`` open-coded; call it once #2720
                # lands it on main. A join is safe here — COMMAND_NAME_RE
                # matches no newline, so it can neither span nor lose a
                # block boundary.
                text_parts = [
                    item["text"]
                    for item in content
                    if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
                ]
            else:
                text_parts = []

            for text in text_parts:
                if not text:
                    continue
                for name in COMMAND_NAME_RE.findall(text):
                    yield ParsedEvent(
                        event_uuid=event_uuid,
                        parent_uuid=parent_uuid,
                        tool_id=None,
                        event_type="slash_command",
                        tool_name=None,
                        skill_name=None,
                        subagent_type=None,
                        command_name=name,
                        is_error=False,
                        model=None,
                        cwd=cwd,
                        occurred_at=ts,
                    )

            typed = _typed_chat_command(text_parts) if chat_origin else None
            if typed and not _answered_by_skill(typed, _skills_answering(turns, index)):
                yield ParsedEvent(
                    event_uuid=event_uuid,
                    parent_uuid=parent_uuid,
                    tool_id=None,
                    event_type="slash_command",
                    tool_name=None,
                    skill_name=None,
                    subagent_type=None,
                    command_name=typed,
                    is_error=False,
                    model=None,
                    cwd=cwd,
                    occurred_at=ts,
                )


# Synthetic plugin name Agnes uses to bundle flea-market store entities into
# a single Claude Code marketplace surface. Skill/agent/command identifiers
# from flea entities arrive as `flea:<synthetic_name>` in the JSONL.
FLEA_BUNDLE_PREFIX = "flea"


class MarketplaceItemLookup:
    """Preloads marketplace_plugins + store_entities into memory for O(1)
    per-event attribution.

    Claude Code writes plugin-defined skill/agent/command identifiers in the
    JSONL as ``<plugin_name>:<local_name>`` (e.g. ``grpn:design``). The prefix
    is the *plugin* name (curated plugin name, or the synthetic
    ``flea`` for flea entities); the local part is the
    skill/agent/command name relative to that plugin.

    ``resolve()`` returns ``(source, parent_plugin, name, type)``:
    - ``source``: ``'curated'`` | ``'flea'`` | ``'builtin'``
    - ``parent_plugin``: the prefix when it matched a plugin, ``''`` otherwise
      (also ``''`` for flea entities, which are standalone — no parent)
    - ``name``: the local-part when source is curated/flea, ``None`` otherwise
    - ``type``: ``'skill'`` | ``'agent'`` — derived from the event_type
      (slash commands count as skill per product rule).
    """

    def __init__(self, bare_index: BareNameIndex | None = None):
        self._bare_index = bare_index
        # Routed through the src.repositories factory (not a raw conn read)
        # so both lookups hit the active backend — a raw DuckDB read here
        # silently returned zero rows on Postgres instances.
        self._curated_plugins: set[str] = set(marketplace_plugins_repo().list_distinct_names())
        # v49 phase-5: lookup table keyed by `synthetic_name` (the
        # `<name>-by-<owner>` slug baked into the served plugin tree). Claude
        # Code writes the local part of a flea invocation as that synthetic
        # name (`flea:xlsx-by-c-marustamyan`), so matching against `name`
        # (un-suffixed) never landed. Type comes along so the rollup writer
        # knows whether to record the invocation as skill / agent / plugin.
        self._flea_entities: dict[str, str] = store_entities_repo().list_approved_synthetic_types()
        # Flea PLUGIN entities can be matched as a prefix too — `<plugin>:<inner>`
        # invocations of a skill / agent that lives inside a flea plugin bundle
        # land here, mirroring the curated nested attribution path. Standalone
        # flea entities still flow through the FLEA_BUNDLE_PREFIX branch.
        # Set carries synthetic_names because that's the plugin slug Claude
        # Code resolves at install time (v49 phase-4: `data["name"] = suffixed`
        # in `_bake_plugin_tree` for type='plugin' entities).
        self._flea_plugins: set[str] = {
            synthetic for synthetic, ent_type in self._flea_entities.items() if ent_type == "plugin"
        }

    @cached_property
    def fingerprint(self) -> str:
        bare = None
        if self._bare_index is not None:
            bare = [
                self._bare_index.complete,
                sorted([list(key), sorted(map(repr, targets))] for key, targets in self._bare_index.targets.items()),
            ]
        material = json.dumps([sorted(self._curated_plugins), sorted(self._flea_entities.items()), bare])
        return hashlib.sha256(material.encode()).hexdigest()

    def resolve(self, event: ParsedEvent) -> tuple[str, str, str | None, str | None]:
        """Return ``(source, parent_plugin, name, type)``.

        Priority order — first identifier with a ``:`` prefix that matches a
        known plugin wins.
        """
        # (identifier, default_type_when_matched)
        candidates = (
            (event.skill_name, "skill"),
            (event.subagent_type, "agent"),
            (event.command_name, "skill"),  # slash commands counted as skill
        )
        for ident, default_type in candidates:
            if not ident or ":" not in ident:
                continue
            prefix, local = ident.split(":", 1)
            if prefix == FLEA_BUNDLE_PREFIX:
                ent_type = self._flea_entities.get(local)
                if ent_type:
                    # For a flea entity bundle, the local-part *is* the
                    # entity name and its type comes from the registry.
                    # Standalone flea items have no parent plugin.
                    return ("flea", "", local, ent_type)
                # Bundle prefix but no matching entity — likely archived
                # since the event was written. Fall through to builtin.
                continue
            if prefix in self._curated_plugins:
                return ("curated", prefix, local, default_type)
            if prefix in self._flea_plugins:
                # Skill / agent nested inside a flea plugin bundle. Same
                # shape as curated: source='flea', parent_plugin=<plugin
                # name>, name=<inner local-part>.
                return ("flea", prefix, local, default_type)
            # Unknown plugin prefix — fall through to builtin (matches the
            # rebuild_rollups filter that excludes unattributed events).
        bare = lookup_bare_name(self._bare_index, event.skill_name, event.subagent_type, event.command_name)
        if bare is not None:
            source, type_, parent, name = bare
            return (source, parent, name, type_)
        return ("builtin", "", None, None)


def load_marketplace_item_lookup() -> MarketplaceItemLookup:
    return MarketplaceItemLookup(bare_index=load_bare_name_index_from_repos())


def usage_event_rows(
    events: list[ParsedEvent],
    *,
    session_id: str,
    session_file: str,
    username: str | None,
    user_id: str | None,
    lookup: Any,
) -> list[dict]:
    rows = []
    for e in events:
        source, parent_plugin, _local, _type = lookup.resolve(e)
        ref_id = parent_plugin or None
        id_input = (
            f"{session_id}|{e.event_uuid or ''}|{e.tool_id or ''}"
            f"|{e.event_type}|{e.tool_name or ''}"
            f"|{e.command_name or ''}"
        )
        rows.append(
            {
                "id": hashlib.sha256(id_input.encode()).hexdigest(),
                "session_id": session_id,
                "session_file": session_file,
                "username": username,
                "user_id": user_id,
                "event_uuid": e.event_uuid,
                "parent_uuid": e.parent_uuid,
                "event_type": e.event_type,
                "tool_name": e.tool_name,
                "skill_name": e.skill_name,
                "subagent_type": e.subagent_type,
                "command_name": e.command_name,
                "is_error": e.is_error,
                "source": source,
                "ref_id": ref_id,
                "model": e.model,
                "cwd": e.cwd,
                "occurred_at": e.occurred_at,
                "processor_version": USAGE_PROCESSOR_VERSION,
            }
        )
    return rows


#: ``message.usage`` key -> the column every usage surface stores it under.
#: The jsonl names both cache counters ``*_input_tokens``; the storage schema
#: (``usage_session_summary``, ``usage_turns``) drops the "input" because a
#: cache write is not an input read.
_USAGE_TOKEN_COLUMNS = (
    ("input_tokens", "input_tokens"),
    ("output_tokens", "output_tokens"),
    ("cache_read_input_tokens", "cache_read_tokens"),
    ("cache_creation_input_tokens", "cache_creation_tokens"),
)


TOKEN_COLUMNS = tuple(column for _key, column in _USAGE_TOKEN_COLUMNS)

PROCESSOR_SURFACE = "claude_code"


def _token_counts(msg: Any) -> dict[str, int] | None:
    """The four token counters from one assistant message's ``usage`` block.

    ``None`` when the message reports no usage at all: an unmeasured turn
    must not become a row of zeros claiming otherwise. Sessions older than
    prompt caching simply lack the ``cache_*`` keys, and non-int values
    (corrupt jsonl) count as zero — one bad turn can't poison a session.
    """
    if not isinstance(msg, dict):
        return None
    usage = msg.get("usage")
    if not isinstance(usage, dict) or not usage:
        return None
    counts: dict[str, int] = {}
    for key, column in _USAGE_TOKEN_COLUMNS:
        value = usage.get(key, 0)
        counts[column] = value if isinstance(value, int) else 0
    return counts


@dataclass(frozen=True)
class MessageUsage:
    turn_uuid: str | None
    parent_uuid: str | None
    model: str | None
    occurred_at: datetime | None
    counts: dict[str, int]
    prompts: int = 0


def _non_empty_str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _message_key(turn: dict, msg: Any) -> tuple[str, str] | None:
    message_id = _non_empty_str(msg.get("id")) if isinstance(msg, dict) else None
    if message_id is not None:
        return ("message_id", message_id)
    line_uuid = _non_empty_str(turn.get("uuid"))
    if line_uuid is not None:
        return ("line_uuid", line_uuid)
    return None


def _is_first_line_of_its_message(turn: dict, msg: Any, counted: set[tuple[str, str]]) -> bool:
    message_key = _message_key(turn, msg)
    if message_key is None:
        return True
    if message_key in counted:
        return False
    counted.add(message_key)
    return True


def _message_usage(turns: list[dict], seen_prompts: set[str] | None) -> tuple[list[MessageUsage], int]:
    messages: list[MessageUsage] = []
    position_of: dict[tuple[str, str], int] = {}
    pending = 0
    for turn in turns:
        if turn.get("type") == "user":
            if seen_prompts is not None:
                pending += _counts_as_new_prompt(turn, seen_prompts)
            continue
        if turn.get("type") != "assistant":
            continue
        msg = turn.get("message")
        counts = _token_counts(msg)
        if counts is None:
            continue
        line = MessageUsage(
            turn_uuid=_non_empty_str(turn.get("uuid")),
            parent_uuid=turn.get("parentUuid"),
            model=msg.get("model"),
            occurred_at=_parse_ts(turn.get("timestamp")),
            counts=counts,
            prompts=pending,
        )
        message_key = _message_key(turn, msg)
        position = None if message_key is None else position_of.get(message_key)
        if position is None:
            if message_key is not None:
                position_of[message_key] = len(messages)
            messages.append(line)
            pending = 0
        elif messages[position].turn_uuid is None and line.turn_uuid is not None:
            counted_once = messages[position]
            messages[position] = replace(
                line, model=counted_once.model, counts=counted_once.counts, prompts=counted_once.prompts
            )
    return messages, pending


def iter_message_usage(turns: list[dict]) -> Iterator[MessageUsage]:
    yield from _message_usage(turns, None)[0]


def turn_usage_rows(
    turns: list[dict], *, seen_prompts: Iterable[str] = (), unanswered: int = 0
) -> tuple[list[dict], int]:
    messages, trailing = _message_usage(turns, set(seen_prompts))
    rows: list[dict] = []
    carried = unanswered
    for usage in messages:
        carried += usage.prompts
        if usage.turn_uuid is None:
            continue
        rows.append(
            {
                "turn_uuid": usage.turn_uuid,
                "parent_uuid": usage.parent_uuid,
                "model": usage.model,
                **usage.counts,
                "occurred_at": usage.occurred_at,
                "prompts": carried,
            }
        )
        carried = 0
    return rows, carried + trailing


def iter_turn_usage(turns: list[dict]) -> Iterator[dict]:
    """Yield one token record per assistant turn that reports usage.

    Keys are ``usage_turns`` column names, so a caller only adds the session
    identity (``session_file`` / ``session_id`` / ``user_id`` / ``surface``)
    before handing the dict to ``usage_turns_repo().insert_batch``.

    Skipped:

    * turns with no ``usage`` block — nothing was measured;
    * turns with no ``uuid`` — ``turn_uuid`` is half the idempotency key
      ``(session_file, turn_uuid)``, so a row without one could not be
      de-duplicated when the session is re-processed.

    ``occurred_at`` is the event's own timestamp and stays ``None`` when it
    cannot be parsed. Contrast :func:`iter_events`, which falls back to
    "now": there the value only orders events, while a turn carries tokens
    into time windows, and stamping an unparseable timestamp with "now"
    would drag a backfilled session's tokens into today's totals.
    """
    yield from turn_usage_rows(turns)[0]


_ACTIVE_GAP_SECONDS = 600
_EVENT_COUNTERS: dict[str, Callable[[dict], bool]] = {
    "tool_calls": lambda e: e["event_type"] in TOOL_EVENT_TYPES,
    "tool_errors": lambda e: bool(e.get("is_error")),
    "skill_invocations": lambda e: bool(e.get("skill_name")),
    "subagent_dispatches": lambda e: e["event_type"] == "subagent",
    "mcp_calls": lambda e: e["event_type"] == "mcp_call",
    "slash_commands": lambda e: e["event_type"] == "slash_command",
}


@dataclass
class SummaryFold:
    started_at: datetime | None = None
    ended_at: datetime | None = None
    block_start: datetime | None = None
    closed_blocks: list[float] = field(default_factory=list)
    user_messages: int = 0
    assistant_messages: int = 0
    models: dict[str, int] = field(default_factory=dict)
    tokens: dict[str, int] = field(default_factory=lambda: dict.fromkeys(TOKEN_COLUMNS, 0))
    counters: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_EVENT_COUNTERS, 0))
    tools: set[str] = field(default_factory=set)
    skills: set[str] = field(default_factory=set)
    prompts: set[str] = field(default_factory=set)

    def add_lines(self, turns: list[dict]) -> None:
        timestamps = sorted(ts for t in turns if (ts := _parse_ts(t.get("timestamp"))))
        if timestamps and self.ended_at is not None and timestamps[0] < self.ended_at:
            raise ValueError("lines added to a summary fold must not precede the lines already in it")
        for ts in timestamps:
            if self.ended_at is None or self.block_start is None:
                self.started_at = self.block_start = self.ended_at = ts
                continue
            if (ts - self.ended_at).total_seconds() > _ACTIVE_GAP_SECONDS:
                self.closed_blocks.append((self.ended_at - self.block_start).total_seconds())
                self.block_start = ts
            self.ended_at = ts
        counted: set[tuple[str, str]] = set()
        for t in turns:
            turn_type = t.get("type", "")
            if turn_type == "user":
                if _counts_as_new_prompt(t, self.prompts):
                    self.user_messages += 1
            elif turn_type == "assistant":
                msg = t.get("message", {}) or {}
                if not _is_first_line_of_its_message(t, msg, counted):
                    continue
                self.assistant_messages += 1
                model = msg.get("model")
                if model:
                    self.models[model] = self.models.get(model, 0) + 1
        for usage in iter_message_usage(turns):
            for column in TOKEN_COLUMNS:
                self.tokens[column] += usage.counts[column]

    def add_events(self, events: list[dict]) -> None:
        for name, counts in _EVENT_COUNTERS.items():
            self.counters[name] += sum(1 for e in events if counts(e))
        self.tools.update(e["tool_name"] for e in events if e.get("tool_name"))
        self.skills.update(e["skill_name"] for e in events if e.get("skill_name"))

    def finish(self) -> dict:
        blocks = list(self.closed_blocks)
        if self.ended_at is not None and self.block_start is not None:
            blocks.append((self.ended_at - self.block_start).total_seconds())
        started_at, ended_at = self.started_at, self.ended_at
        model_counter = Counter(self.models)
        return {
            "started_at": started_at,
            "ended_at": ended_at,
            "active_seconds": int(sum(blocks)),
            "wall_seconds": int((ended_at - started_at).total_seconds()) if started_at and ended_at else 0,
            "user_messages": self.user_messages,
            "assistant_messages": self.assistant_messages,
            **self.counters,
            "distinct_tools": len(self.tools),
            "distinct_skills": len(self.skills),
            "primary_model": model_counter.most_common(1)[0][0] if model_counter else None,
            **self.tokens,
            "processor_version": USAGE_PROCESSOR_VERSION,
        }

    def to_state(self) -> dict:
        return {
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "ended_at": self.ended_at.isoformat() if self.ended_at else None,
            "block_start": self.block_start.isoformat() if self.block_start else None,
            "closed_blocks": [duration.hex() for duration in self.closed_blocks],
            "user_messages": self.user_messages,
            "assistant_messages": self.assistant_messages,
            "models": [[model, count] for model, count in self.models.items()],
            "tokens": dict(self.tokens),
            "counters": dict(self.counters),
            "tools": sorted(self.tools),
            "skills": sorted(self.skills),
            "prompts": sorted(self.prompts),
        }

    @classmethod
    def from_state(cls, state: Mapping[str, Any]) -> SummaryFold:
        def moment(value: str | None) -> datetime | None:
            return datetime.fromisoformat(value) if value else None

        return cls(
            started_at=moment(state["started_at"]),
            ended_at=moment(state["ended_at"]),
            block_start=moment(state["block_start"]),
            closed_blocks=[float.fromhex(duration) for duration in state["closed_blocks"]],
            user_messages=state["user_messages"],
            assistant_messages=state["assistant_messages"],
            models={model: count for model, count in state["models"]},
            tokens=dict(state["tokens"]),
            counters=dict(state["counters"]),
            tools=set(state["tools"]),
            skills=set(state["skills"]),
            prompts=set(state["prompts"]),
        )


def compute_summary(turns: list[dict], events: list[dict]) -> dict:
    """Build the usage_session_summary row dict from parsed turns and event rows.

    Caller must fill in 'session_file' and 'username' after calling this.
    events is a list of dicts (as produced by UsageProcessor, not ParsedEvent).
    """
    session_id = next((t.get("sessionId") for t in turns if t.get("sessionId")), None)
    fold = SummaryFold()
    fold.add_lines(turns)
    fold.add_events(events)
    return {"session_id": session_id or "", **fold.finish()}


# Refresh interval for the 30-day window snapshot. The daily fact + 7d window
# refresh on every UsageProcessor tick (~10 min) because they're cheap and
# need to reflect recent activity. The 30d window is fuller, costs more to
# rebuild, and barely shifts between ticks — refresh hourly instead. Tracked
# in `session_processor_state` (processor_name='marketplace_rollup_30d').
WINDOW_30D_REFRESH_SECONDS = 3600
_MARKETPLACE_30D_TRACKER = "marketplace_rollup_30d"
_MARKETPLACE_ATTRIBUTION_TRACKER = "marketplace_attribution"
MARKETPLACE_ATTRIBUTION_VERSION = USAGE_PROCESSOR_VERSION


def _identifier_split(skill_name, subagent_type, command_name, event_type):
    """Replicate MarketplaceItemLookup.resolve()'s prefix-split logic.

    Returns ``(prefix, local, default_type)`` or ``(None, None, None)`` if
    no identifier carries a plugin prefix. Used by the SQL rollup builder
    so the attribution logic stays in one place even though the loop runs
    in Python.
    """
    candidates = (
        (skill_name, "skill"),
        (subagent_type, "agent"),
        (command_name, "skill"),  # slash commands counted as skill (product rule)
    )
    for ident, default_type in candidates:
        if not ident or ":" not in ident:
            continue
        prefix, local = ident.split(":", 1)
        return prefix, local, default_type
    return None, None, None


def _attribute_event(
    curated_plugins: set[str],
    flea_entities: dict[str, str],
    flea_plugins: set[str],
    skill_name,
    subagent_type,
    command_name,
    event_type,
    bare_index: BareNameIndex | None = None,
):
    """Resolve one event to (source, type, parent_plugin, name).

    Returns None when the event doesn't belong in marketplace rollups
    (built-in tool, flat slash command, unknown plugin prefix).

    Lookup tables (curated_plugins, flea_entities, flea_plugins) are passed
    in so the caller can preload once and reuse across thousands of events.
    """
    prefixed = _attribute_prefixed(
        curated_plugins, flea_entities, flea_plugins, skill_name, subagent_type, command_name, event_type
    )
    if prefixed is not None:
        return prefixed
    return lookup_bare_name(bare_index, skill_name, subagent_type, command_name)


def _attribute_prefixed(
    curated_plugins: set[str],
    flea_entities: dict[str, str],
    flea_plugins: set[str],
    skill_name,
    subagent_type,
    command_name,
    event_type,
):
    prefix, local, default_type = _identifier_split(skill_name, subagent_type, command_name, event_type)
    if prefix is None:
        return None
    if prefix == FLEA_BUNDLE_PREFIX:
        ent_type = flea_entities.get(local)
        if ent_type is None:
            return None
        return ("flea", ent_type, "", local)
    if prefix in curated_plugins:
        return ("curated", default_type, prefix, local)
    if prefix in flea_plugins:
        # v49 phase-5: nested skill/agent inside a flea plugin bundle.
        # Same shape as curated nested attribution (source='flea',
        # parent_plugin=<synthetic plugin name>, name=<inner frontmatter
        # name>). Without this branch the rollup builder silently dropped
        # inner-item invocations even though MarketplaceItemLookup.resolve()
        # — used by the live writer — handled them since v6.
        return ("flea", default_type, prefix, local)
    return None


def _aggregate_events(
    events_rows,
    curated_plugins,
    flea_entities,
    flea_plugins,
    *,
    group_by_day: bool,
    bare_index: BareNameIndex | None = None,
):
    """Walk raw event rows and produce aggregated buckets.

    ``events_rows`` shape: (day, user_id, is_error, skill_name, subagent_type,
    command_name, event_type). When ``group_by_day=True`` returns rows keyed
    by (day, source, type, parent_plugin, name) — for daily fact. Else
    aggregates across the whole window (source, type, parent_plugin, name).

    Plugin-level aggregation (type='plugin' rows) is added by walking the
    child results once and grouping by parent.
    """
    # Bucket: key -> dict(count, users:set, errors)
    leaf: dict[tuple, dict] = {}
    for row in events_rows:
        day, uid, is_err, sk, sa, cm, etype = row
        attributed = _attribute_event(curated_plugins, flea_entities, flea_plugins, sk, sa, cm, etype, bare_index)
        if attributed is None:
            continue
        source, type_, parent, name = attributed
        if group_by_day:
            key = (day, source, type_, parent, name)
        else:
            key = (source, type_, parent, name)
        b = leaf.setdefault(key, {"count": 0, "users": set(), "errors": 0})
        b["count"] += 1
        if uid:
            b["users"].add(uid)
        if is_err:
            b["errors"] += 1

    # Plugin-level rollup: curated AND flea invocations get a parent row,
    # summing the children. distinct_users at plugin level recomputed across
    # child users so a user counted in two skills of the same plugin doesn't
    # double-count. v49 phase-6: extended to flea (was curated-only); without
    # this, flea plugin entities never got an aggregated row, so the
    # parent_plugin='' filter in `_load_invocation_stats` returned no rows
    # for plugin cards / detail telemetry chips even though nested children
    # were attributed correctly.
    plugin_bucket: dict[tuple, dict] = {}
    for key, vals in leaf.items():
        if group_by_day:
            day, source, type_, parent, name = key
        else:
            day = None
            source, type_, parent, name = key
        if source not in ("curated", "flea") or not parent:
            continue
        if group_by_day:
            pkey = (day, source, "plugin", "", parent)
        else:
            pkey = (source, "plugin", "", parent)
        pb = plugin_bucket.setdefault(pkey, {"count": 0, "users": set(), "errors": 0})
        pb["count"] += vals["count"]
        pb["users"] |= vals["users"]
        pb["errors"] += vals["errors"]
    leaf.update(plugin_bucket)
    return leaf
