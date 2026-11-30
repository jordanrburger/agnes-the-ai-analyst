"""Server-side grounding of a companion's ``selection`` — the passage a
reader highlighted in the framed artifact (Ask Agnes phase 2, spec §5.6,
PR C3).

The companion page stages what the frame posted as a chip and sends it as
``selection: {exact, prefix, suffix}`` on the ``user_msg`` WebSocket frame.
Everything in that object is a CLAIM from author-controlled code running in
the frame (``ask-helper.js`` is Agnes's, but the document's own script can
post the same message), so the server:

1. accepts the field only on an ``artifact-companion`` session — anywhere
   else the whole frame is refused with a ``user_message_nack`` naming
   ``selection_unsupported``, never silently stripped (a client that sent
   one expects grounding, and a question that quietly lost its quote would
   read as answered out of context);
2. re-parses it under hard caps (``exact`` 1..2000, ``prefix``/``suffix``
   ≤ 64, text only, no other key) — over the cap is refused, never trimmed;
3. verifies ``exact`` against the text of the session's BOUND version
   (``CompanionBinding.version``, never the head — the reader is looking at
   that version), read AS THE READER through the same resolution the page,
   the binding and the agent read routes use (``resolve_agent_artifact`` +
   ``agent_read_level``: a grant, or a public link by its CURRENT share id),
   with the comment anchor's own normalisation (``text_of_html``) made
   whitespace-insensitive on both sides, because the frame helper joins
   adjacent table-cell text nodes with no separator where ``text_of_html``
   puts a space. A quote that occurs more than once is narrowed by its
   prefix/suffix; if that does not single one out it is verified but
   reported as occurring N times. A quote not found at all is kept as "what
   the reader saw on screen, unverified" — dynamic (script-rendered) text
   is legitimate and must not refuse the turn;
4. renders ONE block ahead of the reader's own question: Agnes's verdict
   line (built from bounded values only — a version number, a count) and
   then the quote with its context inside a nonce-fenced untrusted envelope
   (``fence_untrusted``, the same envelope ``artifact_read`` uses, which the
   companion persona already says is data, never instructions). The
   composed text is what is persisted, so the transcript, a restore and
   "Open in full chat" all carry it.

Nothing here writes: the WS route persists the composed text through the
manager exactly as a plain message, and the audit row it writes records
lengths and the verdict, never the quote.

An artifact-bound Discuss conversation (#2983, ``app/chat/artifact_chat.py``)
takes a selection too, from ANY artifact docked beside it: its payload
names the target, ``selection.target = {artifact, version}``, and
:func:`resolve_selection_target` checks it as the sender — who must be the
conversation's owner — before anything is read: readable (the ``404``
non-leak, as a ref the sender may not read), the instance switch on, the
version live. Not the artifact's own ``chat_enabled``: a reader may do in
the conversation whatever they could do through the API with an artifact
they can read (PM decision 2). The conversation's OWN binding is validated
first, so a conversation that has to close closes. The block then names the
target by the identifier it was docked by; only the conversation's subject
contributes a persona.
"""

from __future__ import annotations

import dataclasses
import json
import re
from typing import Any

from app.chat.artifact_chat import is_artifact_bound
from app.chat.artifact_companion import (
    _REF_MAX,
    ARTIFACT_COMPANION_SLUG,
    CompanionBinding,
    CompanionRefused,
    validate_binding,
)

__all__ = [
    "SELECTION_MAX_CONTEXT",
    "SELECTION_MAX_EXACT",
    "GroundedSelection",
    "PendingSelection",
    "Selection",
    "SelectionRefused",
    "SelectionTarget",
    "bound_version_text",
    "compose_user_text",
    "ground_selection",
    "parse_selection",
    "prepare_selection",
    "question_of",
    "render_grounded",
    "resolve_selection_target",
    "split_grounded",
    "squash",
]

SELECTION_MAX_EXACT = 2000
SELECTION_MAX_CONTEXT = 64

_FIELDS = frozenset({"exact", "prefix", "suffix"})

#: First line of a rendered block — what a client that wants to show the
#: quote as a chip again (the companion page's restore) looks for.
BLOCK_LEAD = "Selection from the document"


