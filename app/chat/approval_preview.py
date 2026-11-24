"""A readable ``preview`` for an approval card gating an artifact write.

Ask Agnes in Artifacts (#2983): when the chat agent wants to post a comment
or publish a version, the approval card used to show a non-technical reader
a dark block of raw JSON. The card now leads with one plain sentence — "Agnes
wants to post a comment on *Infra cost review* (version 5)" — followed by
the comment text rendered, and keeps the raw arguments behind a "Technical
details" disclosure. The ARGUMENTS stay the truth of what will run; this
module only derives labels from them plus what the server can vouch for.

Three tools get the full write preview here — ``artifact_comment``,
``artifact_comment_reply``, ``artifact_update`` — the writes whose whole
decision is "is this text right" (for a version: the text, plus what it
does to live data and the design system, both published with it). Every
other artifact tool that can ask for approval (share, unshare, password,
rotate link, trash, purge, delete a version, settings, webhooks, design
systems, …) gets the lighter ``action`` preview built in
:mod:`app.chat.approval_actions` (TEAG-374): a plain sentence plus one
labelled fact per argument — the recipients, the level and the confirm
flags ARE the decision there, so each is said in words, never dropped. The
reason the push sinks (Slack, AG-UI) post verbatim becomes a FIXED line,
never anything model- or registry-derived.

What the server vouches for is the artifact's identity: the title, the
reader link and the version numbers come from the registry, resolved for
the session's EFFECTIVE identity — :func:`lookup_principal`, through the
same ``content_principal`` the delivered content and the broker's tool calls
resolve for, so a scoped agent sees its intersection and
never the owner's whole authority — and gated by the predicate the write
route itself applies (``require_artifact_level("read")`` =
:func:`app.artifacts.access.effective_level`; NOT the public-link rule the
read surfaces open with, which would preview a call that then 404s). Never
from the model's arguments — the model can put any string there. An
artifact the session cannot open contributes NOTHING from the registry: no
title, no link, no head version, no size of the current version, no title
comparison; the comment text is still shown, because it is what the user
is deciding on.

One seam for both providers: the native runner (``app/chat/runner.py``,
tools named ``mcp__agnes__<tool>``) and the kai engine provider
(``app/chat/kai_engine_provider.py``, ``mcp__host__<tool>``) each put the
raw ``arguments`` on their ``approval_request`` frame — though today only
the kai engine can ask about these three tools: its ``/api/kai/mcp`` serves
the HTTP foundation surface, while the native runner's stdio ``agnes mcp``
server (``cli/mcp/server.py``) does not register ``artifact_comment``,
``artifact_comment_reply`` or ``artifact_update`` (a native-runner agent
reaches artifacts through the ``agnes artifact`` CLI in Bash, whose
approval is the plain Bash card). The native naming is handled so that
registering the tools there needs no change here — and
``ChatManager._pump_frames`` calls :func:`attach_artifact_preview` before the
fan-out, so the web card and the pending registry a reconnect replays carry
the same envelope. The raw ``arguments`` key is dropped there: the bounded
preview rides the wire, ``command`` keeps the (truncated) JSON, and a 200 KB
comment body is not sent three times. The AG-UI stream
(``app/api/agent_sse.py``) forwards a fixed field set and does not carry
``preview``; an ``agnes chat`` client sees the plain reason and the
truncated ``command`` only.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from src.artifacts.queries import MAX_SQL_CHARS, lock_choices_of

logger = logging.getLogger(__name__)

#: Header copy for a previewed write, replacing the engine's "This tool is
#: not marked read-only, so the engine asks before running it." — true, and
#: meaningless to the person the card is for.
ARTIFACT_APPROVAL_REASON = "Nothing is posted until you allow it."

#: The ONE bound the card owns: a version body (and the Markdown source
#: kept beside an HTML one) can be far larger than a card, so it is an
#: EXCERPT and the notice says exactly how many characters are not shown
#: and that they cannot be inspected on the card. Every other bound is the
#: server's own (:func:`preview_limits`), so a comment or reply the route
#: accepts is always shown whole.
PREVIEW_TEXT_MAX_CHARS = 20_000
#: A reply card names the thread it answers: its title, else the first
#: words of its body, cut with an ellipsis.
THREAD_LABEL_MAX_CHARS = 80
#: A version's live-data bundle on the card: at most this many queries are
#: listed (the rest counted), each SQL bounded at the bundle validator's own
#: limit. The raw ``command`` is truncated at 2 000 chars by both providers,
#: so after a long document body it holds none of this — the card must
#: carry it itself.
LIVE_DATA_MAX_QUERIES = 20
QUERY_SQL_MAX_CHARS = MAX_SQL_CHARS
#: The bound on the value of an argument the card has no rendering for
#: (shown generically) — the card's own, there is no route limit to mirror.
EXTRA_VALUE_MAX_CHARS = 500

_limits_cache: dict[str, dict[str, int]] = {}


def _field_max_length(model: Any, field: str) -> int:
    """A pydantic model field's ``max_length`` — the route's own bound."""
    for meta in model.model_fields[field].metadata:
        if hasattr(meta, "max_length"):
            return int(meta.max_length)
    raise LookupError(f"{model.__name__}.{field} has no max_length")


def preview_limits(kind: str) -> dict[str, int]:
    """The bounds the card cuts text at, per kind — each the SERVER'S OWN
    validation limit (imported, never a number of its own), so the card can
    neither cut what the run accepts nor promise what it refuses: a comment
    or reply is shown whole up to what its route accepts; a version body is
    the one excerpt (``PREVIEW_TEXT_MAX_CHARS``). Pinned to the constants
    by ``tests/test_chat_approval_preview.py``."""
    if kind not in _limits_cache:
        from app.api.artifact_comments import _MAX_BODY_CHARS, CommentCreate, ReplyCreate
        from app.api.artifacts import VersionSubmit
        from src.artifacts.selectors import MAX_CONTEXT_CHARS, MAX_QUOTE_CHARS
        from src.artifacts.summaries import MAX_KEYWORD_CHARS, MAX_KEYWORDS, MAX_SUMMARY_CHARS

        _limits_cache.update(
            {
                "comment": {
                    "body": _MAX_BODY_CHARS,
                    "title": _field_max_length(CommentCreate, "title"),
                    "quote": MAX_QUOTE_CHARS,
                    "context": MAX_CONTEXT_CHARS,
                },
                "reply": {"body": _field_max_length(ReplyCreate, "body")},
                "version": {
                    "body": PREVIEW_TEXT_MAX_CHARS,
                    "markdown_source": PREVIEW_TEXT_MAX_CHARS,
                    "title": _field_max_length(VersionSubmit, "title"),
                    "note": _field_max_length(VersionSubmit, "note"),
                    "summary": MAX_SUMMARY_CHARS,
                    "keywords": MAX_KEYWORDS,
                    "keyword": MAX_KEYWORD_CHARS,
                    "sql": MAX_SQL_CHARS,
                },
            }
        )
    return dict(_limits_cache[kind])


#: THE RULE that ends "field X is not on the card": for each previewed tool
#: the preview represents EVERY argument the tool accepts. These are the
#: arguments with a readable rendering of their own (a field of the preview
#: and a block or line in ``approval_preview.js``); ``GENERIC_ARGUMENTS``
#: are the ones deliberately shown as "Also sets <name>: <bounded value>".
#: The guard test introspects each tool's input schema and fails when a
#: parameter is in neither — a parameter added later must be placed before
#: it ships. At runtime anything outside both is STILL shown generically
#: (``extra``), so a newer server's argument is never silent.
PREVIEWED_ARGUMENTS: dict[str, frozenset[str]] = {
    "comment": frozenset({"artifact_id", "body", "quote", "version", "title", "prefix", "suffix"}),
    "reply": frozenset({"artifact_id", "thread_id", "body"}),
    "version": frozenset(
        {
            "artifact_id",
            "base_version",
            "html",
            "markdown",
            "markdown_source",
            "parts",
            "title",
            "note",
            "design_system",
            "clear_design_system",
            "content_system",
            "clear_content_system",
            "writing_style",
            "clear_writing_style",
            "queries",
            "actions",
            "summary",
            "keywords",
            "require_head",
        }
    ),
}
GENERIC_ARGUMENTS: dict[str, frozenset[str]] = {
    "comment": frozenset({"mentions", "page_id"}),
    "reply": frozenset({"mentions"}),
    "version": frozenset({"properties"}),
}

#: MCP server segments, per provider — pinned equal to the grants module's
#: constants by a test so the two cannot drift: the native runner spawns
#: the stdio ``agnes`` server, the kai engine registers the host as ``host``.
AGNES_MCP_SERVER = "agnes"
FOUNDATION_MCP_SERVER = "agnes-foundation"
ENGINE_MCP_SERVER = "host"

#: The ONLY tools that get a preview — exact names, no prefix stripping
#: beyond the server segment, no ``.`` (a proxied source's tool is
#: ``<source>.<tool>`` and a source slug can be anything).
_KINDS = {
    "artifact_comment": "comment",
    "artifact_comment_reply": "reply",
    "artifact_update": "version",
}


def bare_tool_name(tool: str | None, *, engine: bool = False) -> str | None:
    """The Agnes foundation tool an ``mcp__<server>__<tool>`` id names, or
    ``None``: another server's tool, a passthrough (``<source>.<tool>``) or a
    bare name (never an MCP tool) all read as "not ours"."""
    if not isinstance(tool, str) or not tool.startswith("mcp__"):
        return None
    parts = tool.split("__", 2)
    if len(parts) != 3:
        return None
    server, name = parts[1], parts[2]
    allowed = (ENGINE_MCP_SERVER,) if engine else (AGNES_MCP_SERVER, FOUNDATION_MCP_SERVER)
    if server not in allowed or "." in name or not name:
        return None
    return name


def _engine_name_is_ambiguous(name: str) -> bool:
    """On the engine every host tool is a flat ``mcp__host__<name>``, so a
    passthrough source exposing a tool with this exact name makes it mean
    two things — the same rule ``tool_approvals`` applies to grants:
    ambiguous matches NEITHER. A failing lookup is ambiguous too."""
    try:
        from app.chat import tool_approvals

        return any(t.get("exposed_name") == name for t in tool_approvals._passthrough_index())
    except Exception:
        logger.debug("artifact approval preview: passthrough index failed — no preview", exc_info=True)
        return True


def previewable_name(tool: str | None, *, engine: bool = False) -> bool:
    """Whether ``tool`` NAMES a previewed artifact tool — a pure name check,
    safe on the event loop. :func:`artifact_write_kind` adds the engine's
    passthrough-ambiguity rule, which reads the registry, so it belongs in
    the worker thread."""
    from app.chat.approval_actions import ACTIONS

    name = bare_tool_name(tool, engine=engine)
    return name is not None and (name in _KINDS or name in ACTIONS)


def artifact_write_kind(tool: str | None, *, engine: bool = False) -> str | None:
    """``comment`` / ``reply`` / ``version`` for the three previewed writes,
    ``action`` for every other artifact tool in
    :data:`app.chat.approval_actions.ACTIONS`, ``None`` for anything else
    (see the module docstring)."""
    from app.chat.approval_actions import ACTIONS

    name = bare_tool_name(tool, engine=engine)
    if name is None or (name not in _KINDS and name not in ACTIONS):
        return None
    if engine and _engine_name_is_ambiguous(name):
        return None
    return _KINDS.get(name, "action")


def _text(value: Any, limit: int) -> tuple[str | None, bool]:
    if not isinstance(value, str) or not value:
        return None, False
    if len(value) > limit:
        return value[:limit], True
    return value, False


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _resolve_artifact(ref: Any, user: Any) -> tuple[dict | None, str | None]:
    """``(artifact, level)`` for the ``artifact_id`` argument — an id, a
    share id or a reader link, exactly what the tools accept — IF the
    session may read it under the write route's own predicate; else
    ``(None, None)``. A row is returned only when readable, so nothing
    derived from it can leak, and every failure reads as "cannot open": the
    preview must never break the approval."""
    if user is None or not isinstance(ref, str) or not ref.strip():
        return None, None
    try:
        from app.artifacts import access
        from src.artifacts.refs import ArtifactRefError

        try:
            token = access.ref_token(ref, user)
        except ArtifactRefError:
            return None, None
        artifact = access.resolve_agent_artifact(token)
        if not artifact:
            return None, None
        # `effective_level`, not `agent_read_level`: the comment / version
        # routes gate with `require_artifact_level("read")`, which never
        # opens a public artifact by its share id the way the read surfaces
        # do — a card must not promise a write that the run then refuses.
        level = access.effective_level(user, artifact)
        if level is None:
            return None, None
        return artifact, level
    except Exception:
        logger.debug("artifact approval preview: resolution failed", exc_info=True)
        return None, None


def _load_thread(artifact: dict, user: Any, level: str | None, thread_id: str) -> dict | None:
    """The thread a reply answers, through the service's own visibility rule
    (``get_comment`` refuses a thread this principal may not see) — never a
    raw repository read. ``None`` on anything but a visible thread."""
    try:
        from app.api.artifacts import _actor
        from src.artifacts.service import service

        return service().get_comment(
            actor=_actor(user, level=level), artifact_id=str(artifact["id"]), thread_id=thread_id
        )
    except Exception:
        logger.debug("artifact approval preview: thread lookup failed", exc_info=True)
        return None


def _thread_label(thread: dict | None) -> str | None:
    if not thread:
        return None
    title = thread.get("title")
    if isinstance(title, str) and title.strip():
        text = " ".join(title.split())
    else:
        body = thread.get("body")
        if not isinstance(body, str) or not body.strip():
            return None
        text = " ".join(body.split())
    if len(text) > THREAD_LABEL_MAX_CHARS:
        return text[:THREAD_LABEL_MAX_CHARS].rstrip() + "…"
    return text


def _reader_url(artifact: dict) -> str | None:
    try:
        from app.instance_config import artifacts_config
        from src.artifacts.service import reader_urls_for

        return reader_urls_for(artifact, artifacts_config()).get("url") or None
    except Exception:
        logger.debug("artifact approval preview: reader url failed", exc_info=True)
        return None


def _base_version_refusals(artifact: dict | None, base_version: int | None) -> list[str]:
    if not artifact or base_version is None:
        return []
    from src.artifacts.errors import ArtifactError

    try:
        from src.artifacts.service import service

        service()._check_base_version(str(artifact["id"]), base_version)
    except ArtifactError as exc:
        return [_plain_refusal(exc.message)]
    except Exception:
        logger.debug("artifact approval preview: base version lookup failed", exc_info=True)
    return []


def _head_version_row(artifact_id: str, number: int | None) -> dict | None:
    """The CURRENT version's registry row — one lookup, shared by the size
    and the live-data comparison. ``None`` when there is none or it fails."""
    if number is None:
        return None
    try:
        from src.repositories import artifacts_repo

        row = artifacts_repo().get_version(artifact_id, number)
    except Exception:
        logger.debug("artifact approval preview: version lookup failed", exc_info=True)
        return None
    return row if isinstance(row, dict) else None


def _design_store() -> Any:
    try:
        from src.artifacts.service import service

        return service().store
    except Exception:
        logger.debug("artifact approval preview: object store unavailable", exc_info=True)
        return None


def _design_systems() -> Any:
    """The design-systems repository the write checks a reference against —
    the service's own; ``None`` (a failing lookup) skips the existence check
    and leaves it to the write."""
    try:
        from src.artifacts.service import service

        return service().design_systems
    except Exception:
        logger.debug("artifact approval preview: design systems repo unavailable", exc_info=True)
        return None


def _latest_version(artifact: dict | None) -> int | None:
    """The newest live-or-in-flight version number, through the service's
    OWN :meth:`_latest_version_number` — what the write checks
    ``require_head`` against (``next_version - 1`` would count deleted
    numbers). ``None`` when unknown, and then the rule is left to the write."""
    if not artifact:
        return None
    try:
        from src.artifacts.service import service

        value = service()._latest_version_number(str(artifact["id"]))
    except Exception:
        logger.debug("artifact approval preview: latest version lookup failed", exc_info=True)
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _change(built: Any, head_row: dict | None) -> dict | None:
    """What the write will store against what the head stores — the BUILT
    page's bytes and the retained source's, as :meth:`_write_version`
    records them (``html_bytes`` / ``source_bytes``), never a count over
    the raw arguments."""
    try:
        document, source_bytes, _name = built
        new_html = len(document.html.encode("utf-8"))
    except (AttributeError, TypeError, ValueError):
        return None
    return {
        "new_html_bytes": new_html,
        "new_source_bytes": len(source_bytes) if source_bytes is not None else None,
        "base_html_bytes": head_row.get("html_bytes")
        if head_row and isinstance(head_row.get("html_bytes"), int)
        else None,
        "base_source_bytes": (
            head_row.get("source_bytes") if head_row and isinstance(head_row.get("source_bytes"), int) else None
        ),
    }


UNLOCK_WARNING = (
    "Numbers of an earlier version disappear until the newest certified version has run, and stay hidden while the "
    "query is not certified or metric governance is off. Agnes cannot lock back to an earlier version."
)

#: The fields of a query that are published with it — every one
#: ``src.artifacts.queries._shape`` keeps. All of them are compared: a
#: version that changes only a row limit or a description changes what the
#: live-data reader serves, and must never read as "unchanged".
_METRIC_FIELDS = (
    "metric",
    "dimensions",
    "filters",
    "time_range",
    "grain",
    "reader_filters",
    "reader_time_range",
)
_QUERY_FIELDS = ("sql", "description", "max_rows", *_METRIC_FIELDS, "parameters")


def _bundle_queries(doc: Any, *, trusted: bool = False) -> tuple[list[dict] | None, list[dict]]:
    """``(queries, invalid)`` from a ``queries.json`` document or a submitted
    ``queries`` list — the queries EXACTLY as the bundle validator
    (``src.artifacts.queries._shape``) publishes them (``Query.as_dict()``:
    name, sql, description, max_rows), with no normalisation of the card's
    own, so a stored bundle and a submission compare in their published
    form; ``invalid`` is the validator's findings (``{name, error}``) for the
    entries it refuses — each a reason the write would be refused. ``(None,
    [])`` for an absent bundle or a document the validator cannot read."""
    from src.artifacts.queries import InvalidQueries, _shape

    if doc is None:
        return None, []
    try:
        manifest, findings = _shape(doc, collect=True, trusted=trusted)
    except InvalidQueries:
        return None, []
    invalid = [{"name": f.get("name"), "error": str(f.get("error"))} for f in findings]
    return [q.as_dict() for q in manifest.queries], invalid


def version_lock_facts(choices: dict[str, bool]) -> tuple[list[dict[str, str]], list[str]]:
    locked = [name for name, value in choices.items() if value]
    unlocked = [name for name, value in choices.items() if not value]
    facts = []
    if locked:
        facts.append({"label": "Keeps at its current certified version", "value": ", ".join(locked)})
    if unlocked:
        facts.append({"label": "Follows the newest certified version", "value": ", ".join(unlocked)})
    return facts, [UNLOCK_WARNING] if unlocked else []


def _query_change(before: dict, after: dict) -> dict | None:
    """What differs between the head's and the submitted query of one name,
    per field, or ``None`` when nothing does."""
    diff = {
        "name": after["name"],
        "sql": before["sql"] != after["sql"],
        "description": before["description"] != after["description"],
        "max_rows": (
            {"from": before.get("max_rows"), "to": after.get("max_rows")}
            if before.get("max_rows") != after.get("max_rows")
            else None
        ),
    }
    if any(before.get(k) != after.get(k) for k in _METRIC_FIELDS):
        diff["metric"] = True
    if before.get("parameters") != after.get("parameters"):
        diff["parameters"] = True
    changed = diff["sql"] or diff.get("metric") or diff["description"] or diff["max_rows"] or diff.get("parameters")
    return diff if changed else None


def _head_queries(row: dict | None) -> list[dict] | None:
    """The head's live-data bundle as ``[{name, sql}]``: ``[]`` when the
    version carries none, ``None`` when it cannot be known (no row, an
    object-store failure, unreadable JSON)."""
    if not row:
        return None
    key = row.get("queries_key")
    if not key:
        return []
    try:
        from src.artifacts.service import service

        data = service().store.get_bytes(key)
        if data is None:
            return None
        return _bundle_queries(json.loads(data.decode("utf-8", "replace")), trusted=True)[0]
    except Exception:
        logger.debug("artifact approval preview: head queries unreadable", exc_info=True)
        return None


def _live_data(
    new: list[dict] | None,
    invalid: list[dict],
    head_row: dict | None,
    readable: bool,
    inherited_from: int | None = None,
) -> dict | None:
    """What the version does to live data. A submitted ``queries`` list
    REPLACES the version's bundle, ``[]`` removes it, and an omitted (or
    ``null``) one keeps the base version's bundle (#3020; the caller passes
    that carried bundle as ``new`` with ``inherited_from``).
    Compared by name against the head's bundle when it can be read, and a
    query of the same name over every published field (``_QUERY_FIELDS``),
    with what changed said per query;
    otherwise ``comparable`` is false and the client asks for a look rather
    than guessing. ``None`` when there is nothing to say: no queries either
    side, or an unreadable artifact and no queries submitted (the registry
    contributes nothing for it)."""
    current = _head_queries(head_row) if readable else None
    if new is None and current == []:
        return None
    if new is None and not readable:
        return None
    comparable = current is not None
    new_map = {q["name"]: q for q in (new or [])}
    out: dict[str, Any] = {
        "submitted": len(new or []),
        "current": len(current) if current is not None else None,
        "comparable": comparable,
        "added": [],
        "removed": [],
        "changed": [],
        "queries": [],
        "queries_omitted": max(0, len(new or []) - LIVE_DATA_MAX_QUERIES),
        "invalid": invalid,
        # The version was submitted WITHOUT `queries`: the bundle shown is
        # the base version's, carried forward by the write.
        "inherited_from": inherited_from,
    }
    if comparable:
        cur_map = {q["name"]: q for q in current or []}
        out["added"] = sorted(n for n in new_map if n not in cur_map)
        out["removed"] = sorted(n for n in cur_map if n not in new_map)
        changes = (_query_change(cur_map[n], new_map[n]) for n in sorted(new_map) if n in cur_map)
        out["changed"] = [c for c in changes if c is not None]
    for q in (new or [])[:LIVE_DATA_MAX_QUERIES]:
        sql, cut = _text(q["sql"], QUERY_SQL_MAX_CHARS)
        out["queries"].append(
            {
                "name": q["name"],
                "sql": sql or "",
                "sql_truncated": cut,
                "max_rows": q.get("max_rows"),
                "description": q["description"],
                **({"metric": q["metric"]} if q.get("metric") else {}),
            }
        )
    return out


def _actions_preview(value: Any) -> list[dict] | None:
    if not isinstance(value, list):
        return None
    out: list[dict] = []
    for item in value[:8]:
        if not isinstance(item, dict):
            continue
        task, cut = _text(item.get("task"), 400)
        out.append(
            {
                "id": str(item.get("id") or ""),
                "label": str(item.get("label") or ""),
                "agent_id": str(item.get("agent_id") or ""),
                "task": task or "",
                "task_truncated": cut,
                "inputs": {
                    str(alias): str(query)
                    for alias, query in (item.get("inputs") if isinstance(item.get("inputs"), dict) else {}).items()
                },
            }
        )
    return out


def _keywords(value: Any, limit: int) -> tuple[list[str], int]:
    """The keyword list as the route would normalise it — strings, stripped,
    non-empty — capped at the route's own count for the card; the rest
    counted."""
    if not isinstance(value, list):
        return [], 0
    words = [w.strip() for w in value if isinstance(w, str) and w.strip()]
    return words[:limit], max(0, len(words) - limit)


def _extra_arguments(args: dict, kind: str) -> list[dict]:
    """Every argument the card has no rendering of its own for, as
    ``{name, value, truncated}`` — a string as is, anything else as JSON —
    bounded. Nothing a tool call carries is ever silent on the card."""
    out = []
    for name in sorted(args):
        if name in PREVIEWED_ARGUMENTS[kind] or args[name] is None:
            continue
        value = args[name]
        if not isinstance(value, str):
            try:
                value = json.dumps(value, default=str)
            except (TypeError, ValueError):
                value = str(value)
        text, cut = _text(value, EXTRA_VALUE_MAX_CHARS)
        out.append({"name": str(name), "value": text or "", "truncated": cut})
    return out


_FIELD_LABELS = {"title": "the title", "note": "the note", "summary": "the summary"}


def _model_refusals(model: Any, payload: dict, body_label: str) -> list[str]:
    """Plain reasons the route's own pydantic request model would refuse
    ``payload`` with — the SAME model the route validates with, run at
    preview time — or ``[]``."""
    from pydantic import ValidationError

    try:
        model.model_validate(payload)
    except ValidationError as exc:
        out = []
        for error in exc.errors():
            field = str(error["loc"][0]) if error.get("loc") else "the request"
            label = body_label if field == "body" else _FIELD_LABELS.get(field, field)
            if error["type"] == "string_too_long":
                out.append(f"{label} is longer than {error['ctx']['max_length']} characters")
            elif error["type"] == "missing":
                out.append(f"{field} is missing")
            else:
                out.append(f"{field}: {error['msg']}")
        return out
    return []


_TOO_LONG_RE = re.compile(r"^(comment|reply) body is too long \(\d+ characters, maximum is (\d+)\)$")


def _plain_refusal(message: str) -> str:
    """The service's own message, with its few technical ones (the selector
    parser's, the body validator's) put in the words the card uses."""
    from src.artifacts.selectors import MAX_CONTEXT_CHARS, MAX_QUOTE_CHARS

    if ("selector.prefix" in message or "selector.suffix" in message) and "too long" in message:
        return f"the text around the quote is longer than {MAX_CONTEXT_CHARS} characters"
    if "selector.exact" in message and "too long" in message:
        return f"the quoted passage is longer than {MAX_QUOTE_CHARS} characters"
    if "selector.exact" in message and "empty" in message:
        return "the quoted passage is empty"
    if message in ("comment body must not be empty", "reply body must not be empty"):
        return f"the {message.split()[0]} is empty"
    m = _TOO_LONG_RE.match(message)
    if m:
        what = "a passage comment" if m.group(1) == "comment" else "the reply"
        return f"{what} is longer than {m.group(2)} characters"
    return message


def _service_dry_run(check: Any, **kwargs: Any) -> tuple[Any, list[str]]:
    """Run one of the service's side-effect-free dry runs
    (``ArtifactsService.validate_*_input`` — the SAME checks the write path
    runs first) → ``(normalised result, [])``, or ``(None, refusals)`` in
    plain words. A bundle validation lists every refused query; a failure
    that is not a refusal (the catalog could not be read) is said as
    "could not be checked", never swallowed."""
    from src.artifacts.errors import ArtifactError
    from src.artifacts.queries import InvalidQueries

    try:
        return check(**kwargs), []
    except InvalidQueries as exc:
        if exc.findings:
            return None, [f"live-data query {f.get('name') or '?'}: {f.get('error')}" for f in exc.findings]
        return None, [exc.message]
    except ArtifactError as exc:
        return None, [_plain_refusal(exc.message)]
    except Exception:
        logger.debug("artifact approval preview: dry run failed", exc_info=True)
        return None, ["the write could not be checked against the catalog — review it before allowing"]


def _service_refusals(check: Any, **kwargs: Any) -> list[str]:
    return _service_dry_run(check, **kwargs)[1]


def _comment_refusals(payload: dict) -> list[str]:
    """Why ``POST …/comments`` would refuse this effective payload, in plain
    words: the route's request model first (as the route does), then — only
    when that passes, as on the write path — the service's own dry run
    (:meth:`ArtifactsService.validate_comment_input`: the passage body cap
    and selector, a document comment's UTF-8 byte cap, NUL rule and title)."""
    return _comment_dry_run(payload)[1]


def _comment_dry_run(payload: dict) -> tuple[dict | None, list[str]]:
    """``(normalised input as the write stores it, refusals)``."""
    from app.api.artifact_comments import CommentCreate
    from src.artifacts.service import ArtifactsService

    out = _model_refusals(CommentCreate, payload, "the comment")
    if out:
        return None, list(dict.fromkeys(out))
    checked, out = _service_dry_run(
        ArtifactsService.validate_comment_input,
        body=payload.get("body"),
        selector=payload.get("selector"),
        version_number=payload.get("version"),
        title=payload.get("title"),
    )
    return (checked if isinstance(checked, dict) else None), list(dict.fromkeys(out))


def _reply_refusals(body: Any) -> list[str]:
    from app.api.artifact_comments import ReplyCreate
    from src.artifacts.service import ArtifactsService

    out = _model_refusals(ReplyCreate, {"body": body if isinstance(body, str) else ""}, "the reply")
    if not out:
        out = _service_refusals(ArtifactsService.validate_reply_input, body=body)
    return list(dict.fromkeys(out))


def _version_dry_run(
    payload: dict,
    *,
    remote_allowed: bool,
    latest_version: int | None,
    viewer: str | None = None,
    artifact_id: str | None = None,
) -> tuple[dict | None, list[str]]:
    """``(normalised input as the write stores it, refusals)`` for ``POST
    …/versions``: the route's request model first, then the service's own
    dry run (:meth:`ArtifactsService.validate_version_input`: title, note,
    the content's shape, the summary / keyword normalisers and the FULL
    live-data bundle validation)."""
    from app.api.artifacts import VersionSubmit
    from src.artifacts import asset_refs
    from src.artifacts.service import ArtifactsService, RefChange

    out = _model_refusals(VersionSubmit, payload, "the version")
    if out:
        return None, list(dict.fromkeys(out))
    content = {k: payload[k] for k in ("html", "markdown", "markdown_source") if k in payload}
    checked, out = _service_dry_run(
        ArtifactsService.validate_version_input,
        title=payload.get("title"),
        note=payload.get("note"),
        summary=payload.get("summary"),
        keywords=payload.get("keywords"),
        properties=payload.get("properties"),
        content=content,
        queries=payload.get("queries"),
        actions=payload.get("actions"),
        remote_allowed=remote_allowed,
        require_head=payload.get("require_head") is True,
        base_version=_int(payload.get("base_version")),
        latest_version=latest_version,
        design_system_ref=RefChange.from_request(set(payload), "design_system", payload.get("design_system")),
        design_systems=_design_systems(),
        design_store=_design_store(),
        content_system_ref=payload.get("content_system"),
        content_system_viewer=viewer,
        writing_style_ref=payload.get("writing_style"),
        media=asset_refs.media_lookup(artifact_id),
        artifact_id=artifact_id,
    )
    return (checked if isinstance(checked, dict) else None), list(dict.fromkeys(out))


def _composed_payload(parts: dict, title: str | None, artifact: dict | None) -> tuple[dict, list[str]]:
    from src.artifacts import composed as model
    from src.artifacts.composed_publish import ComposedArtifacts, require_enabled
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import service

    try:
        require_enabled()
        composed = ComposedArtifacts(service())
        effective = title or (artifact or {}).get("title") or "Untitled artifact"
        built = composed.build(composed.canonical(model.parse_parts(parts)), str(effective))
    except ArtifactError as exc:
        return {}, [_plain_refusal(exc.message)]
    except Exception:
        logger.debug("artifact approval preview: composed parts failed", exc_info=True)
        return {}, ["the parts could not be checked — review them before allowing"]
    return {"html": built.html, "markdown_source": built.markdown}, []


def _inherited_bundle(base_row: dict | None) -> tuple[list[dict] | None, list[str]]:
    """The bundle a version published WITHOUT ``queries`` carries — its base
    version's, through the service's own :meth:`_inherited_queries` (the
    write's rule, including its refusals for a bundle that is missing or
    unreadable) — as ``(queries as published, refusals)``; ``(None, [])``
    when the base has none or is unknown."""
    from src.artifacts.errors import ArtifactError
    from src.artifacts.queries import Manifest
    from src.artifacts.service import service

    if not base_row or not base_row.get("queries_key"):
        return None, []
    try:
        manifest = service()._inherited_queries(base_row)
    except ArtifactError as exc:
        return None, [_plain_refusal(exc.message)]
    except Exception:
        logger.debug("artifact approval preview: inherited bundle failed", exc_info=True)
        return None, ["the base version's live-data bundle could not be checked — review it before allowing"]
    if not isinstance(manifest, Manifest):
        return None, []
    return [q.as_dict() for q in manifest.queries], []


def _design_system(
    args: dict, artifact: dict | None, base_row: dict | None, *, base_read: bool = True, merged: Any = None
) -> tuple[dict | None, list[str]]:
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import ArtifactsService, RefChange

    try:
        change = merged or RefChange.from_tool_args(args.get("design_system"), args.get("clear_design_system") is True)
    except ValueError as exc:
        return None, [str(exc)]
    base = str(base_row["design_system_ref"]) if base_row and base_row.get("design_system_ref") else None
    current = artifact.get("design_system_ref") if artifact else None
    current = str(current) if current else None
    refusals: list[str] = []
    verified = True
    if (
        change.kind == "clear"
        or change.kind == "replace"
        and not (isinstance(change.value, str) and change.value.strip())
    ):
        new = None
    elif change.kind == "omitted" and not base_read:
        new, verified = None, False
    else:
        repo = _design_systems() if (change.kind == "replace" or base) else None
        verified = repo is not None or (change.kind == "omitted" and base is None)
        fallback = change.value.strip() if change.kind == "replace" else base
        try:
            new, _state = ArtifactsService.resolve_design_system_ref(change, base_row, repo)
        except ArtifactError as exc:
            new = fallback
            if change.kind == "omitted":
                refusals.append(_plain_refusal(exc.message))
        except Exception:
            logger.debug("artifact approval preview: design system check failed", exc_info=True)
            new, verified = fallback, False
    if new is None and current is None and base is None:
        return None, refusals
    view = {
        "change": "cleared" if change.kind == "clear" else ("replaced" if change.kind == "replace" else "inherited"),
        "new": new,
        "base": base,
        "current": current,
        "changed": (new != current) if artifact else None,
        "verified": verified,
    }
    return view, refusals


def _content_system(
    args: dict,
    artifact: dict | None,
    base_row: dict | None,
    viewer: str | None,
    *,
    base_read: bool = True,
    field: str = "content_system",
) -> tuple[dict | None, list[str]]:
    from src.artifacts.errors import ArtifactError
    from src.artifacts.service import ArtifactsService, RefChange

    resolver = (
        ArtifactsService.resolve_writing_style_ref
        if field == "writing_style"
        else ArtifactsService.resolve_content_system_ref
    )
    try:
        change = RefChange.from_tool_args(args.get(field), args.get(f"clear_{field}") is True, field)
    except ValueError as exc:
        return None, [str(exc)]
    ref_column = f"{field}_ref"
    base = str(base_row[ref_column]) if base_row and base_row.get(ref_column) else None
    current = artifact.get(ref_column) if artifact else None
    current = str(current) if current else None
    refusals: list[str] = []
    verified = True
    if change.kind == "clear":
        new = None
    elif change.kind == "omitted" and not base_read:
        new, verified = None, False
    else:
        fallback = str(change.value).strip() if change.kind == "replace" else base
        try:
            new, _digest = resolver(change, base_row, viewer)
        except ArtifactError as exc:
            new = fallback
            refusals.append(_plain_refusal(exc.message))
        except Exception:
            logger.debug("artifact approval preview: content system check failed", exc_info=True)
            new, verified = fallback, False
    if new is None and current is None and base is None:
        return None, refusals
    view = {
        "change": "cleared" if change.kind == "clear" else ("replaced" if change.kind == "replace" else "inherited"),
        "new": new,
        "base": base,
        "current": current,
        "changed": (new != current) if artifact else None,
        "verified": verified,
    }
    return view, refusals


def build_artifact_preview(tool: str | None, arguments: dict | None, user: Any, *, engine: bool = False) -> dict | None:
    """The ``preview`` object for one previewed artifact write, or ``None``
    when the tool is not one. Pure over its inputs except for the registry
    lookups above, each of which fails to "not readable" / "unknown"."""
    kind = artifact_write_kind(tool, engine=engine)
    if kind is None:
        return None
    if kind == "action":
        from app.chat.approval_actions import build_action_preview

        return build_action_preview(bare_tool_name(tool, engine=engine) or "", arguments, user)
    args = arguments if isinstance(arguments, dict) else {}
    artifact, level = _resolve_artifact(args.get("artifact_id"), user)
    readable = artifact is not None
    head = _int(artifact.get("head_version")) if artifact else None
    preview: dict[str, Any] = {
        "kind": kind,
        "tool": bare_tool_name(tool, engine=engine),
        "readable": readable,
        "artifact_title": str(artifact["title"]) if artifact and artifact.get("title") else None,
        "artifact_url": _reader_url(artifact) if artifact else None,
        "version": None,
        "new_version": None,
        "base_version": None,
        "base_stale": None,
        "head_pinned": (artifact.get("head_mode") == "pinned") if artifact else None,
        "thread_id": None,
        "thread_label": None,
        "title": None,
        "title_truncated": False,
        "title_changed": None,
        "body": None,
        "body_truncated": False,
        "body_total_chars": None,
        "body_format": None,
        "quote": None,
        "quote_truncated": False,
        "quote_prefix": None,
        "quote_prefix_truncated": False,
        "quote_suffix": None,
        "quote_suffix_truncated": False,
        "note": None,
        "note_truncated": False,
        "markdown_source_provided": False,
        "markdown_source_same_as_page": False,
        "markdown_source": None,
        "markdown_source_truncated": False,
        "markdown_source_total_chars": None,
        "summary": None,
        "summary_truncated": False,
        "keywords": [],
        "keywords_omitted": 0,
        "change": None,
        "live_data": None,
        "design_system": None,
        "content_system": None,
        "writing_style": None,
        "require_head": False,
        "extra": _extra_arguments(args, kind),
        # Arguments the TOOL drops before the write (the card previews the
        # effective payload, built by the tool's own builder): said, never
        # shown as published.
        "ignored": [],
        # Plain reasons the write would be REFUSED, from the server's own
        # validators run on the effective payload at preview time — so the
        # card never presents cut input as complete and lets the run fail
        # after the approval.
        "refusals": [],
    }
    limits = preview_limits(kind)
    if kind == "comment":
        # The EFFECTIVE payload, from the tool's own builder: without a
        # quote the prefix/suffix context is not sent at all.
        from app.api.mcp.foundation_tools import _artifact_comment_payload

        def _str_arg(name: str, default: str = "") -> str:
            value = args.get(name)
            return value if isinstance(value, str) else default

        payload = _artifact_comment_payload(
            body=_str_arg("body"),
            quote=args.get("quote") if isinstance(args.get("quote"), str) else None,
            version=args.get("version"),
            title=args.get("title"),
            prefix=_str_arg("prefix"),
            suffix=_str_arg("suffix"),
        )
        wanted = _int(payload.get("version"))
        preview["version"] = wanted if wanted is not None else head
        # The card shows the NORMALISED input as the write stores it (the
        # service's dry run: a whitespace-collapsed title, the selector as
        # stored); raw input only when the write would be refused.
        checked, preview["refusals"] = _comment_dry_run(payload)
        shown = checked if checked is not None else payload
        preview["title"], preview["title_truncated"] = _text(shown.get("title"), limits["title"])
        preview["body"], preview["body_truncated"] = _text(shown.get("body"), limits["body"])
        preview["body_total_chars"] = len(shown["body"]) if preview["body"] else None
        preview["body_format"] = "markdown" if preview["body"] else None
        selector = shown.get("selector") or {}
        preview["quote"], preview["quote_truncated"] = _text(selector.get("exact"), limits["quote"])
        preview["quote_prefix"], preview["quote_prefix_truncated"] = _text(selector.get("prefix"), limits["context"])
        preview["quote_suffix"], preview["quote_suffix_truncated"] = _text(selector.get("suffix"), limits["context"])
        if not selector:
            for name in ("prefix", "suffix"):
                if isinstance(args.get(name), str) and args[name]:
                    preview["ignored"].append({"name": name, "reason": "no quote to anchor to"})
        elif isinstance(args.get("title"), str) and args["title"].strip():
            # The write stores no title on a passage comment (`create_comment`).
            preview["ignored"].append({"name": "title", "reason": "a passage comment has no title"})
    elif kind == "reply":
        preview["version"] = head
        preview["thread_id"], _ = _text(args.get("thread_id"), EXTRA_VALUE_MAX_CHARS)
        if artifact and preview["thread_id"]:
            preview["thread_label"] = _thread_label(_load_thread(artifact, user, level, preview["thread_id"]))
        preview["body"], preview["body_truncated"] = _text(args.get("body"), limits["body"])
        preview["body_total_chars"] = len(args["body"]) if preview["body"] else None
        preview["body_format"] = "markdown" if preview["body"] else None
        preview["refusals"] = _reply_refusals(args.get("body"))
    elif kind == "version":
        # The numbers are the ARTIFACT's: the service publishes
        # `next_version` and only checks `base_version` is servable, so
        # head 5 + base_version 3 publishes v6, not v4. The model's base is
        # shown apart and flagged when it is not the head.
        preview["version"] = head
        preview["new_version"] = _int(artifact.get("next_version")) if artifact else None
        preview["base_version"] = _int(args.get("base_version"))
        if preview["base_version"] is not None and head is not None:
            preview["base_stale"] = preview["base_version"] != head
        preview["note"], preview["note_truncated"] = _text(args.get("note"), limits["note"])
        # Preview what is PUBLISHED — the EFFECTIVE payload from the tool's
        # own builder, which sends `markdown_source` only beside `html`: for
        # a Markdown update the retained source is the body itself and the
        # argument is dropped, so the card says "ignored" rather than
        # promising an export that never publishes. `html` is the page
        # readers get; its `markdown_source` is what the Markdown export
        # returns verbatim, shown as its own bounded block. HTML is flagged
        # so the client shows it as text, never rendered.
        from app.api.mcp.foundation_tools import _artifact_content_payload

        def _str(name: str) -> str | None:
            value = args.get(name)
            return value if isinstance(value, str) else None

        payload = _artifact_content_payload(_str("html"), _str("markdown"), _str("markdown_source"))
        composed_refusals: list[str] = []
        if isinstance(args.get("parts"), dict):
            payload, composed_refusals = _composed_payload(args["parts"], _str("title"), artifact)
        content = None
        fmt = None
        if payload.get("html"):
            content, fmt = payload["html"], "html"
        elif payload.get("markdown"):
            content, fmt = payload["markdown"], "markdown"
        # The service retains ANY non-blank source beside HTML as the
        # Markdown export — equal to the page or not — so the block is shown
        # whenever the effective payload carries one; equality only changes
        # the label.
        source = payload.get("markdown_source")
        if isinstance(source, str) and source.strip():
            preview["markdown_source_provided"] = True
            preview["markdown_source_same_as_page"] = source == content
            preview["markdown_source"], preview["markdown_source_truncated"] = _text(source, limits["markdown_source"])
            preview["markdown_source_total_chars"] = len(source)
        if _str("markdown_source") is not None and "markdown_source" not in payload:
            preview["ignored"].append({"name": "markdown_source", "reason": "not used for a Markdown version"})
        # The whole body the tool sends, run through the route's request
        # model and the service's own dry run (title, note, content shape,
        # the summary / keyword normalisers, the FULL live-data bundle
        # validation). What passes is shown NORMALISED, as the write stores
        # it; raw input is shown only when the write would be refused.
        from app.api.mcp.foundation_tools import _artifact_summary_payload

        full = dict(payload)
        for key in (
            "base_version",
            "title",
            "note",
            "design_system",
            "content_system",
            "writing_style",
            "queries",
            "actions",
        ):
            if args.get(key) is not None:
                full[key] = args[key]
        if args.get("clear_design_system") is True:
            full["design_system"] = None
        if args.get("clear_content_system") is True:
            full["content_system"] = None
        if args.get("clear_writing_style") is True:
            full["writing_style"] = None
        _artifact_summary_payload(full, args.get("summary"), args.get("keywords"), args.get("properties"))
        preview["require_head"] = args.get("require_head") is not False
        full["require_head"] = preview["require_head"]
        # `require_head` is checked against the service's own newest
        # live-or-in-flight number (deleted numbers do not count); the write
        # re-checks inside its transaction.
        base_refusals = _base_version_refusals(artifact, preview["base_version"])
        checked, preview["refusals"] = _version_dry_run(
            full,
            remote_allowed=bool(artifact.get("remote_allowed")) if artifact else False,
            latest_version=_latest_version(artifact) if preview["require_head"] and not base_refusals else None,
            viewer=_viewer(user),
            artifact_id=str(artifact["id"]) if artifact else None,
        )
        preview["refusals"] = list(dict.fromkeys(base_refusals + composed_refusals + preview["refusals"]))
        head_row = _head_version_row(str(artifact["id"]), head) if artifact else None
        explicit_title = args.get("title") if isinstance(args.get("title"), str) and args["title"].strip() else None
        if checked is not None:
            # The title as the BUILDER stores it on the version (`_clean`),
            # and whether the artifact is renamed by the write's own rule
            # (`rename_to = title.strip()`) — compared only against a title
            # the session may read; otherwise unknown, never a verdict.
            document, _source, _name = checked["built"]
            if explicit_title is not None:
                preview["title"], preview["title_truncated"] = _text(document.title, limits["title"])
                if artifact and artifact.get("title"):
                    preview["title_changed"] = explicit_title.strip() != str(artifact["title"])
            preview["change"] = _change(checked["built"], head_row)
            preview["summary"], preview["summary_truncated"] = _text(checked["summary"], limits["summary"])
            preview["keywords"], preview["keywords_omitted"] = _keywords(checked["keywords"], limits["keywords"])
            manifest = checked["queries"]
            submitted = [q.as_dict() for q in manifest.queries] if manifest is not None else None
            invalid: list[dict] = []
        else:
            preview["summary"], preview["summary_truncated"] = _text(args.get("summary"), limits["summary"])
            preview["keywords"], preview["keywords_omitted"] = _keywords(args.get("keywords"), limits["keywords"])
            submitted, invalid = _bundle_queries(args.get("queries"))
            # Refused: the raw title is shown (with the refusal), no verdict.
            preview["title"], preview["title_truncated"] = _text(explicit_title, limits["title"])
        preview["body"], preview["body_truncated"] = _text(content, limits["body"])
        preview["body_total_chars"] = len(content) if preview["body"] else None
        preview["body_format"] = fmt if preview["body"] else None
        # Live data and the design system are published with the version
        # too, and the raw `command` (cut at 2 000 chars) hides them after a
        # long body: said here, by name, or flagged as unverifiable.
        # `queries` omitted: the write carries the BASE version's bundle
        # forward (#3020) — shown, from the same service rule, so the card
        # never says "no live data" about a version that keeps it.
        inherited_from = None
        base_number = preview["base_version"] if preview["base_version"] is not None else head
        base_row = None
        if artifact:
            base_row = head_row if base_number == head else _head_version_row(str(artifact["id"]), base_number)
        if checked is not None and submitted is None and artifact:
            inherited, inherited_refusals = _inherited_bundle(base_row)
            if inherited is not None:
                submitted, inherited_from = inherited, base_number
            preview["refusals"] = list(dict.fromkeys(preview["refusals"] + inherited_refusals))
        preview["live_data"] = _live_data(submitted, invalid, head_row, readable, inherited_from)
        lock_facts, lock_warnings = version_lock_facts(lock_choices_of(args.get("queries")))
        if lock_facts:
            preview["facts"], preview["warnings"] = lock_facts, lock_warnings
        preview["actions"] = _actions_preview(args.get("actions"))
        preview["design_system"], design_refusals = _design_system(
            args,
            artifact,
            base_row,
            base_read=base_row is not None or base_number is None,
            merged=checked["design_change"] if isinstance(checked, dict) else None,
        )
        preview["refusals"] = list(dict.fromkeys(preview["refusals"] + design_refusals))
        preview["content_system"], content_refusals = _content_system(
            args, artifact, base_row, _viewer(user), base_read=base_row is not None or base_number is None
        )
        preview["refusals"] = list(dict.fromkeys(preview["refusals"] + content_refusals))
        preview["writing_style"], style_refusals = _content_system(
            args,
            artifact,
            base_row,
            _viewer(user),
            base_read=base_row is not None or base_number is None,
            field="writing_style",
        )
        preview["refusals"] = list(dict.fromkeys(preview["refusals"] + style_refusals))
    return preview


def _viewer(user: Any) -> str | None:
    from src.artifacts.service import ArtifactsService

    return ArtifactsService.content_system_viewer(user)


def arguments_of(frame: dict) -> dict | None:
    """The raw arguments: the provider's ``arguments`` key, else the
    ``command`` when it is the engine provider's JSON (a frame replayed by
    an older provider)."""
    arguments = frame.get("arguments")
    if isinstance(arguments, dict):
        return arguments
    command = frame.get("command")
    if isinstance(command, str) and command.lstrip().startswith("{"):
        try:
            parsed = json.loads(command)
        except ValueError:
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def lookup_principal(session: Any, user_email: str | None) -> Any:
    """The identity the preview resolves the artifact for: the session's
    EFFECTIVE principal — the owner row for a solo session, a restricted
    ``AgentPrincipal`` for a
    narrowing agent session — through the same resolver the delivered
    content and the broker's tool calls use
    (:func:`app.chat.session_identity.content_principal`), so a card can
    never name an artifact the call itself would be refused on. ``None``
    (no owner row, an unresolvable identity, a failing lookup) reads as
    "cannot open" downstream."""
    if not user_email:
        return None
    try:
        from app.chat.session_identity import content_principal
        from src.repositories import users_repo

        owner = users_repo().get_by_email(user_email)
        if owner is None:
            return None
        return content_principal(session, dict(owner))
    except Exception:
        logger.debug("artifact approval preview: principal lookup failed", exc_info=True)
        return None


def attach_artifact_preview(frame: dict, user: Any, *, engine: bool = False) -> None:
    """Stamp ``frame["preview"]`` (and the plain reason) on an
    ``approval_request`` for a previewed artifact write; drop the raw
    ``arguments`` either way. Mutates in place; any other tool keeps its
    reason and its visible ``command``. ``engine`` selects the kai engine's
    tool naming."""
    from app.chat.approval_actions import ACTION_APPROVAL_REASON, mask_secret_arguments

    arguments = arguments_of(frame)
    frame.pop("arguments", None)
    mask_secret_arguments(frame, bare_tool_name(frame.get("tool"), engine=engine))
    preview = build_artifact_preview(frame.get("tool"), arguments, user, engine=engine)
    if preview is None:
        return
    frame["preview"] = preview
    frame["reason"] = ACTION_APPROVAL_REASON if preview["kind"] == "action" else ARTIFACT_APPROVAL_REASON


__all__ = [
    "AGNES_MCP_SERVER",
    "ARTIFACT_APPROVAL_REASON",
    "ENGINE_MCP_SERVER",
    "EXTRA_VALUE_MAX_CHARS",
    "GENERIC_ARGUMENTS",
    "LIVE_DATA_MAX_QUERIES",
    "PREVIEWED_ARGUMENTS",
    "PREVIEW_TEXT_MAX_CHARS",
    "QUERY_SQL_MAX_CHARS",
    "THREAD_LABEL_MAX_CHARS",
    "arguments_of",
    "artifact_write_kind",
    "attach_artifact_preview",
    "bare_tool_name",
    "build_artifact_preview",
    "lookup_principal",
    "preview_limits",
    "previewable_name",
]
