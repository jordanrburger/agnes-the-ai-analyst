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
import re
import shlex
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from app.chat.tool_approvals import AGNES_MCP_SERVER, KAI_HOST_MCP_SERVER

logger = logging.getLogger(__name__)


@contextmanager
def derivation_guard(chat_id: Any, what: str, *, sources: dict[str, Any] | None = None) -> Iterator[None]:
    """Fail-soft envelope for every call site of this module's derivation.

    A parsing bug here must cost a chip, never a conversation (review on
    #3017: an ``agnes artifact`` with an empty argv could have raised out of
    the history load and stopped a live answer before delivery). Any
    ``Exception`` raised inside is one warning naming the session and the
    step, with the traceback for the operator, and the caller keeps whatever
    default it set before entering. ``BaseException`` (a cancellation, a
    shutdown) is not touched.

    ``sources`` is the verdict being filtered: on a failure its
    model-declared ``artifact`` claims are DROPPED (:func:`drop_artifact_claims`),
    because a declared claim is only ever delivered after the reader-scoped
    resolution — a failure must not let the model's own ids through raw.
    """
    try:
        yield
    except Exception:
        logger.warning(
            "artifact sources: %s failed for session %s — no artifact sources this time", what, chat_id, exc_info=True
        )
        if sources is not None:
            drop_artifact_claims(sources)


def drop_artifact_claims(sources: dict[str, Any]) -> dict[str, Any]:
    """Remove every ``artifact`` claim from a serialized verdict, in place.

    The fail-closed shape of a verdict: a model-written ``artifact:`` line
    is never broadcast as the model wrote it — it reaches a reader only
    through :func:`attach_artifact_sources`, resolved for that reader — so
    when that step cannot run (no resolvable identity, a failure) the
    claims go, not out.
    """
    claims = sources.get("claims")
    if isinstance(claims, list):
        sources["claims"] = [c for c in claims if not (isinstance(c, dict) and c.get("kind") == "artifact")]
    return sources


def declares_artifacts(sources: dict[str, Any] | None) -> bool:
    """Whether a serialized verdict carries a model-declared ``artifact`` claim."""
    if not sources:
        return False
    claims = sources.get("claims")
    return isinstance(claims, list) and any(isinstance(c, dict) and c.get("kind") == "artifact" for c in claims)


#: The conversation-level roles, in the order a row lists them. Writes come
#: first because they are what a reader most needs to know happened; the
#: session's own subject is named before its reads.
ROLE_NEW_VERSION = "new version"
ROLE_COMMENTED = "commented"
ROLE_DISCUSSED = "discussed"
ROLE_READ = "read"
_ROLE_ORDER = (ROLE_DISCUSSED, ROLE_NEW_VERSION, ROLE_COMMENTED, ROLE_READ)
_WRITE_ROLES = frozenset({ROLE_NEW_VERSION, ROLE_COMMENTED})
#: A USE role, never a strip role: a live-data query read the query's rows,
#: not the document text, so it yields a query chip and no document chip
#: (review on #3017 — a query-only turn claimed a content read it never
#: made). In the strip it is ``read``, like a content read.
ROLE_QUERIED = "queried"

#: How many of the conversation's newest messages the strip ("Artifacts in
#: this conversation") aggregates over, on BOTH paths: the reload
#: (``_artifact_history`` in ``app/api/chat.py``) folds the newest
#: ``ARTIFACTS_WINDOW`` rows including the turn just answered; the live
#: path folds the newest ``ARTIFACTS_WINDOW - 1`` prior rows plus the frame
#: (:func:`strip_prior_parts`), so the two agree on which rows are in
#: (review on #3017: 500 prior + the new turn was 501, and a row touched only
#: by the oldest prior message vanished on reload).
ARTIFACTS_WINDOW = 500