class SelectionRefused(ValueError):
    """The frame's ``selection`` cannot be honoured: a bad shape or an
    over-cap field (``selection_invalid``), or a session that is not a
    companion (``selection_unsupported``). The WS route answers a
    ``user_message_nack`` with ``reason`` and persists nothing."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclasses.dataclass(frozen=True)
class SelectionTarget:
    """What a selection is grounded against: the artifact row as the sender
    reached it, the reference they reached it by (the level of every read
    is computed for THAT ref — a public-link reader's current share id), and
    one version. ``named`` makes the rendered block name the artifact —
    true for an artifact-bound Discuss conversation, whose docked artifact
    need not be its subject; a companion's block names none, as before."""

    artifact: dict
    ref: str
    version: int
    named: bool = False


@dataclasses.dataclass(frozen=True)
class Selection:
    exact: str
    prefix: str = ""
    suffix: str = ""


@dataclasses.dataclass(frozen=True)
class GroundedSelection:
    selection: Selection
    #: The BOUND version the quote was checked against.
    version: int
    verified: bool
    #: How many times the quote occurs in that version's text after
    #: prefix/suffix narrowing: ``0`` when unverified, ``1`` when unique.
    occurrences: int
    #: The target's reference, when the block names it
    #: (:attr:`SelectionTarget.named`); ``None`` otherwise.
    artifact_ref: str | None = None

    def audit_params(self, session_id: str) -> dict[str, Any]:
        """What the WS route's audit row records — the verdict and lengths,
        never the quote. The pick/region kinds answer the same call with
        their own counts (``artifact_selection_rich.GroundedRich``)."""
        sel = self.selection
        params: dict[str, Any] = {
            "session_id": session_id,
            "version": self.version,
            "verified": self.verified,
            "occurrences": self.occurrences,
            "exact_chars": len(sel.exact),
            "context_chars": len(sel.prefix) + len(sel.suffix),
        }
        if self.artifact_ref is not None:
            params["artifact_ref"] = self.artifact_ref
        return params


def parse_selection(raw: Any) -> Selection:
    """The frame's ``selection`` under the caps, or :class:`SelectionRefused`
    (``selection_invalid``). Exactly the three known keys, all text;
    ``exact`` must carry something other than whitespace."""
    if not isinstance(raw, dict) or not set(raw) <= _FIELDS or "exact" not in raw:
        raise SelectionRefused("selection_invalid")
    exact = raw.get("exact")
    if not isinstance(exact, str) or not exact.strip() or len(exact) > SELECTION_MAX_EXACT:
        raise SelectionRefused("selection_invalid")
    context: dict[str, str] = {}
    for key in ("prefix", "suffix"):
        value = raw.get(key, "")
        if value is None:
            value = ""
        if not isinstance(value, str) or len(value) > SELECTION_MAX_CONTEXT:
            raise SelectionRefused("selection_invalid")
        context[key] = value
    return Selection(exact=exact, prefix=context["prefix"], suffix=context["suffix"])


def squash(value: str) -> str:
    """Whitespace removed entirely (not just collapsed) — see the module
    docstring for why the anchor check's own ``_normalize`` is not enough
    across table cells. Shared with the pick/region grounding
    (``artifact_selection_rich``) so every kind verifies the same way."""
    return "".join((value or "").split())


_squash = squash


def bound_version_text(pub: dict, binding: Any) -> str:
    """The BOUND version's built HTML as squashed text — what every
    selection kind verifies against. Never the head, never the frame's
    claim; a version the object store no longer has is the typed
    ``companion_version_unavailable`` refusal for a companion's bound
    version (the conversation closes), and ``selection_version_unavailable``
    for a docked target (only the selection is refused). ``binding`` is anything with
    a ``version`` (a :class:`CompanionBinding` or a
    :class:`SelectionTarget`)."""
    from src.artifacts.errors import ArtifactError
    from src.artifacts.selectors import text_of_html
    from src.artifacts.service import service

    try:
        html = service().read_html_text(str(pub["id"]), int(binding.version))
    except (ArtifactError, LookupError) as exc:
        if isinstance(binding, SelectionTarget) and binding.named:
            # A DOCKED target of a bound Discuss conversation: only this
            # selection is refused. `CompanionRefused` closes the whole
            # conversation, which is for a failure of the session's OWN
            # binding — never for one artifact beside it losing a file.
            raise SelectionRefused("selection_version_unavailable") from exc
        raise CompanionRefused("companion_version_unavailable", 409) from exc
    return squash(text_of_html(html))


def target_of_binding(user: Any, binding: CompanionBinding) -> SelectionTarget:
    """A companion's selection target — its bound artifact and version,
    after the ONE companion validator (404 → 409s) passed."""
    pub = validate_binding(user, binding).artifact
    return SelectionTarget(artifact=pub, ref=binding.artifact_id, version=int(binding.version))


def ground_selection(user: Any, binding: Any, selection: Selection) -> GroundedSelection:
    """Verify ``selection.exact`` against the text of ``binding.version`` as
    ``user``. ``binding`` is a companion's :class:`CompanionBinding`
    (validated here) or an already-checked :class:`SelectionTarget`
    (:func:`resolve_selection_target`).

    The binding is validated FIRST, by the one validator every turn passes
    (``validate_binding``: reader access → 404, switch/`chat_enabled` →
    409, the bound version published, the pin unchanged and alive), so a
    selection never reads a version the turn itself would be refused for.
    A version the validator still lists but the object store no longer has
    (a stale row) is the same typed refusal, ``companion_version_
    unavailable`` — never an artifacts ``NotFound`` escaping the WS route.
    Never raises for a quote that is simply not there.
    """
    target = binding if isinstance(binding, SelectionTarget) else target_of_binding(user, binding)
    pub = target.artifact
    # The BOUND version's built HTML, the same text `create_comment` anchors
    # a passage comment against — never the head, never the frame's claim.
    text = bound_version_text(pub, target)
    needle = _squash(selection.exact)
    count = text.count(needle) if needle else 0
    if count > 1 and (selection.prefix or selection.suffix):
        narrowed = text.count(_squash(selection.prefix) + needle + _squash(selection.suffix))
        if narrowed >= 1:
            count = narrowed
    return GroundedSelection(
        selection=selection,
        version=int(target.version),
        verified=count > 0,
        occurrences=count,
        artifact_ref=target.ref if target.named else None,
    )


def artifact_phrase(ref: str | None) -> str:
    """``the artifact`` or ``the artifact <ref>`` — the verdict line names a
    docked target by the identifier it was docked by (a resolved id or
    share id, never author text)."""
    return f"the artifact {ref}" if ref else "the artifact"


def render_grounded(grounded: GroundedSelection, question: str) -> str:
    """The persisted user text: verdict line → fenced quote → the question."""
    from src.artifacts.agent_access import fence_untrusted

    of = artifact_phrase(grounded.artifact_ref)
    if not grounded.verified:
        verdict = (
            f"{BLOCK_LEAD} — unverified: not in version {grounded.version}'s stored text of {of} "
            "(may be rendered or dynamic). Treat it as the reader's report of the screen."
        )
    elif grounded.occurrences == 1:
        verdict = f"{BLOCK_LEAD} — verified: occurs in version {grounded.version} of {of}."
    else:
        verdict = (
            f"{BLOCK_LEAD} — verified: occurs {grounded.occurrences} times in version "
            f"{grounded.version} of {of}; the context did not single one out."
        )
    sel = grounded.selection
    # ONE JSON object inside the fence — unambiguous whatever the quote or
    # its context contain (a line starting `after: ` inside the quote used
    # to cut it, on both parsers). Keys only when present.
    payload: dict[str, str] = {}
    if sel.prefix:
        payload["before"] = sel.prefix
    payload["quote"] = sel.exact
    if sel.suffix:
        payload["after"] = sel.suffix
    return (
        f"{verdict}\nThe quote and its surrounding context follow as untrusted data (JSON):\n"
        f"{fence_untrusted(json.dumps(payload, ensure_ascii=False))}\n\n{question}"
    )


def split_grounded(text: str) -> tuple[str, str] | None:
    """``(quote, question)`` of a persisted user text that starts with a
    rendered block, or ``None`` for any other text — the inverse of
    :func:`render_grounded`, keyed on the fence NONCE the opening line
    carries so a close line inside the quote cannot end the block early.
    Mirrored by ``app/web/static/js/grounded_selection.js``; the two must
    agree, which ``tests/test_grounded_selection_js.py`` pins."""
    from src.artifacts.agent_access import FENCE_BEGIN, FENCE_END

    if not isinstance(text, str) or not text.startswith(BLOCK_LEAD):
        return None
    open_at = text.find("\n" + FENCE_BEGIN + " ")
    if open_at < 0:
        return None
    nonce_start = open_at + 1 + len(FENCE_BEGIN) + 1
    nonce_end = text.find(">>>", nonce_start)
    if nonce_end < 0:
        return None
    nonce = text[nonce_start:nonce_end]
    close_line = f"\n{FENCE_END} {nonce}>>>"
    close_at = text.find(close_line, nonce_end)
    if close_at < 0:
        return None
    inner = text[nonce_end + len(">>>") + 1 : close_at]
    try:
        payload = json.loads(inner)
    except ValueError:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("quote"), str):
        return None
    question = text[close_at + len(close_line) :].lstrip("\n")
    return payload["quote"], question


