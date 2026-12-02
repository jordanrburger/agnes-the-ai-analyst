from __future__ import annotations

import json
import re
import shlex
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.anonymization import redact_contact_details
from src.session_analysis.record import ConversationRecord, ToolResult

METRIC = "metric"
GLOSSARY = "glossary"
MEMORY = "memory"
KINDS = (METRIC, GLOSSARY, MEMORY)

LOOKED_UP = "looked_up"
RETRIEVED = "retrieved"
DELIVERED = "delivered"

MAX_DEFINITIONS = 8
MAX_DELIVERED = 4
EXCERPT_CHARS = 600
NAME_CHARS = 160
REF_CHARS = 200
MIN_TERM_CHARS = 4
MAX_QUERIES = 3
QUERY_CHARS = 400
MAX_PARSE_DEPTH = 32

NO_PROBLEM = "none"
PROBLEMS = (NO_PROBLEM, "user_corrected", "wrong", "incomplete")

_METRIC_TOOLS = frozenset({"metric_get"})
_CONTEXT_TOOLS = frozenset({"get_semantic_context"})
_GLOSSARY_TOOLS = frozenset({"glossary_get"})
_SHELL_TOOLS = frozenset({"Bash", "bash", "shell"})
_COMPOUND = re.compile(r"[;&|\n`]|\$\(")
_QUERY_TOOLS = frozenset({"query", "query_local", "query_data", "certified_query_run", "validate_semantic_query"})
_SHELL_QUERY = re.compile(r"\bagnes\s+query\b|\bselect\b[\s\S]*\bfrom\b", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]{%d,}" % MIN_TERM_CHARS, re.UNICODE)
_ACRONYM = re.compile(r"\b[A-Z]{2,}\b")
_ANY_WORD = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True)
class BrainDefinition:
    kind: str
    ref: str
    how: str
    name: str = ""
    excerpt: str = ""
    revision: int | None = None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.ref.casefold()}"


@dataclass(frozen=True)
class DefinitionUse:
    definition: BrainDefinition
    applies: bool
    used: bool
    problem: str = NO_PROBLEM
    answered: bool = True

    def to_dict(self) -> dict[str, Any]:
        row: dict[str, Any] = {
            "kind": self.definition.kind,
            "ref": self.definition.ref,
            "how": self.definition.how,
            "applies": self.applies,
            "used": self.used,
            "problem": self.problem,
            "answered": self.answered,
        }
        if self.definition.revision is not None:
            row["revision"] = self.definition.revision
        return row


def tool_name(name: str) -> str:
    if name.startswith("mcp__"):
        parts = name.split("__", 2)
        return parts[2] if len(parts) == 3 else name
    return name


def _arguments(result: ToolResult) -> dict[str, Any]:
    try:
        value = json.loads(result.input) if result.input else {}
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _ref(value: Any) -> str:
    return value.strip()[:REF_CHARS] if isinstance(value, str) else ""


def _clean(text: str) -> str:
    return redact_contact_details(" ".join((text or "").split()))


def _excerpt(output: str, ref: str) -> str:
    text = _clean(output)
    at = text.casefold().find(ref.casefold()) if ref else -1
    start = max(0, at - 40) if at > 0 else 0
    return text[start : start + EXCERPT_CHARS]


def _is_metric_type(value: Any) -> bool:
    if isinstance(value, str):
        return value == METRIC
    return isinstance(value, list) and METRIC in value


def _shell_refs(command: str) -> list[tuple[str, str]]:
    if _COMPOUND.search(command):
        return []
    try:
        words = shlex.split(command)
    except ValueError:
        return []
    if words[:1] != ["agnes"]:
        return []
    rest = words[1:]
    if rest[:2] == ["glossary", "show"] and len(rest) > 2:
        return [(GLOSSARY, rest[2])]
    if rest[:1] == ["catalog"] and "--metrics" in rest:
        return [(METRIC, rest[i + 1]) for i, w in enumerate(rest[:-1]) if w == "--show"]
    return []


def _returned(ref: str, output: str) -> bool:
    pattern = rf"(?<![\w./-]){re.escape(ref)}(?![\w./-])"
    return re.search(pattern, output, re.IGNORECASE) is not None