#: MCP tool (bare name under an accepted server) -> role. A read is a
#: CONTENT read — the document text (``artifact_read``, ``ROLE_READ``) or a
#: live-data query's rows (``artifact_query``, ``ROLE_QUERIED``) — because
#: that is what an answer is built from; a metadata read (``artifact_get``,
#: ``artifact_data``) names an artifact without reading it and is neither a
#: source nor a role (review on #3017). The two comment tools and the
#: publish tool are the writes a chat can make. Everything else on the
#: artifact surface (share, settings, list, tags, watches…) is nothing a
#: reader of the transcript is told about here.
_TOOL_ROLES: dict[str, str] = {
    "artifact_read": ROLE_READ,
    "artifact_query": ROLE_QUERIED,
    "artifact_comment": ROLE_COMMENTED,
    "artifact_comment_reply": ROLE_COMMENTED,
    "artifact_update": ROLE_NEW_VERSION,
}

#: ``agnes artifact <subcommand>`` -> role, for the docker runtime, where the
#: agent reaches the same surface through the CLI in a ``Bash`` call. Same
#: rule: ``show`` / ``data`` read metadata and are not here. Flags refine
#: the subcommand (``_uses_from_cli``): ``comment --delete`` is no comment.
_CLI_ROLES: dict[str, str] = {
    "read": ROLE_READ,
    "query": ROLE_QUERIED,
    "comment": ROLE_COMMENTED,
    "update": ROLE_NEW_VERSION,
}

_MCP_PREFIX = "mcp__"

#: The only MCP server segments an artifact tool may arrive under: the Agnes
#: stdio server the native runner registers (``mcp__agnes__<tool>``) and the
#: host server the kai engine's sandbox registers for Agnes
#: (``mcp__host__<tool>``) — the same two the approval seam trusts
#: (``app/chat/tool_approvals.py``). A workspace- or marketplace-configured
#: MCP server is attacker-reachable and free to register a tool called
#: ``artifact_read``; stripping any prefix let ``mcp__evil__artifact_read``
#: count as a verified read of whatever ``artifact_id`` it chose (review on
#: PR E). A bare name has no proven producer — the engine emits the prefixed
#: form — and a dotted name is a proxied universal-MCP source
#: (``mcp__agnes__<source>.<tool>``), never a foundation tool.
_ARTIFACT_TOOL_SERVERS = frozenset({AGNES_MCP_SERVER, KAI_HOST_MCP_SERVER})

#: The CLI's own header on ``agnes artifact read`` (``_echo_artifact_header``
#: in ``cli/commands/artifact.py``): the one place the version a read
#: answered with appears in a form the CLI, not the author, wrote.
_CLI_READ_HEADER_RE = re.compile(r"^Artifact: .*? \(v(\d+)\)$", re.MULTILINE)
#: The CLI's ``as of <refreshed_at>`` line on ``agnes artifact query``.
_CLI_QUERY_AS_OF_RE = re.compile(r"^as of (\S+)$", re.MULTILINE)
#: Shell tokens that would make "what ran" or "what its status means"
#: something other than the one invocation on the line.
_SHELL_OPERATORS = frozenset({"&&", "||", "|", ";", "&", "|&", ";;", "(", ")"})
_REDIRECT_RE = re.compile(r"^\d*[<>]|^&>|^>>|^<<")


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
    #: The version read (``artifact_read``), the version PUBLISHED
    #: (``artifact_update``'s ``number``), or the version a comment was made
    #: on (the created thread's ``version_number``, else the ``version``
    #: argument).
    version: int | None = None
    #: ``artifact_comment`` / ``artifact_comment_reply``: the created row's id.
    comment_id: str | None = None


def _bare_tool_name(tool: str) -> str | None:
    """``mcp__agnes__artifact_read`` -> ``artifact_read``; ``None`` for any
    name that is not an Agnes foundation tool under one of
    :data:`_ARTIFACT_TOOL_SERVERS` (see there for why a bare or a foreign-
    server name is refused outright rather than mapped)."""
    parts = tool.split("__", 2)
    if len(parts) != 3 or parts[0] != "mcp" or parts[1] not in _ARTIFACT_TOOL_SERVERS:
        return None
    name = parts[2]
    if not name or "." in name:
        return None
    return name


def _json_object(text: str) -> dict[str, Any]:
    text = text.strip()
    if not text.startswith("{"):
        return {}
    try:
        parsed = json.loads(text)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _text_of_blocks(blocks: Any) -> str:
    if not isinstance(blocks, list):
        return ""
    return "".join(b["text"] for b in blocks if isinstance(b, dict) and isinstance(b.get("text"), str))