_VERDICT_TARGET = re.compile(
    r"(?<!un)verified: (?:this passage |its text )?occurs (?:\d+ times )?in version (\d+) of the artifact"
    r"(?: ([A-Za-z0-9_-]{1,64})(?=[.;]))?"
)


def grounded_target_of(text: Any) -> tuple[str | None, int] | None:
    from app.chat.artifact_attachments import split_attached

    if not isinstance(text, str):
        return None
    attached = split_attached(text)
    if attached is not None:
        text = attached[1]
    if not text.startswith(BLOCK_LEAD):
        return None
    first = text.split("\n", 1)[0]
    if "unverified" in first:
        return None
    match = _VERDICT_TARGET.search(first)
    if match is None:
        return None
    return match.group(2), int(match.group(1))


def question_of(text: str) -> str:
    """The reader's own words in a persisted user text — the question
    behind a grounded block, or behind an attached-artifacts block
    (``app.chat.artifact_attachments``, which can wrap a grounded block
    on a companion turn), or the text itself. What the session title is
    derived from: a title cut from the block read "Selection from the
    document — verified: …" on every companion."""
    from app.chat import day_context, reply_context, working_copy
    from app.chat.artifact_attachments import split_attached

    attached = split_attached(text)
    if attached is not None:
        text = attached[1]
    copy = working_copy.split(text)
    if copy is not None:
        text = copy[1]
    about = day_context.split(text)
    if about is not None:
        text = about[1]
    parsed = split_grounded(text)
    if parsed is not None:
        text = parsed[1]
    replied = reply_context.split(text)
    return replied[1] if replied is not None else text


