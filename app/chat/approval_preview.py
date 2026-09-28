"""A readable ``preview`` for an approval card gating an artifact write.

Ask Agnes in Artifacts (#2983): when the chat agent wants to post a comment
or publish a version, the approval card used to show a non-technical reader
a dark block of raw JSON. The card now leads with one plain sentence — "Agnes
wants to post a comment on *Infra cost review* (version 3)" — followed by
the comment text rendered, and keeps the raw arguments behind a "Technical
details" disclosure. The ARGUMENTS stay the truth of what will run; this
module only derives labels from them plus what the server can vouch for.

What the server vouches for is the artifact's identity: the title and the
reader link come from the registry, resolved AS THE SESSION'S USER through
the same access module every agent read surface uses
(:func:`app.artifacts.access.resolve_agent_artifact` +
:func:`app.artifacts.access.agent_read_level`), never from the model's
arguments — the model can put any string there. An artifact the user cannot
open gets no title and no link ("an artifact you cannot open"); the comment
text is still shown, because it is what the user is deciding on.

One seam for both providers: the native runner (``app/chat/runner.py``) and
the kai engine provider (``app/chat/kai_engine_provider.py``) each put the
raw ``arguments`` on their ``approval_request`` frame, and
``ChatManager._pump_frames`` calls :func:`attach_artifact_preview` before the
fan-out, so the web card, a reconnect's replay and every other sink see one
envelope. The raw ``arguments`` key is dropped there: the bounded preview
rides the wire, ``command`` keeps the (truncated) JSON, and a 200 KB comment
body is not sent three times.
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

#: Header copy for an artifact write, replacing the engine's "This tool is
#: not marked read-only, so the engine asks before running it." — true, and
#: meaningless to the person the card is for.
ARTIFACT_APPROVAL_REASON = "Nothing is posted until you allow it."

#: Bound on the comment / version text carried by the preview. The full
#: arguments still run; the card says when it shows less than all of it.
PREVIEW_TEXT_MAX_CHARS = 20_000
_TITLE_MAX_CHARS = 200
_QUOTE_MAX_CHARS = 1_000
_NOTE_MAX_CHARS = 500

#: The Agnes MCP server's name inside a ``mcp__<server>__<tool>`` id — the
#: one whose ``artifact_*`` tools name an artifact of THIS instance.
_AGNES_MCP_SERVER = "agnes"

_KINDS = {
    "artifact_comment": "comment",
    "artifact_comment_reply": "reply",
    "artifact_update": "version",
}


def bare_tool_name(tool: str | None) -> str | None:
    """``mcp__agnes__artifact_comment`` → ``artifact_comment``; a bare name
    unchanged; a tool of ANOTHER MCP server → ``None`` (its ``artifact_*``
    is not ours to resolve)."""
    if not isinstance(tool, str) or not tool:
        return None
    if tool.startswith("mcp__"):
        parts = tool.split("__", 2)
        if len(parts) != 3 or parts[1] != _AGNES_MCP_SERVER:
            return None
        return parts[2]
    return tool


def artifact_write_kind(tool: str | None) -> str | None:
    """``comment`` / ``reply`` / ``version`` / ``other`` for an Agnes
    ``artifact_*`` tool, ``None`` for anything else."""
    bare = bare_tool_name(tool)
    if not bare or not bare.startswith("artifact_"):
        return None
    return _KINDS.get(bare, "other")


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


def _resolve_artifact(ref: Any, user: Any) -> tuple[dict | None, bool]:
    """``(artifact, readable)`` for the ``artifact_id`` argument — an id, a
    share id or a reader link, exactly what the tools accept. Every failure
    reads as "cannot open": the preview must never break the approval."""
    if user is None or not isinstance(ref, str) or not ref.strip():
        return None, False
    try:
        from app.artifacts import access
        from src.artifacts.refs import ArtifactRefError, parse_artifact_ref

        try:
            _kind, token = parse_artifact_ref(ref)
        except ArtifactRefError:
            return None, False
        artifact = access.resolve_agent_artifact(token)
        if not artifact:
            return None, False
        level = access.agent_read_level(user, artifact, token)
        return artifact, level is not None
    except Exception:
        logger.debug("artifact approval preview: resolution failed", exc_info=True)
        return None, False


def _reader_url(artifact: dict) -> str | None:
    try:
        from app.instance_config import artifacts_config
        from src.artifacts.service import reader_urls_for

        return reader_urls_for(artifact, artifacts_config()).get("url") or None
    except Exception:
        logger.debug("artifact approval preview: reader url failed", exc_info=True)
        return None


def _base_bytes(artifact_id: str, number: int | None, fmt: str | None) -> int | None:
    """The base version's size in the same representation the new content
    arrives in — the cheapest honest "what changes" the server can give
    without reading the object store."""
    if number is None:
        return None
    try:
        from src.repositories import artifacts_repo

        row = artifacts_repo().get_version(artifact_id, number)
    except Exception:
        logger.debug("artifact approval preview: base version lookup failed", exc_info=True)
        return None
    if not row:
        return None
    key = "html_bytes" if fmt == "html" else "source_bytes"
    value = row.get(key)
    return value if isinstance(value, int) else None


def build_artifact_preview(tool: str | None, arguments: dict | None, user: Any) -> dict | None:
    """The ``preview`` object for one ``artifact_*`` approval, or ``None``
    when the tool is not one. Pure over its inputs except for the registry
    lookups above, each of which fails to "not readable" / "unknown"."""
    kind = artifact_write_kind(tool)
    if kind is None:
        return None
    args = arguments if isinstance(arguments, dict) else {}
    ref = args.get("artifact_id")
    artifact, readable = _resolve_artifact(ref, user)
    head = _int(artifact.get("head_version")) if artifact else None
    preview: dict[str, Any] = {
        "kind": kind,
        "tool": bare_tool_name(tool),
        "readable": readable,
        "artifact_title": (str(artifact["title"]) if readable and artifact and artifact.get("title") else None),
        "artifact_url": _reader_url(artifact) if readable and artifact else None,
        "version": None,
        "new_version": None,
        "thread_id": None,
        "title": None,
        "title_changed": None,
        "body": None,
        "body_truncated": False,
        "body_format": None,
        "quote": None,
        "note": None,
        "change": None,
    }
    if kind == "comment":
        preview["version"] = _int(args.get("version")) if _int(args.get("version")) is not None else head
        preview["title"], _ = _text(args.get("title"), _TITLE_MAX_CHARS)
        preview["body"], preview["body_truncated"] = _text(args.get("body"), PREVIEW_TEXT_MAX_CHARS)
        preview["body_format"] = "markdown" if preview["body"] else None
        preview["quote"], _ = _text(args.get("quote"), _QUOTE_MAX_CHARS)
    elif kind == "reply":
        preview["version"] = head
        preview["thread_id"], _ = _text(args.get("thread_id"), _TITLE_MAX_CHARS)
        preview["body"], preview["body_truncated"] = _text(args.get("body"), PREVIEW_TEXT_MAX_CHARS)
        preview["body_format"] = "markdown" if preview["body"] else None
    elif kind == "version":
        base = _int(args.get("base_version"))
        preview["version"] = base if base is not None else head
        preview["new_version"] = preview["version"] + 1 if preview["version"] is not None else None
        preview["note"], _ = _text(args.get("note"), _NOTE_MAX_CHARS)
        preview["title"], _ = _text(args.get("title"), _TITLE_MAX_CHARS)
        current_title = str(artifact.get("title")) if artifact and artifact.get("title") else None
        preview["title_changed"] = bool(preview["title"]) and preview["title"] != current_title
        # Prefer the representation a person can read; HTML only when it is
        # all there is, and then flagged so the client shows it as text.
        content = None
        fmt = None
        for key, key_fmt in (("markdown", "markdown"), ("markdown_source", "markdown"), ("html", "html")):
            if isinstance(args.get(key), str) and args[key]:
                content, fmt = args[key], key_fmt
                break
        preview["body"], preview["body_truncated"] = _text(content, PREVIEW_TEXT_MAX_CHARS)
        preview["body_format"] = fmt if preview["body"] else None
        if content is not None:
            preview["change"] = {
                "new_chars": len(content),
                "new_lines": content.count("\n") + 1,
                "base_bytes": _base_bytes(str(artifact["id"]), preview["version"], fmt) if artifact else None,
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


def lookup_user(user_email: str | None) -> dict | None:
    """The session owner's user row, or ``None`` — the preview then treats
    every artifact as unreadable rather than guessing."""
    if not user_email:
        return None
    try:
        from src.repositories import users_repo

        return users_repo().get_by_email(user_email)
    except Exception:
        logger.debug("artifact approval preview: user lookup failed", exc_info=True)
        return None


def attach_artifact_preview(frame: dict, user: Any) -> None:
    """Stamp ``frame["preview"]`` (and the plain reason) on an
    ``approval_request`` for an artifact tool; drop the raw ``arguments``
    either way. Mutates in place; a non-artifact tool is left as it was."""
    arguments = _arguments_of(frame)
    frame.pop("arguments", None)
    preview = build_artifact_preview(frame.get("tool"), arguments, user)
    if preview is None:
        return
    frame["preview"] = preview
    frame["reason"] = ARTIFACT_APPROVAL_REASON


__all__ = [
    "ARTIFACT_APPROVAL_REASON",
    "PREVIEW_TEXT_MAX_CHARS",
    "artifact_write_kind",
    "attach_artifact_preview",
    "bare_tool_name",
    "build_artifact_preview",
    "lookup_user",
]