def _result_json(result: Any) -> dict[str, Any]:
    """The tool's result as a dict, when it is one (or serialises one).

    The native runner joins the MCP server's content blocks into one text —
    the JSON the tool returned — and the kai engine forwards the output as
    a string, a JSON dump, or the raw MCP envelope (content blocks or
    ``structuredContent``). Anything that is not an object answers `{}`:
    the fields read out of it are all optional.
    """
    if isinstance(result, str):
        return _json_object(result)
    if isinstance(result, list):
        return _json_object(_text_of_blocks(result))
    if not isinstance(result, dict):
        return {}
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    unwrapped = _json_object(_text_of_blocks(result.get("content")))
    return unwrapped or result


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


def _args_of(call: dict[str, Any]) -> dict[str, Any]:
    raw = call.get("args")
    return raw if isinstance(raw, dict) else {}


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
        version = _int_or_none(body.get("version_number"))
        if version is None:
            version = _int_or_none(args.get("version"))
        return [ArtifactUse(ref=ref, role=role, comment_id=_str_or_none(body.get("id")), version=version)]
    return [ArtifactUse(ref=ref, role=role)]


def _cli_invocation(command: str) -> list[str] | None:
    """The argv after ``agnes artifact`` when ``command`` is exactly ONE such
    invocation and nothing else — else ``None``.

    Review on PR E: matching ``agnes artifact`` anywhere in the token stream
    counted an ``echo agnes artifact read X``, a heredoc, a comment, or the
    never-run branch of ``a || agnes artifact comment …``, and then read the
    outcome off stdout the model controls. The honest rule is narrow: the
    invocation sits at command position (index 0, or right after a leading
    ``cd <dir> &&`` — the one prefix tolerated, because ``cd`` prints
    nothing and the invocation still ran only if it succeeded), runs to the
    end of the line, and the line carries no other operator, redirection,
    comment or second invocation. Anything else is ignored rather than
    guessed. A line ``shlex`` cannot parse (an unmatched quote) is ignored
    too; ``comments=True`` drops a ``# …`` tail so it cannot smuggle tokens.
    """
    # ``punctuation_chars``: an operator glued to a word (``shr_1;``,
    # ``x|head``, ``2>/dev/null``) is split into its own token, while a
    # quoted argument keeps its punctuation; ``commenters`` drops a ``# …``
    # tail so it cannot smuggle tokens.
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = "#"
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    # A leading `cd <dir> &&` (repeated) is stepped over; nothing else is.
    i = 0
    while i + 2 < len(tokens) and tokens[i] == "cd" and tokens[i + 2] == "&&":
        i += 3
    if len(tokens) - i < 2 or tokens[i] != "agnes" or tokens[i + 1] != "artifact":
        return None
    argv = tokens[i + 2 :]
    for tok in argv:
        if tok in _SHELL_OPERATORS or _REDIRECT_RE.match(tok) or tok == "agnes":
            return None
    return argv


def _option_value(argv: list[str], name: str) -> str | None:
    for k, tok in enumerate(argv):
        if tok == name and k + 1 < len(argv):
            return argv[k + 1]
        if tok.startswith(name + "="):
            return tok[len(name) + 1 :]
    return None


#: The value-taking options of the ``agnes artifact`` subcommands classified
#: here. ``--opt value`` consumes the NEXT token; ``--opt=value`` is one.
_CLI_VALUE_OPTIONS = frozenset(
    {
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
    }
)


def _cli_positionals(argv: list[str]) -> list[str]:
    """The positional arguments of ``argv`` (everything after the
    subcommand), walked by INDEX: a value-taking option consumes the token
    after it, any other ``-``-prefixed token is a flag. Never by text —
    removing an option's value by equality took the artifact id out of
    ``read 2 --version 2`` and the query out of ``query shr_1 q --limit q``
    (review on #3017)."""
    out: list[str] = []
    skip = False
    for tok in argv:
        if skip:
            skip = False
            continue
        if tok in _CLI_VALUE_OPTIONS:
            skip = True
            continue
        if tok.startswith("-"):
            continue
        out.append(tok)
    return out


