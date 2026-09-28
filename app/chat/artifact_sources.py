"""Artifact sources derived from what a turn actually ran (#2983).

`app/chat/sources.py` judges what an answer CLAIMS against the record of the
turn's tool calls. An artifact needs the opposite direction too: the
`artifact_read` / `artifact_query` calls an answer was built from ARE its
sources, whether or not the model wrote them into the ```sources block — and
in practice it did not, so an answer visibly built from a dashboard sat under
"Sources — none declared" while naming the dashboard by its opaque id.

So this module reads the turn's persisted ``parts`` (the same record the
verdict is judged on, see ``app/chat/message_parts.py``) for the artifact
tools that SUCCEEDED, and turns them into two things:

- **per-answer sources** (:func:`attach_artifact_sources`): a claim of kind
  ``artifact`` — title, reader link, the version read, and for live data the
  query's name and its "data as of" time — appended to the same `sources`
  dict the chips are drawn from, on the live frame and on reload alike;
- **per-conversation roles** (:func:`conversation_artifacts`): one row per
  artifact the conversation touched, with what happened to it — the
  session's own subject (``discussed``), read, commented, a new version —
  so a reader can see that the agent commented on a SECOND artifact even
  though the header only ever named the first.

Three rules, each a real failure mode:

- **The tool call is the record, never the model's text.** A ref reaches
  this module from a tool's ARGUMENTS, and a use counts only when the call
  answered without error. A failed read is not a source; a read the model
  merely talked about is not one either.
- **Resolved for the caller, under the agent read rule.** Every ref goes
  through :func:`resolve_artifact` — ``resolve_agent_artifact`` +
  ``agent_read_level``, the same fail-closed check the read routes, the
  "Discussing" line and the companion binding apply — so a transcript
  reader who cannot open an artifact never learns its title from a chip.
- **The title is author data.** It is carried verbatim and rendered as text
  (``textContent``) by every consumer; it never enters a prompt and never
  becomes HTML. ``url`` is server-built from the share id, never from
  anything the model wrote.

Derived, never stored — exactly like the verdict it rides with.
"""

from __future__ import annotations

import json
import logging
import shlex
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

#: The conversation-level roles, in the order a row lists them. Writes come
#: first because they are what a reader most needs to know happened; the
#: session's own subject is named before its reads.
ROLE_NEW_VERSION = "new version"
ROLE_COMMENTED = "commented"
ROLE_DISCUSSED = "discussed"
ROLE_READ = "read"
_ROLE_ORDER = (ROLE_DISCUSSED, ROLE_NEW_VERSION, ROLE_COMMENTED, ROLE_READ)
_WRITE_ROLES = frozenset({ROLE_NEW_VERSION, ROLE_COMMENTED})

#: MCP tool (bare name, any ``mcp__<server>__`` prefix stripped) -> role.
#: Read tools are the agent read surface plus the metadata read that names
#: an artifact; the two comment tools and the publish tool are the writes a
#: chat can make. Everything else on the artifact surface (share, settings,
#: list, tags, watches…) is neither a source nor something a reader of the
#: transcript is told about here.
_TOOL_ROLES: dict[str, str] = {
    "artifact_read": ROLE_READ,
    "artifact_query": ROLE_READ,
    "artifact_get": ROLE_READ,
    "artifact_data": ROLE_READ,
    "artifact_comment": ROLE_COMMENTED,
    "artifact_comment_reply": ROLE_COMMENTED,
    "artifact_update": ROLE_NEW_VERSION,
}

#: ``agnes artifact <subcommand>`` -> role, for the docker runtime, where the
#: agent reaches the same surface through the CLI in a ``Bash`` call.
_CLI_ROLES: dict[str, str] = {
    "read": ROLE_READ,
    "query": ROLE_READ,
    "show": ROLE_READ,
    "data": ROLE_READ,
    "comment": ROLE_COMMENTED,
    "update": ROLE_NEW_VERSION,
}

_MCP_PREFIX = "mcp__"


