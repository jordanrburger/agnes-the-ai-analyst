"""A readable ``preview`` for an approval card gating an artifact write.

Ask Agnes in Artifacts (#2983): when the chat agent wants to post a comment
or publish a version, the approval card used to show a non-technical reader
a dark block of raw JSON. The card now leads with one plain sentence — "Agnes
wants to post a comment on *Infra cost review* (version 5)" — followed by
the comment text rendered, and keeps the raw arguments behind a "Technical
details" disclosure. The ARGUMENTS stay the truth of what will run; this
module only derives labels from them plus what the server can vouch for.

Exactly three tools get a preview — ``artifact_comment``,
``artifact_comment_reply``, ``artifact_update`` — the writes whose whole
decision is "is this text right". Every other ``artifact_*`` call (share,
unshare, password, rotate link, trash, purge, delete a version, settings)
keeps the engine's own reason and its visible arguments: the recipients,
the level and the confirm flags ARE the decision there, and the push sinks
(Slack, AG-UI) post the reason verbatim.

What the server vouches for is the artifact's identity: the title, the
reader link and the version numbers come from the registry, resolved for
the session's EFFECTIVE identity — :func:`lookup_principal`, through the
same ``content_principal`` the delivered content and the broker's tool calls
resolve for, so a co-session or a scoped agent sees its intersection and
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
raw ``arguments`` on their ``approval_request`` frame, and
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
from typing import Any

logger = logging.getLogger(__name__)

#: Header copy for a previewed write, replacing the engine's "This tool is
#: not marked read-only, so the engine asks before running it." — true, and
#: meaningless to the person the card is for.
ARTIFACT_APPROVAL_REASON = "Nothing is posted until you allow it."

#: Bound on the comment / version text carried by the preview. The full
#: arguments still run; the card says how much it does not show.
PREVIEW_TEXT_MAX_CHARS = 20_000
#: The INPUT limits of the routes being previewed (``VersionSubmit.title``
#: 500, ``CommentCreate.title`` 200, a selector's ``exact`` 2 000, a version
#: ``note`` 500): anything longer is refused by the run, so nothing a run
#: would accept is cut here — and a cut is reported, never silent.
_TITLE_MAX_CHARS = 500
_QUOTE_MAX_CHARS = 2_000
_NOTE_MAX_CHARS = 500
#: A reply card names the thread it answers: its title, else the first
#: words of its body, cut with an ellipsis.
THREAD_LABEL_MAX_CHARS = 80

#: MCP server segments, per provider — pinned equal to the grants module's
#: constants by a test so the two cannot drift: the native runner spawns
#: the stdio ``agnes`` server, the kai engine registers the host as ``host``.
AGNES_MCP_SERVER = "agnes"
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
    if server != (ENGINE_MCP_SERVER if engine else AGNES_MCP_SERVER) or "." in name or not name:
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


def artifact_write_kind(tool: str | None, *, engine: bool = False) -> str | None:
    """``comment`` / ``reply`` / ``version`` for exactly the three previewed
    tools, ``None`` for anything else (see the module docstring)."""
    name = bare_tool_name(tool, engine=engine)
    if name is None or name not in _KINDS:
        return None
    if engine and _engine_name_is_ambiguous(name):
        return None
    return _KINDS[name]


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
        from src.artifacts.refs import ArtifactRefError, parse_artifact_ref

        try:
            _kind, token = parse_artifact_ref(ref)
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


def _version_bytes(artifact_id: str, number: int | None, fmt: str | None) -> int | None:
    """The CURRENT version's size in the same representation the new content
    arrives in — the cheapest honest "what changes" the server can give
    without reading the object store."""
    if number is None:
        return None
    try:
        from src.repositories import artifacts_repo

        row = artifacts_repo().get_version(artifact_id, number)
    except Exception:
        logger.debug("artifact approval preview: version lookup failed", exc_info=True)
        return None
    if not row:
        return None
    key = "html_bytes" if fmt == "html" else "source_bytes"
    value = row.get(key)
    return value if isinstance(value, int) else None


def build_artifact_preview(tool: str | None, arguments: dict | None, user: Any, *, engine: bool = False) -> dict | None:
    """The ``preview`` object for one previewed artifact write, or ``None``
    when the tool is not one. Pure over its inputs except for the registry
    lookups above, each of which fails to "not readable" / "unknown"."""
    kind = artifact_write_kind(tool, engine=engine)
    if kind is None:
        return None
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
        "note": None,
        "markdown_source_provided": False,
        "change": None,
    }
    if kind == "comment":
        wanted = _int(args.get("version"))
        preview["version"] = wanted if wanted is not None else head
        preview["title"], preview["title_truncated"] = _text(args.get("title"), _TITLE_MAX_CHARS)
        preview["body"], preview["body_truncated"] = _text(args.get("body"), PREVIEW_TEXT_MAX_CHARS)
        preview["body_total_chars"] = len(args["body"]) if preview["body"] else None
        preview["body_format"] = "markdown" if preview["body"] else None
        preview["quote"], preview["quote_truncated"] = _text(args.get("quote"), _QUOTE_MAX_CHARS)
    elif kind == "reply":
        preview["version"] = head
        preview["thread_id"], _ = _text(args.get("thread_id"), _TITLE_MAX_CHARS)
        if artifact and preview["thread_id"]:
            preview["thread_label"] = _thread_label(_load_thread(artifact, user, level, preview["thread_id"]))
        preview["body"], preview["body_truncated"] = _text(args.get("body"), PREVIEW_TEXT_MAX_CHARS)
        preview["body_total_chars"] = len(args["body"]) if preview["body"] else None
        preview["body_format"] = "markdown" if preview["body"] else None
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
        preview["note"], _ = _text(args.get("note"), _NOTE_MAX_CHARS)
        preview["title"], preview["title_truncated"] = _text(args.get("title"), _TITLE_MAX_CHARS)
        # Compared only against a title the session may read AND only when a
        # new title is given; otherwise "unknown" (None), never a verdict
        # computed from a private title.
        if preview["title"] and artifact and artifact.get("title"):
            preview["title_changed"] = preview["title"] != str(artifact["title"])
        # Preview what is PUBLISHED. `html` is the page readers get (its
        # `markdown_source`, when sent, is kept alongside as source and is
        # said so); `markdown` alone is rendered by the service. HTML is
        # flagged so the client shows it as text, never rendered.
        content = None
        fmt = None
        if isinstance(args.get("html"), str) and args["html"]:
            content, fmt = args["html"], "html"
            preview["markdown_source_provided"] = isinstance(args.get("markdown_source"), str) and bool(
                args["markdown_source"]
            )
        elif isinstance(args.get("markdown"), str) and args["markdown"]:
            content, fmt = args["markdown"], "markdown"
        preview["body"], preview["body_truncated"] = _text(content, PREVIEW_TEXT_MAX_CHARS)
        preview["body_total_chars"] = len(content) if preview["body"] else None
        preview["body_format"] = fmt if preview["body"] else None
        if content is not None:
            preview["change"] = {
                "new_chars": len(content),
                "new_lines": content.count("\n") + 1,
                "base_bytes": _version_bytes(str(artifact["id"]), head, fmt) if artifact else None,
            }
    return preview


def _arguments_of(frame: dict) -> dict | None:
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
    ``SessionPrincipal`` / ``AgentPrincipal`` for a co-session or a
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
    arguments = _arguments_of(frame)
    frame.pop("arguments", None)
    preview = build_artifact_preview(frame.get("tool"), arguments, user, engine=engine)
    if preview is None:
        return
    frame["preview"] = preview
    frame["reason"] = ARTIFACT_APPROVAL_REASON


__all__ = [
    "AGNES_MCP_SERVER",
    "ARTIFACT_APPROVAL_REASON",
    "ENGINE_MCP_SERVER",
    "PREVIEW_TEXT_MAX_CHARS",
    "THREAD_LABEL_MAX_CHARS",
    "artifact_write_kind",
    "attach_artifact_preview",
    "bare_tool_name",
    "build_artifact_preview",
    "lookup_principal",
]