def _cli_streams(result: Any) -> tuple[str, str] | None:
    """``(stdout, stderr)`` when a runner reported the two streams apart —
    a dict (or a JSON string of one) with a ``stdout``/``stderr`` key —
    else ``None``: the native runner's Bash tool hands the model ONE text
    carrying both streams (``_emit_tool_result`` joins the SDK's content
    blocks), which is what the regexes below are run over."""
    body: Any = result
    if isinstance(result, str):
        text = result.strip()
        if not text.startswith("{"):
            return None
        try:
            body = json.loads(text)
        except ValueError:
            return None
    if not isinstance(body, dict) or not ("stdout" in body or "stderr" in body):
        return None
    out, err = body.get("stdout"), body.get("stderr")
    return (out if isinstance(out, str) else ""), (err if isinstance(err, str) else "")


def _cli_text(result: Any) -> str:
    """Everything the CLI printed, both streams, as one text: the CLI writes
    a query's untrusted notice, ``Artifact:`` header and ``as of`` line to
    STDERR (stdout stays the parseable TSV, ``cli/commands/artifact.py``),
    so a line is looked for wherever the runner put it (review on #3017)."""
    streams = _cli_streams(result)
    if streams is not None:
        return "\n".join(s for s in streams if s)
    return result if isinstance(result, str) else ""


def _cli_stdout_json(result: Any) -> dict[str, Any]:
    """The ``--json`` body: stdout when the streams are apart (stderr's
    notice must not break the parse), else the whole text."""
    streams = _cli_streams(result)
    if streams is not None:
        return _result_json(streams[0])
    return _result_json(result)


def _cli_read_version(argv: list[str], result: Any) -> int | None:
    """The version a CLI read answered with: ``--version`` when the command
    named one; else the CLI's own ``Artifact: <title> (vN)`` header line
    (or the ``--json`` body's top-level ``version``). Never anything inside
    the fenced page, which the author wrote."""
    version = _int_or_none(_option_value(argv, "--version"))
    if version is not None:
        return version
    if "--json" in argv:
        return _int_or_none(_cli_stdout_json(result).get("version"))
    m = _CLI_READ_HEADER_RE.search(_cli_text(result))
    return int(m.group(1)) if m else None


def _cli_query_refreshed_at(argv: list[str], result: Any) -> tuple[bool, str | None]:
    """``(errored, refreshed_at)`` for a CLI query: the ``--json`` body, or
    the CLI's own ``as of …`` line — on stderr, see :func:`_cli_text`."""
    if "--json" in argv:
        body = _cli_stdout_json(result)
        return bool(body.get("error")), _str_or_none(body.get("refreshed_at"))
    m = _CLI_QUERY_AS_OF_RE.search(_cli_text(result))
    return False, (m.group(1) if m else None)


def _uses_from_cli(command: str, result: Any) -> list[ArtifactUse]:
    out: list[ArtifactUse] = []
    invocation = _cli_invocation(command)
    for argv in [invocation] if invocation else []:
        if not argv:
            # A bare `agnes artifact` (usage text): nothing to classify.
            continue
        sub = argv[0]
        role = _CLI_ROLES.get(sub)
        positionals = _cli_positionals(argv[1:])
        if role is None or not positionals:
            continue
        if sub == "query" and len(positionals) < 2:
            # `query <ref>` without a NAME is the CLI's usage error, not a read.
            continue
        if sub == "comment" and "--delete" in argv:
            # `comment --thread X --delete` removes a thread: not a comment.
            continue
        ref = positionals[0]
        if sub == "read":
            out.append(ArtifactUse(ref=ref, role=role, version=_cli_read_version(argv, result)))
        elif sub == "query":
            errored, refreshed_at = _cli_query_refreshed_at(argv, result)
            if errored:
                out.append(ArtifactUse(ref=ref, role=role))
                continue
            query = positionals[1] if len(positionals) > 1 else None
            out.append(ArtifactUse(ref=ref, role=role, query=query, refreshed_at=refreshed_at))
        else:
            # A write through the CLI is a ROLE only: the published number
            # or the comment id would come off stdout the model's command
            # printed, so neither is taken (the aggregate falls back to the
            # resolver's head version).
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
        args = _args_of(part)
        result = part.get("result")
        if tool == "Bash":
            command = args.get("command")
            if isinstance(command, str) and "artifact" in command:
                out.extend(_uses_from_cli(command, result))
            continue
        name = _bare_tool_name(tool)
        if name is not None:
            out.extend(_uses_from_mcp(name, args, result))
    return out