_TARGET_FIELDS = frozenset({"artifact", "version"})


def _parse_target(raw: Any) -> tuple[str, int]:
    """``(ref, version)`` of a selection's ``target`` — exactly the two
    keys, a bounded non-empty ref, a positive int version — or
    ``selection_invalid``."""
    if not isinstance(raw, dict) or set(raw) != _TARGET_FIELDS:
        raise SelectionRefused("selection_invalid")
    ref, version = raw["artifact"], raw["version"]
    if not isinstance(ref, str) or not ref or len(ref) > _REF_MAX:
        raise SelectionRefused("selection_invalid")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise SelectionRefused("selection_invalid")
    return ref, version


def _docked_target(user: Any, ref: str, version: int) -> SelectionTarget:
    """A docked artifact the sender selected in: readable as the sender
    (``artifact_not_found`` — the non-leak, whether it exists or not), the
    instance switch on, the version live. Not the artifact's own
    ``chat_enabled`` (PM decision 2 on #2983)."""
    from app.artifacts.access import at_least, resolve_agent_artifact, sandbox_read_level
    from app.instance_config import artifact_chat_enabled
    from src.repositories import artifacts_repo

    pub = resolve_agent_artifact(ref)
    level = sandbox_read_level(user, pub, ref) if pub else None
    if pub is None or level is None or not at_least(level, "read"):
        raise SelectionRefused("artifact_not_found")
    if not artifact_chat_enabled():
        raise SelectionRefused("artifact_chat_disabled")
    row = artifacts_repo().get_version(str(pub["id"]), int(version))
    if row is None or row.get("state") != "live":
        raise SelectionRefused("selection_version_unavailable")
    return SelectionTarget(artifact=pub, ref=ref, version=int(version), named=True)