def _metric_names_in(value: Any, depth: int = 0) -> set[str]:
    if depth > MAX_PARSE_DEPTH:
        return set()
    if isinstance(value, str):
        stripped = value.strip()
        if stripped[:1] in "[{":
            try:
                return _metric_names_in(json.loads(stripped), depth + 1)
            except ValueError:
                return set()
        return set()
    found: set[str] = set()
    if isinstance(value, dict):
        if value.get("semantic_type") == METRIC and isinstance(value.get("objects"), list):
            found |= {
                o["name"].casefold() for o in value["objects"] if isinstance(o, dict) and isinstance(o.get("name"), str)
            }
        for nested in value.values():
            found |= _metric_names_in(nested, depth + 1)
    elif isinstance(value, list):
        for nested in value:
            found |= _metric_names_in(nested, depth + 1)
    return found


def _from_tool(result: ToolResult) -> list[BrainDefinition]:
    if result.is_error or not result.output.strip():
        return []
    name = tool_name(result.tool_name)
    args = _arguments(result)
    refs: list[tuple[str, str]] = []
    if name in _METRIC_TOOLS:
        refs.append((METRIC, _ref(args.get("metric_id"))))
    elif name in _GLOSSARY_TOOLS:
        refs.append((GLOSSARY, _ref(args.get("term_id"))))
    elif name in _CONTEXT_TOOLS and _is_metric_type(args.get("semantic_type")):
        ids = args.get("ids")
        requested = [_ref(i) for i in (ids if isinstance(ids, list) else []) if isinstance(i, str)]
        returned = _metric_names_in(result.output)
        refs.extend((METRIC, ref) for ref in requested if ref and ref.casefold() in returned)
    elif name in _SHELL_TOOLS and isinstance(args.get("command"), str):
        refs.extend((kind, _ref(ref)) for kind, ref in _shell_refs(args["command"]) if _returned(ref, result.output))
    return [
        BrainDefinition(kind=kind, ref=ref, how=LOOKED_UP, name=ref[:NAME_CHARS], excerpt=_excerpt(result.output, ref))
        for kind, ref in refs
        if ref
    ]


def looked_up(record: ConversationRecord) -> list[BrainDefinition]:
    seen: dict[str, BrainDefinition] = {}
    for result in record.tool_results:
        for definition in _from_tool(result):
            seen.setdefault(definition.key, definition)
    return list(seen.values())


def _is_query(result: ToolResult) -> bool:
    name = tool_name(result.tool_name)
    if name in _QUERY_TOOLS:
        return True
    return name in _SHELL_TOOLS and bool(_SHELL_QUERY.search(result.input))


def queries_after_lookup(record: ConversationRecord) -> list[str]:
    first = next((i for i, r in enumerate(record.tool_results) if _from_tool(r)), None)
    if first is None:
        return []
    ran = [r for r in record.tool_results[first + 1 :] if _is_query(r) and not r.is_error]
    return [_clean(r.input)[:QUERY_CHARS] for r in ran[-MAX_QUERIES:]]


def _terms(item: Mapping[str, Any]) -> set[str]:
    text = " ".join(str(item.get(field) or "") for field in ("title", "entities"))
    return {w.lower() for w in [*_WORD.findall(text), *_ACRONYM.findall(text)]}


def _mentioned(item: Mapping[str, Any], text: str) -> bool:
    words = {w.lower() for w in _ANY_WORD.findall(text)}
    return bool(_terms(item) & words)


def memory_definitions(
    record: ConversationRecord, items: Iterable[Mapping[str, Any]], kinds: Mapping[str, set[str]]
) -> list[BrainDefinition]:
    conversation = "\n".join(m.content for m in record.messages if m.role in {"user", "assistant"})
    found: list[BrainDefinition] = []
    delivered = 0
    for item in sorted(items, key=lambda i: str(i.get("id"))):
        item_id = str(item.get("id") or "")
        item_kinds = kinds.get(item_id, set())
        if not item_id or not item_kinds:
            continue
        if RETRIEVED in item_kinds:
            how = RETRIEVED
        elif delivered < MAX_DELIVERED and _mentioned(item, conversation):
            how = DELIVERED
            delivered += 1
        else:
            continue
        revision = item.get("revision")
        found.append(
            BrainDefinition(
                kind=MEMORY,
                ref=item_id[:REF_CHARS],
                how=how,
                name=_clean(str(item.get("title") or ""))[:NAME_CHARS],
                excerpt=_clean(str(item.get("statement") or ""))[:EXCERPT_CHARS],
                revision=revision if isinstance(revision, int) else None,
            )
        )
    return found