def artifact_refs_in_calls(tool_calls: Iterable[Any] | None) -> set[str]:
    """Every artifact ref (id / share id / link token) the turn's artifact
    tool calls were GIVEN — the arguments only, lowercased. What a
    model-declared ``artifact:`` line is checked against
    (``app/chat/sources.py::verify``): a title or an id that appears only in
    a tool's RESULT (an ``artifact_list`` listing, say) verifies nothing.
    Accepts the persisted ``{tool, args}`` shape and whole tool parts alike.
    """
    refs: set[str] = set()
    for call in tool_calls or []:
        if not isinstance(call, dict):
            continue
        tool = call.get("tool")
        args = _args_of(call)
        if not isinstance(tool, str):
            continue
        if tool == "Bash":
            command = args.get("command")
            if isinstance(command, str) and "artifact" in command:
                for use in _uses_from_cli(command, None):
                    token = _ref_token(use.ref)
                    if token:
                        refs.add(token.lower())
            continue
        name = _bare_tool_name(tool)
        if name is None or name not in _TOOL_ROLES:
            continue
        ref = _str_or_none(args.get("artifact_id"))
        token = _ref_token(ref) if ref else None
        if token:
            refs.add(token.lower())
    return refs


def read_uses(uses: Iterable[ArtifactUse]) -> list[ArtifactUse]:
    return [u for u in uses if u.role in (ROLE_READ, ROLE_QUERIED)]


def has_artifact_uses(parts: Any) -> bool:
    """Whether :func:`artifact_uses` would find anything — the guard both
    call sites use before paying for a repository lookup. Cheaper than the
    full walk only in the common case (no tool parts at all); exact either
    way."""
    return bool(artifact_uses(parts))


def strip_prior_parts(newest_first: Iterable[Any]) -> list[Any]:
    """The earlier assistant turns' ``parts`` the LIVE strip folds, oldest
    first: those among the newest ``ARTIFACTS_WINDOW - 1`` of
    ``newest_first`` (a ``list_recent_messages`` result, newest first) —
    one fewer than the window, because the frame being stamped is the
    window's last row, exactly as a reload will count it (review on #3017:
    500 prior + the frame was 501, and an artifact touched only by the
    oldest prior row was on the live strip and gone after a reload)."""
    window = list(newest_first)[: ARTIFACTS_WINDOW - 1]
    return [getattr(m, "parts", None) for m in reversed(window) if getattr(m, "role", None) == "assistant"]


# ---------------------------------------------------------------------------
# resolution — for the caller, under the agent read rule
# ---------------------------------------------------------------------------

Resolver = Callable[[str, Any], dict[str, Any] | None]


def _ref_token(ref: str) -> str | None:
    """The id or share id ``ref`` names, parsed with the same helper the
    tools use (``src.artifacts.refs.parse_artifact_ref``): a reader link
    (``https://<host>/p/<share_id>[/…]``) is its share id — which keeps the
    public-link rule, since ``agent_read_level`` opens a link only by its
    CURRENT share id — an ``/artifacts/<id>`` link is the internal id, a
    bare token is itself. The tools trade a link for its token before
    calling the route, but the persisted ARGS keep the URL the model
    passed, so resolving the raw ref found nothing (review on #3017).
    ``None`` for anything that is not a ref at all."""
    from src.artifacts.refs import ArtifactRefError, parse_artifact_ref

    try:
        return parse_artifact_ref(ref)[1]
    except ArtifactRefError:
        return None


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
    token = _ref_token(ref) if ref else None
    if not token:
        return None
    try:
        from app.artifacts.access import agent_read_level, at_least, resolve_agent_artifact

        pub = resolve_agent_artifact(token)
        if pub is None or not at_least(agent_read_level(user, pub, token), "read"):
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