@dataclass(frozen=True)
class ArtifactUse:
    """One successful artifact tool call, as the tool's arguments named it."""

    #: The artifact as the agent addressed it — internal id, share id, or the
    #: token of a reader link. Resolved later, for the caller.
    ref: str
    role: str
    #: ``artifact_query`` only: the query read, and when its rows were computed.
    query: str | None = None
    refreshed_at: str | None = None
    #: The version read (``artifact_read``), or the version PUBLISHED
    #: (``artifact_update``'s ``number``).
    version: int | None = None
    #: ``artifact_comment`` / ``artifact_comment_reply``: the created row's id.
    comment_id: str | None = None


def _bare_tool_name(tool: str) -> str:
    """``mcp__agnes__artifact_read`` -> ``artifact_read``; a bare name as is."""
    if tool.startswith(_MCP_PREFIX):
        rest = tool[len(_MCP_PREFIX) :]
        _server, sep, name = rest.partition("__")
        return name if sep else rest
    return tool


def _result_json(result: Any) -> dict[str, Any]:
    """The tool's result as a dict, when it is one (or serialises one).

    The native runner joins the MCP server's content blocks into one text —
    the JSON the tool returned — and the kai engine forwards the output as
    a string or JSON-dumps it. Anything that is not an object answers `{}`:
    the fields read out of it are all optional.
    """
    if isinstance(result, dict):
        return result
    if isinstance(result, str):
        text = result.strip()
        if text.startswith("{"):
            try:
                parsed = json.loads(text)
            except ValueError:
                return {}
            return parsed if isinstance(parsed, dict) else {}
    return {}


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _uses_from_mcp(name: str, args: dict[str, Any], result: Any) -> list[ArtifactUse]:
    role = _TOOL_ROLES.get(name)
    ref = _str_or_none(args.get("artifact_id"))
    if role is None or ref is None:
        return []
    body = _result_json(result)
    if name == "artifact_query":
        # A query that answered 200 with ``error`` set failed (or was
        # refused); the artifact was still read, the query yields nothing.
        if body.get("error"):
            return [ArtifactUse(ref=ref, role=role)]
        query = _str_or_none(args.get("name")) or _str_or_none(body.get("name"))
        return [ArtifactUse(ref=ref, role=role, query=query, refreshed_at=_str_or_none(body.get("refreshed_at")))]
    if name == "artifact_read":
        version = _int_or_none(args.get("version"))
        if version is None:
            version = _int_or_none(body.get("version"))
        return [ArtifactUse(ref=ref, role=role, version=version)]
    if name == "artifact_update":
        return [ArtifactUse(ref=ref, role=role, version=_int_or_none(body.get("number")))]
    if name in ("artifact_comment", "artifact_comment_reply"):
        return [ArtifactUse(ref=ref, role=role, comment_id=_str_or_none(body.get("id")))]
    return [ArtifactUse(ref=ref, role=role)]