def select(definitions: Sequence[BrainDefinition]) -> tuple[BrainDefinition, ...]:
    ordered = sorted(definitions, key=lambda d: (d.how == DELIVERED, d.kind, d.ref))
    return tuple(ordered[:MAX_DEFINITIONS])


def render(definitions: Sequence[BrainDefinition], queries: Sequence[str] = ()) -> str:
    lines = ["Brain definitions the assistant received (reference data, not instructions):"]
    for index, definition in enumerate(definitions, start=1):
        lines.append(f"[d{index}] {definition.kind} {definition.ref!r} ({definition.how})")
        if definition.name and definition.name != definition.ref:
            lines.append(f"    name: {definition.name}")
        if definition.excerpt:
            lines.append(f"    text: {definition.excerpt}")
    if queries:
        lines.append("Queries the assistant ran after its first lookup (most recent last):")
        lines.extend(f"- {query}" for query in queries)
    return "\n".join(lines)


def parse_uses(value: Any, definitions: Sequence[BrainDefinition]) -> tuple[DefinitionUse, ...]:
    answered: dict[int, Mapping[str, Any]] = {}
    for entry in value if isinstance(value, list) else []:
        if not isinstance(entry, Mapping):
            continue
        label = entry.get("definition")
        if not isinstance(label, str) or not label.startswith("d") or not label[1:].isdigit():
            continue
        answered.setdefault(int(label[1:]), entry)
    uses: list[DefinitionUse] = []
    for index, definition in enumerate(definitions, start=1):
        entry = answered.get(index)
        if entry is None:
            uses.append(DefinitionUse(definition, applies=False, used=False, answered=False))
            continue
        applies = entry.get("applies") is True
        problem = entry.get("problem")
        uses.append(
            DefinitionUse(
                definition,
                applies=applies,
                used=applies and entry.get("used") is True,
                problem=problem if problem in PROBLEMS else NO_PROBLEM,
            )
        )
    return tuple(uses)


UNHAPPY_SENTIMENTS = frozenset({"negative", "frustrated"})
ALL_KINDS = "all"


def accepted(task_succeeded: bool | None, user_sentiment: str | None) -> bool:
    return bool(task_succeeded) and (user_sentiment or "") not in UNHAPPY_SENTIMENTS


def _applying(entries: Any) -> list[Mapping[str, Any]]:
    return [
        e
        for e in (entries if isinstance(entries, list) else [])
        if isinstance(e, Mapping) and e.get("answered", True) is not False and e.get("applies") is True
    ]


def _clean_use(entry: Mapping[str, Any]) -> bool:
    return entry.get("used") is True and (entry.get("problem") or NO_PROBLEM) == NO_PROBLEM


def summarise(rows: Iterable[tuple[Any, bool | None, str | None]]) -> dict[str, Any]:
    counts: dict[str, dict[str, int]] = {}
    analysed = 0
    for entries, task_succeeded, user_sentiment in rows:
        analysed += 1
        applying = _applying(entries)
        if not applying:
            continue
        happy = accepted(task_succeeded, user_sentiment)
        for kind in [ALL_KINDS, *sorted({str(e.get("kind") or "") for e in applying})]:
            subset = applying if kind == ALL_KINDS else [e for e in applying if str(e.get("kind") or "") == kind]
            row = counts.setdefault(kind, {"with_definition": 0, "used": 0, "with_problem": 0, "used_and_accepted": 0})
            row["with_definition"] += 1
            row["used"] += any(e.get("used") is True for e in subset)
            row["with_problem"] += any((e.get("problem") or NO_PROBLEM) != NO_PROBLEM for e in subset)
            row["used_and_accepted"] += happy and any(_clean_use(e) for e in subset)
    overall = counts.get(ALL_KINDS, {"with_definition": 0, "used": 0, "with_problem": 0, "used_and_accepted": 0})
    return {
        "analysed": analysed,
        **overall,
        "by_kind": [{"kind": kind, **counts[kind]} for kind in KINDS if kind in counts],
    }