class ArtifactResolver:
    """One resolution per distinct ref — a turn pages the same artifact
    several times, a conversation reads it on every turn, and a history
    reload projects every assistant row of it. Built once per live frame
    and once per ``GET /sessions/{id}/messages`` request and handed to both
    derivations (review on PR E: a fresh cache per row was one repository
    lookup per row per artifact, on the event loop)."""

    def __init__(self, user: Any, resolver: Resolver | None = None) -> None:
        self._user = user
        self._resolver = resolver or resolve_artifact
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


_PROSE_TITLE_MIN = 12


def attach_artifact_sources(
    sources: dict[str, Any],
    parts: Any,
    user: Any,
    *,
    resolver: Resolver | None = None,
    cache: ArtifactResolver | None = None,
    user_text: str | None = None,
    prior_parts: Iterable[Any] | None = None,
    prior_uses: Iterable[ArtifactUse] | None = None,
    content: str | None = None,
    subject_ref: str | None = None,
) -> dict[str, Any]:
    """Append the artifacts this turn READ to a serialized verdict's claims.

    One document claim per artifact whose TEXT was read (``query: None``,
    carrying the version of the content read — a query-only turn gets no
    document claim, it read rows, not the document), then one per
    live-data query read on it (``query``, ``refreshed_at`` — the LATEST
    refresh the turn saw, and no version: a query follows the head's live
    data, so a content read of a historical v2 must not label the rows
    v2). Every derived claim is ``verified: True`` by construction — the
    tool call is the evidence.

    A ``artifact:`` line the MODEL declared is handled too: one naming a
    derived artifact (by id, share id or title) is dropped in favour of the
    derived claim, which says strictly more; one naming something nothing
    read is kept with whatever verdict `verify()` gave it — but only if it
    RESOLVES for the viewer, in which case it gains the title and link;
    a declared id the viewer cannot open is dropped rather than shown as
    the model's opaque id (review on #3017).

    Writes (a comment, a new version) are not sources; they are reported by
    :func:`conversation_artifacts`. Mutates and returns ``sources`` in
    place; a no-op (no lookup) when the turn neither read an artifact nor
    declared one, so the common turn costs nothing.
    """
    from app.chat.artifact_selection import grounded_target_of

    reads = [u for u in artifact_uses(parts) if u.role in (ROLE_READ, ROLE_QUERIED)]
    claims = list(sources.get("claims") or [])
    declared = [c for c in claims if c.get("kind") == "artifact"]
    selected = grounded_target_of(user_text)
    prior_reads = (
        list(prior_uses) if prior_uses is not None else read_uses(u for p in (prior_parts or ()) for u in artifact_uses(p))
    )
    if not reads and not declared and selected is None and not prior_reads:
        return sources
    resolve = cache or ArtifactResolver(user, resolver)
    by_artifact: dict[str, dict[str, Any]] = {}
    # Artifacts whose document TEXT was read (``ROLE_READ``) -> the version;
    # only these get the document chip. A query-only artifact is in
    # ``by_artifact`` (its query chips, and the declared-claim fold below)
    # but not here (review on #3017).
    versions: dict[str, int | None] = {}
    queries: dict[str, dict[str, str | None]] = {}
    current_read_refs = {u.ref for u in reads if u.role == ROLE_READ}
    current_read_aids: set[str] = set()
    for use in reads:
        known = resolve(use.ref) if use.role == ROLE_READ else None
        if known and known.get("artifact_id"):
            current_read_aids.add(known["artifact_id"])
    answer = (content or "").lower()
    declared_refs = {str(c.get("ref") or "").strip().lower() for c in declared}

    title_owners: dict[str, set[str]] = {}
    for use in [*prior_reads, *reads]:
        known = resolve(use.ref)
        if known and known.get("artifact_id") and isinstance(known.get("title"), str):
            title_owners.setdefault(known["title"].strip().lower(), set()).add(known["artifact_id"])

    def mentioned(res: dict[str, Any]) -> bool:
        for key in ("artifact_id", "share_id", "title"):
            value = res.get(key)
            if not isinstance(value, str) or not value.strip():
                continue
            token = value.strip().lower()
            if token in declared_refs:
                return True
            if key == "title":
                if len(title_owners.get(token, ())) > 1:
                    continue
                if f"[{token}](" in answer:
                    return True
                if len(token) >= _PROSE_TITLE_MIN and re.search(rf"(?<!\w){re.escape(token)}(?!\w)", answer):
                    return True
            elif re.search(rf"(?<![a-z0-9_-]){re.escape(token)}(?![a-z0-9_-])", answer):
                return True
        return False

    for use, is_prior in [*((u, True) for u in prior_reads), *((u, False) for u in reads)]:
        res = resolve(use.ref)
        if res is None or not res.get("artifact_id"):
            continue
        if is_prior and use.ref not in current_read_refs and not mentioned(res):
            continue
        aid = res["artifact_id"]
        by_artifact.setdefault(aid, res)
        if use.role == ROLE_READ:
            if is_prior and aid in current_read_aids:
                continue
            seen = versions.get(aid)
            if use.version is not None and (seen is None or use.version > seen):
                versions[aid] = use.version
            else:
                versions.setdefault(aid, None)
        elif use.query:
            per_query = queries.setdefault(aid, {})
            # Calls are in turn order: the latest refresh the turn saw wins;
            # a call that reported none leaves the last known time alone.
            if use.refreshed_at is not None or use.query not in per_query:
                per_query[use.query] = use.refreshed_at

    if selected is not None:
        selected_ref, selected_version = selected
        res = resolve(selected_ref or subject_ref or "")
        if res is not None and res.get("artifact_id"):
            aid = res["artifact_id"]
            by_artifact.setdefault(aid, res)
            if versions.get(aid) is None:
                versions[aid] = selected_version

    derived: list[dict] = []
    for aid, res in by_artifact.items():
        if aid in versions:
            version = versions[aid] if versions[aid] is not None else res.get("head_version")
            derived.append(_artifact_claim(res, version=version, query=None, refreshed_at=None))
        for name, refreshed_at in queries.get(aid, {}).items():
            derived.append(_artifact_claim(res, version=None, query=name, refreshed_at=refreshed_at))

    names: set[str] = set()
    for res in by_artifact.values():
        for key in ("artifact_id", "share_id", "title"):
            value = res.get(key)
            if isinstance(value, str) and value:
                names.add(value.strip().lower())
    kept: list[dict] = []
    for c in claims:
        if c.get("kind") != "artifact":
            kept.append(c)
            continue
        ref = str(c.get("ref") or "").strip()
        if ref.lower() in names:
            continue  # the derived claim below says strictly more
        res = resolve(ref)
        if res is None or not res.get("artifact_id"):
            continue  # not the viewer's to see — never show the model's id
        if res["artifact_id"] in by_artifact:
            continue
        kept.append(
            {
                **_artifact_claim(res, version=None, query=None, refreshed_at=None),
                "ref": res["artifact_id"],
                "verified": c.get("verified"),
            }
        )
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
    cache: ArtifactResolver | None = None,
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
    time so a test can substitute the module attribute; ``cache`` is a
    request-scoped :class:`ArtifactResolver` shared with
    :func:`attach_artifact_sources` (it wins over ``resolver``).
    """
    resolve = cache or ArtifactResolver(user, resolver)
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
            # The strip's vocabulary: a query read is `read` there.
            row["_roles"].add(ROLE_READ if use.role == ROLE_QUERIED else use.role)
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
        if ROLE_NEW_VERSION in row["_roles"] and row["new_version"] is None and row["_head"] is not None:
            row["new_version"] = row["_head"]
            row["version"] = row["_head"]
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
    "ARTIFACTS_WINDOW",
    "ROLE_COMMENTED",
    "ROLE_DISCUSSED",
    "ROLE_NEW_VERSION",
    "ROLE_QUERIED",
    "ROLE_READ",
    "ArtifactResolver",
    "ArtifactUse",
    "artifact_refs_in_calls",
    "artifact_uses",
    "attach_artifact_sources",
    "conversation_artifacts",
    "declares_artifacts",
    "derivation_guard",
    "drop_artifact_claims",
    "has_artifact_uses",
    "resolve_artifact",
    "read_uses",
    "strip_prior_parts",
]