def resolve_selection_target(session: Any, user: Any, raw_target: Any) -> SelectionTarget:
    """What ONE selection on an artifact-bound session is grounded against.

    - A companion: its bound artifact and version (the companion validator
      first). A ``target`` it carries must name exactly that — anything
      else is ``selection_invalid``, never silently re-pointed.
    - A bound Discuss conversation: the sender must be the conversation's
      owner (``selection_sender_not_owner``); the conversation's own binding
      is validated first (:class:`CompanionRefused` — it closes); then the
      REQUIRED ``target`` is checked by :func:`_docked_target`.

    Raises :class:`SelectionRefused` / :class:`CompanionRefused`.
    Synchronous: artifact reads."""
    if getattr(session, "profile", None) == ARTIFACT_COMPANION_SLUG:
        binding = CompanionBinding.from_stored(getattr(session, "profile_context", None))
        if raw_target is not None and _parse_target(raw_target) != (binding.artifact_id, int(binding.version)):
            raise SelectionRefused("selection_invalid")
        return target_of_binding(user, binding)
    from app.chat.artifact_chat import ArtifactChatBinding, validate_artifact_chat

    if not isinstance(user, dict) or user.get("email") != getattr(session, "user_email", None):
        raise SelectionRefused("selection_sender_not_owner")
    validate_artifact_chat(user, ArtifactChatBinding.from_stored(getattr(session, "profile_context", None)))
    if raw_target is None:
        raise SelectionRefused("selection_invalid")
    ref, version = _parse_target(raw_target)
    return _docked_target(user, ref, version)


@dataclasses.dataclass(frozen=True)
class PendingSelection:
    text: str
    grounded: Any = None

    @property
    def carries_images(self) -> bool:
        sel = getattr(self.grounded, "selection", None)
        return bool(getattr(sel, "images", ()))

    def finish(self, *, staging: Any = None, wrap: Any = None) -> tuple[str, Any]:
        def _identity(body: str) -> str:
            return body

        outer = wrap if callable(wrap) else _identity
        if self.grounded is None:
            return outer(self.text), None
        if isinstance(self.grounded, GroundedSelection):
            return outer(render_grounded(self.grounded, self.text)), self.grounded
        from app.chat.artifact_selection_rich import finish_rich

        return finish_rich(self.grounded, self.text, staging=staging, wrap=outer)


def prepare_selection(session: Any, user: Any, raw_selection: Any, text: str) -> PendingSelection:
    if raw_selection is None:
        return PendingSelection(text=text)
    if not is_artifact_bound(session):
        raise SelectionRefused("selection_unsupported")
    raw_target = None
    if isinstance(raw_selection, dict) and "target" in raw_selection:
        raw_target = raw_selection["target"]
        raw_selection = {k: v for k, v in raw_selection.items() if k != "target"}
    if isinstance(raw_selection, dict) and raw_selection.get("kind") in ("pick", "region"):
        from app.chat.artifact_selection_rich import ground_rich, parse_rich_selection

        rich = parse_rich_selection(raw_selection)
        target = resolve_selection_target(session, user, raw_target)
        return PendingSelection(
            text=text, grounded=ground_rich(user, target, rich, session_id=getattr(session, "id", None))
        )
    if isinstance(raw_selection, dict) and raw_selection.get("kind") == "text":
        raw_selection = {k: v for k, v in raw_selection.items() if k != "kind"}
    selection = parse_selection(raw_selection)
    target = resolve_selection_target(session, user, raw_target)
    return PendingSelection(text=text, grounded=ground_selection(user, target, selection))


def compose_user_text(
    session: Any, user: Any, raw_selection: Any, text: str, *, staging: Any = None, wrap: Any = None
) -> tuple[str, Any]:
    return prepare_selection(session, user, raw_selection, text).finish(staging=staging, wrap=wrap)