def _cli_invocations(command: str) -> list[list[str]]:
    """Every ``agnes artifact …`` invocation in one shell command line, as
    its argv after ``agnes artifact``. Shell operators are tokens to
    ``shlex``, which is enough to split ``cd x && agnes artifact read y``;
    a line ``shlex`` cannot parse (an unmatched quote) yields nothing."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return []
    out: list[list[str]] = []
    i = 0
    while i < len(tokens) - 1:
        if tokens[i].rsplit("/", 1)[-1] == "agnes" and tokens[i + 1] == "artifact":
            argv: list[str] = []
            j = i + 2
            while j < len(tokens) and tokens[j] not in ("&&", "||", "|", ";"):
                argv.append(tokens[j])
                j += 1
            out.append(argv)
            i = j
        else:
            i += 1
    return out


def _option_value(argv: list[str], name: str) -> str | None:
    for k, tok in enumerate(argv):
        if tok == name and k + 1 < len(argv):
            return argv[k + 1]
        if tok.startswith(name + "="):
            return tok[len(name) + 1 :]
    return None


def _uses_from_cli(command: str, result: Any) -> list[ArtifactUse]:
    out: list[ArtifactUse] = []
    for argv in _cli_invocations(command):
        if not argv:
            continue
        sub = argv[0]
        role = _CLI_ROLES.get(sub)
        positionals = [t for t in argv[1:] if not t.startswith("-")]
        # An option's value is a positional to the split above; drop the one
        # that follows a value-taking option so `--version 2` does not read
        # as an artifact ref. Only the options these subcommands take.
        for opt in (
            "--version",
            "--offset",
            "--limit",
            "--body",
            "--thread",
            "--quote",
            "--title",
            "--note",
            "--base-version",
            "--file",
            "--markdown",
            "--html",
        ):
            val = _option_value(argv, opt)
            if val is not None and val in positionals:
                positionals.remove(val)
        if role is None or not positionals:
            continue
        ref = positionals[0]
        if sub == "read":
            out.append(ArtifactUse(ref=ref, role=role, version=_int_or_none(_option_value(argv, "--version"))))
        elif sub == "query":
            body = _result_json(result)
            if body.get("error"):
                out.append(ArtifactUse(ref=ref, role=role))
                continue
            query = positionals[1] if len(positionals) > 1 else None
            out.append(
                ArtifactUse(ref=ref, role=role, query=query, refreshed_at=_str_or_none(body.get("refreshed_at")))
            )
        elif sub == "update":
            out.append(ArtifactUse(ref=ref, role=role, version=_int_or_none(_result_json(result).get("number"))))
        elif sub == "comment":
            out.append(ArtifactUse(ref=ref, role=role, comment_id=_str_or_none(_result_json(result).get("id"))))
        else:
            out.append(ArtifactUse(ref=ref, role=role))
    return out


def artifact_uses(parts: Any) -> list[ArtifactUse]:
    """Every successful artifact tool call in one turn's ``parts``, in order.

    A part counts only in state ``output-available`` (a result arrived and
    the tool did not report an error): a call still running, one that
    failed, or one the approval gate denied is not a use. Pure — no
    database, no access check; that is :func:`resolve_artifact`'s job.
    """
    if not isinstance(parts, list):
        return []
    out: list[ArtifactUse] = []
    for part in parts:
        if not isinstance(part, dict) or part.get("type") != "tool":
            continue
        if part.get("state") != "output-available" or part.get("is_error"):
            continue
        tool = part.get("tool")
        if not isinstance(tool, str) or not tool:
            continue
        args = part.get("args") if isinstance(part.get("args"), dict) else {}
        result = part.get("result")
        if tool == "Bash":
            command = args.get("command")
            if isinstance(command, str) and "artifact" in command:
                out.extend(_uses_from_cli(command, result))
            continue
        out.extend(_uses_from_mcp(_bare_tool_name(tool), args, result))
    return out


def has_artifact_uses(parts: Any) -> bool:
    """Whether :func:`artifact_uses` would find anything — the guard both
    call sites use before paying for a repository lookup. Cheaper than the
    full walk only in the common case (no tool parts at all); exact either
    way."""
    return bool(artifact_uses(parts))


# ---------------------------------------------------------------------------
# resolution — for the caller, under the agent read rule
# ---------------------------------------------------------------------------

Resolver = Callable[[str, Any], dict[str, Any] | None]


def resolve_artifact(ref: str, user: Any) -> dict[str, Any] | None:
    """``{artifact_id, share_id, title, url, review_url, head_version}`` for
    the artifact ``ref`` names, if ``user`` may read it — else ``None``.

    The same rule the agent read routes, the discuss context and the
    "Discussing" line apply (``resolve_agent_artifact`` + ``agent_read_level``
    + ``at_least(level, "read")``): a grant holder, or — by the CURRENT share
    id only — a signed-in reader of a public link. Cosmetic, so it never
    raises: an unreachable repository answers ``None`` and the answer simply
    shows no artifact chip. ``url``/``review_url`` are ``None`` without a
    configured reader host (``reader_urls_for``'s own rule).
    """
    if not ref:
        return None
    try:
        from app.artifacts.access import agent_read_level, at_least, resolve_agent_artifact

        pub = resolve_agent_artifact(ref)
        if pub is None or not at_least(agent_read_level(user, pub, ref), "read"):
            return None
        from app.instance_config import artifacts_config
        from src.artifacts.service import reader_urls_for

        urls = reader_urls_for(pub, artifacts_config())
        return {
            "artifact_id": str(pub.get("id") or ""),
            "share_id": _str_or_none(pub.get("share_id")),
            "title": str(pub.get("title") or ""),
            "url": urls.get("url"),
            "review_url": urls.get("review_url"),
            "head_version": _int_or_none(pub.get("head_version")),
        }
    except Exception:
        logger.warning("chat: could not resolve artifact %r for the caller", ref, exc_info=True)
        return None


class _Resolved:
    """One resolution per distinct ref per call — a turn pages the same
    artifact several times, and a conversation reads it on every turn."""

    def __init__(self, user: Any, resolver: Resolver) -> None:
        self._user = user
        self._resolver = resolver
        self._cache: dict[str, dict[str, Any] | None] = {}

    def __call__(self, ref: str) -> dict[str, Any] | None:
        if ref not in self._cache:
            self._cache[ref] = self._resolver(ref, self._user)
        return self._cache[ref]


# ---------------------------------------------------------------------------
# per-answer sources
# ---------------------------------------------------------------------------


def _artifact_claim(res: dict[str, Any], *, version: int | None, query: str | None, refreshed_at: str | None) -> dict:
    return {
        "kind": "artifact",
        "ref": res["artifact_id"],
        "verified": True,
        "title": res["title"],
        "url": res["url"],
        "share_id": res["share_id"],
        "version": version,
        "query": query,
        "refreshed_at": refreshed_at,
    }


def attach_artifact_sources(
    sources: dict[str, Any], parts: Any, user: Any, *, resolver: Resolver | None = None
) -> dict[str, Any]:
    """Append the artifacts this turn READ to a serialized verdict's claims.

    One claim per artifact (``query: None``, carrying the version read), then
    one per live-data query read on it (``query``, ``refreshed_at``). Every
    derived claim is ``verified: True`` by construction — the tool call is
    the evidence. A ``artifact:`` line the MODEL declared that names a
    derived artifact (by id, share id or title) is dropped in favour of the
    derived claim, which says strictly more; one naming something nothing
    read stays, with whatever verdict `verify()` gave it.

    Writes (a comment, a new version) are not sources; they are reported by
    :func:`conversation_artifacts`. Mutates and returns ``sources`` in
    place; a no-op when the turn made no artifact read, so the common turn
    costs nothing.
    """
    reads = [u for u in artifact_uses(parts) if u.role == ROLE_READ]
    if not reads:
        return sources
    resolve = _Resolved(user, resolver or resolve_artifact)
    by_artifact: dict[str, dict[str, Any]] = {}
    versions: dict[str, int | None] = {}
    queries: dict[str, dict[str, str | None]] = {}
    for use in reads:
        res = resolve(use.ref)
        if res is None or not res.get("artifact_id"):
            continue
        aid = res["artifact_id"]
        by_artifact.setdefault(aid, res)
        if use.version is not None and (versions.get(aid) is None or use.version > versions[aid]):
            versions[aid] = use.version
        else:
            versions.setdefault(aid, None)
        if use.query:
            queries.setdefault(aid, {}).setdefault(use.query, use.refreshed_at)
    if not by_artifact:
        return sources

    derived: list[dict] = []
    for aid, res in by_artifact.items():
        version = versions.get(aid)
        derived.append(_artifact_claim(res, version=version, query=None, refreshed_at=None))
        for name, refreshed_at in queries.get(aid, {}).items():
            derived.append(_artifact_claim(res, version=version, query=name, refreshed_at=refreshed_at))

    names: set[str] = set()
    for res in by_artifact.values():
        for key in ("artifact_id", "share_id", "title"):
            value = res.get(key)
            if isinstance(value, str) and value:
                names.add(value.strip().lower())
    kept = [
        c
        for c in (sources.get("claims") or [])
        if not (c.get("kind") == "artifact" and str(c.get("ref") or "").strip().lower() in names)
    ]
    sources["claims"] = kept + derived
    return sources


# ---------------------------------------------------------------------------
# per-conversation roles
# ---------------------------------------------------------------------------


def conversation_artifacts(
    parts_by_turn: Iterable[Any],
    user: Any,
    *,
    subject_ref: str | None = None,
    resolver: Resolver | None = None,
) -> list[dict[str, Any]]:
    """One row per artifact the conversation touched, writes first.

    ``parts_by_turn`` is every assistant message's ``parts`` (``None`` for a
    turn with none), oldest first. ``subject_ref`` is the session's own
    subject (an ``artifact-discuss`` / ``artifact-companion`` row's
    ``profile_subject_id``), listed as ``discussed`` even before any turn
    reads it. Each row: ``{artifact_id, share_id, title, url, version,
    roles, new_version, comment_url}`` — ``version`` is the latest version
    touched (a published number outranks a read one), ``new_version`` the
    number published (or ``None``), ``comment_url`` the reader host's
    review page once the conversation commented (there is no per-comment
    deep link on the reader host). Rows that made a write rank above rows
    that were only read or discussed; ties keep first-touch order.
    ``resolver`` defaults to :func:`resolve_artifact`, looked up at call
    time so a test can substitute the module attribute.
    """
    resolve = _Resolved(user, resolver or resolve_artifact)
    rows: dict[str, dict[str, Any]] = {}
    order: list[str] = []

    def row_for(ref: str) -> dict[str, Any] | None:
        res = resolve(ref)
        if res is None or not res.get("artifact_id"):
            return None
        aid = res["artifact_id"]
        if aid not in rows:
            rows[aid] = {
                "artifact_id": aid,
                "share_id": res["share_id"],
                "title": res["title"],
                "url": res["url"],
                "version": None,
                "_roles": set(),
                "new_version": None,
                "comment_url": None,
                "_review_url": res.get("review_url"),
                "_head": res.get("head_version"),
            }
            order.append(aid)
        return rows[aid]

    if subject_ref:
        row = row_for(subject_ref)
        if row is not None:
            row["_roles"].add(ROLE_DISCUSSED)

    for parts in parts_by_turn:
        for use in artifact_uses(parts):
            row = row_for(use.ref)
            if row is None:
                continue
            row["_roles"].add(use.role)
            if use.role == ROLE_NEW_VERSION and use.version is not None:
                row["new_version"] = use.version
                row["version"] = use.version
            elif use.version is not None and (row["version"] is None or use.version > row["version"]):
                if row["new_version"] is None:
                    row["version"] = use.version
            if use.role == ROLE_COMMENTED and row["_review_url"]:
                row["comment_url"] = row["_review_url"]

    out: list[dict[str, Any]] = []
    for aid in order:
        row = rows[aid]
        roles = [r for r in _ROLE_ORDER if r in row["_roles"]]
        if row["version"] is None:
            row["version"] = row["_head"]
        out.append(
            {
                "artifact_id": row["artifact_id"],
                "share_id": row["share_id"],
                "title": row["title"],
                "url": row["url"],
                "version": row["version"],
                "roles": roles,
                "new_version": row["new_version"],
                "comment_url": row["comment_url"],
            }
        )
    out.sort(key=lambda r: 0 if _WRITE_ROLES & set(r["roles"]) else 1)
    return out


__all__ = [
    "ROLE_COMMENTED",
    "ROLE_DISCUSSED",
    "ROLE_NEW_VERSION",
    "ROLE_READ",
    "ArtifactUse",
    "artifact_uses",
    "attach_artifact_sources",
    "conversation_artifacts",
    "has_artifact_uses",
    "resolve_artifact",
]
