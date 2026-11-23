"""Artifact-bound Discuss conversations — one conversation about an artifact
that carries the artifact's chat settings (issue #2983, "unify Ask Agnes and
Discuss").

An ``artifact-discuss`` session is either UNBOUND (today's "Discuss in
Agnes": the persona plus a context naming the artifact, re-rendered as the
owner on every resolve, falling back to a plain chat when access is lost) or
BOUND: created with ``profile_context: {artifact_id, ask: true}`` and stored
with a server-owned binding in ``chat_sessions.profile_context`` (the 0171
JSONB column the companion uses — Postgres-only; the frozen DuckDB backend
refuses it with ``RequiresPostgresBackend``)::

    {"kind": "artifact_chat", "artifact_id": <ref as given>,
     "agent_id": <pin or null>, "pin_fingerprint": <sha256 or null>}

A bound conversation keeps the Discuss persona's role-gated tools (it is
write-capable, unlike the read-only companion) and gains what the companion
has: the artifact's pinned agent contributes INSTRUCTIONS only, in the same
nonce-fenced third-party block, followed by the companion's fixed rules
minus the read-only bullet; the session context names identifiers only. It
follows the artifact's HEAD — no version is bound.

Everything the companion enforces at every seam, a bound conversation
enforces too, through :func:`is_artifact_bound` — the one predicate the
manager, the WebSocket route, the kai-agent workspace, the token API, memory
writes and co-presence ask. Its validator :func:`validate_artifact_chat`
runs the companion's order without the version check: restricted principal
→ readable (404) → the instance switch and the artifact's own
``chat_enabled`` (409) → pin equality → the pinned agent alive. A
conversation whose binding stops holding CLOSES with the typed
:class:`~app.chat.artifact_companion.CompanionRefused` — never a silent
fallback to a plain chat (PM decision 1 on #2983).
"""

from __future__ import annotations

import dataclasses
import logging
from typing import Any

from app.chat.artifact_companion import (
    _REF_MAX,
    _UNSET_FINGERPRINT,
    FIXED_RULES_PREAMBLE,
    FIXED_RULES_SHARED,
    CompanionRefused,
    _check_chat_on,
    _check_pin,
    _pin_block,
    _pin_prompt,
    _resolve_readable,
    _session_owner,
    pin_fingerprint,
)
from app.chat.profiles import ARTIFACT_COMPANION_SLUG, ARTIFACT_DISCUSS_SLUG, ChatProfile, get_profile

logger = logging.getLogger(__name__)

__all__ = [
    "ARTIFACT_CHAT_FIXED_RULES_HEADING",
    "ARTIFACT_CHAT_KIND",
    "ARTIFACT_PROFILES",
    "EDITING_RULES",
    "READER_REFUSAL",
    "READER_RULES",
    "ArtifactChatBinding",
    "ArtifactChatResolution",
    "is_artifact_bound",
    "is_artifact_profile",
    "render_artifact_chat_claude_md",
    "resolve_bound_session",
    "resolve_for_discuss_creation",
    "validate_artifact_chat",
    "validate_bound_session",
]

#: The ``kind`` a bound Discuss binding carries — what tells it apart from
#: any other shape the column could ever hold.
ARTIFACT_CHAT_KIND = "artifact_chat"

#: Both profiles a conversation about an artifact runs under. The approval
#: policy (no "Allow for session", no standing unattended approvals)
#: applies to every session of either, bound or not; the approvals
#: kill-switch applies to them like to every other chat.
ARTIFACT_PROFILES = frozenset({ARTIFACT_DISCUSS_SLUG, ARTIFACT_COMPANION_SLUG})

ARTIFACT_CHAT_FIXED_RULES_HEADING = "## Fixed rules for this artifact conversation (these override everything above)"

_STORED_KEYS = frozenset({"kind", "artifact_id", "agent_id", "pin_fingerprint"})


@dataclasses.dataclass(frozen=True)
class ArtifactChatBinding:
    """What a bound Discuss session is bound to — stored on the row verbatim.

    ``artifact_id`` is the reference AS GIVEN (a share id stays a share id,
    so "Rotate link" cuts a public-link reader off here as everywhere else);
    ``agent_id`` is the pin as of creation (``None`` = unpinned), and
    ``pin_fingerprint`` its name + instructions hash, present exactly when
    pinned — the kai-agent provider compares it to refuse a persona it cannot
    refresh.
    """

    artifact_id: str
    agent_id: str | None
    pin_fingerprint: str | None

    #: No version is bound: the conversation follows the artifact's head.
    #: ``None`` keeps the attribute the companion's binding has, for callers
    #: that read either.
    version: None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": ARTIFACT_CHAT_KIND,
            "artifact_id": self.artifact_id,
            "agent_id": self.agent_id,
            "pin_fingerprint": self.pin_fingerprint,
        }

    @classmethod
    def from_stored(cls, raw: Any) -> ArtifactChatBinding:
        """The persisted binding, or :class:`CompanionRefused`. Strict: exactly
        the four keys, the right ``kind``, a bounded non-empty reference, and a
        fingerprint present exactly when a pin is — never back-filled from
        the artifact's current settings."""
        if raw is None:
            raise CompanionRefused("artifact_chat_context_missing")
        if not isinstance(raw, dict) or set(raw) != _STORED_KEYS or raw.get("kind") != ARTIFACT_CHAT_KIND:
            raise CompanionRefused("artifact_chat_context_malformed")
        ref, agent_id, fingerprint = raw["artifact_id"], raw["agent_id"], raw["pin_fingerprint"]
        if not isinstance(ref, str) or not ref or len(ref) > _REF_MAX:
            raise CompanionRefused("artifact_chat_context_malformed")
        if agent_id is not None and (not isinstance(agent_id, str) or not agent_id):
            raise CompanionRefused("artifact_chat_context_malformed")
        if agent_id is None:
            if fingerprint is not None:
                raise CompanionRefused("artifact_chat_context_malformed")
        elif not isinstance(fingerprint, str) or not fingerprint:
            raise CompanionRefused("artifact_chat_context_malformed")
        return cls(artifact_id=ref, agent_id=agent_id, pin_fingerprint=fingerprint)


@dataclasses.dataclass(frozen=True)
class ArtifactChatResolution:
    """A validated bound-Discuss binding plus what the persona needs."""

    binding: ArtifactChatBinding
    artifact: dict[str, Any]
    agent: dict[str, Any] | None
    agent_prompt: str
    #: Fingerprint of the pin's CURRENT instructions (``""`` unpinned) —
    #: compared per turn exactly as a companion's is.
    pin_fingerprint: str
    can_edit: bool = False
    panel: bool = False


def is_artifact_profile(profile: Any) -> bool:
    return profile in ARTIFACT_PROFILES


def is_artifact_bound(session: Any) -> bool:
    """Whether ``session`` is an artifact-bound conversation: a companion, or
    an ``artifact-discuss`` row carrying a stored binding.

    Fail-closed on purpose: ANY non-null ``profile_context`` on a discuss row
    makes it bound — a malformed one is then refused by the strict parser
    rather than read as "unbound" and spawned as a plain Discuss chat."""
    if session is None:
        return False
    profile = getattr(session, "profile", None)
    if profile == ARTIFACT_COMPANION_SLUG:
        return True
    return profile == ARTIFACT_DISCUSS_SLUG and getattr(session, "profile_context", None) is not None


def validate_artifact_chat(user: Any, binding: ArtifactChatBinding) -> ArtifactChatResolution:
    """THE validator of a bound Discuss conversation. Raises
    :class:`CompanionRefused` in this order: reader cannot see the artifact
    (404) → the instance switch or the artifact's ``chat_enabled`` off (409)
    → the pin moved (409) → the pinned agent deleted (409). A restricted
    principal is refused first (``HTTPException`` 403). No version check —
    the conversation follows the head."""
    from app.chat.session_principal_guard import deny_principal

    deny_principal(user)
    pub = _resolve_readable(user, binding.artifact_id)
    if not _may_edit_working_copy(user, pub):
        _check_chat_on(pub)
    agent = _check_pin(pub, binding)  # type: ignore[arg-type]  # reads .agent_id only
    return ArtifactChatResolution(
        binding=binding,
        artifact=pub,
        agent=agent,
        agent_prompt=_pin_prompt(agent),
        pin_fingerprint=pin_fingerprint(agent),
        can_edit=_may_edit_working_copy(user, pub),
        panel=_panel_open(pub),
    )


def _panel_open(pub: dict[str, Any]) -> bool:
    from src.artifacts import agnes_working_copy

    return pub.get("status") != "trashed" and agnes_working_copy.enabled(pub)


def _may_edit_working_copy(user: Any, pub: dict[str, Any]) -> bool:
    from app.artifacts.access import at_least, effective_level

    return _panel_open(pub) and at_least(effective_level(user, pub), "manage")


def _creation_context(raw: dict[str, Any]):
    """The client's ``{artifact_id, ask: true}`` — pydantic's
    ``ValidationError`` on anything else, INCLUDING an ``agent_id``, an
    ``agent_slug`` or a ``version`` (the pin is derived server-side and the
    conversation follows the head)."""
    from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

    class _Model(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)

        artifact_id: str = Field(min_length=1, max_length=_REF_MAX)
        ask: StrictBool

    model = _Model(**raw)
    if model.ask is not True:
        raise ValidationError.from_exception_data(
            "ArtifactChatCreateContext",
            [{"type": "literal_error", "loc": ("ask",), "input": model.ask, "ctx": {"expected": "True"}}],
        )
    return model


def is_bound_discuss_request(context: Any) -> bool:
    """Whether a create-time ``profile_context`` opts into the bound
    conversation (it carries ``ask``). Anything that does is then validated
    strictly by :func:`resolve_for_discuss_creation`."""
    return isinstance(context, dict) and "ask" in context


def resolve_for_discuss_creation(context: dict[str, Any], user: Any) -> ArtifactChatResolution:
    """What ``POST /api/chat/sessions`` stores for a bound Discuss
    conversation: the pin read from ONE artifact snapshot, its fingerprint,
    and the ONE validator run exactly as every later turn runs it.
    ``ValidationError`` on a malformed context (→ ``400
    profile_context_invalid``); ``HTTPException`` 403 for a restricted
    principal; :class:`CompanionRefused` otherwise."""
    from app.chat.session_principal_guard import deny_principal

    deny_principal(user)
    ctx = _creation_context(context)
    pub = _resolve_readable(user, ctx.artifact_id)
    if not _may_edit_working_copy(user, pub):
        _check_chat_on(pub)
    pinned_id = pub.get("chat_agent_id") or None
    probe = validate_artifact_chat(
        user,
        ArtifactChatBinding(
            artifact_id=ctx.artifact_id,
            agent_id=pinned_id,
            pin_fingerprint=None if pinned_id is None else _UNSET_FINGERPRINT,
        ),
    )
    binding = dataclasses.replace(probe.binding, pin_fingerprint=probe.pin_fingerprint or None)
    return dataclasses.replace(probe, binding=binding)


def _fixed_rules() -> str:
    """The companion's fixed rules without the read-only bullet: the
    conversation keeps the Discuss persona's role-gated write tools, and a
    customization still grants nothing."""
    return f"{ARTIFACT_CHAT_FIXED_RULES_HEADING}\n\n" + FIXED_RULES_PREAMBLE + FIXED_RULES_SHARED


def _session_context(resolution: ArtifactChatResolution) -> str:
    """Identifiers only — never the title, summary or any author text."""
    ref = resolution.binding.artifact_id
    head = resolution.artifact.get("head_version")
    return (
        "## Session context\n\n"
        f"This conversation is about the artifact with id {ref} (head version {head}). "
        f"Start by reading it with `artifact_read(artifact_id={ref!r})`.\n"
    )


EDITING_RULES = """## Editing this artifact

You may change this artifact for the person you are talking with. Your changes stay private to them until they press the Publish button in the viewer; readers keep seeing the published page until then.

- Edit only with `artifact_edit`, always with `to: "working_copy"`, and only with precise operations (`replace_text`, or the block and data operations of a composed page). Never rewrite the whole page.
- Before editing, read the current text with `artifact_outline(artifact_id=..., working_copy=true)`.
- On a Markdown page use only `replace_text` with `old`: the exact text as the page shows it, on one line, outside code, links and math. For anything else, tell the person to open the editor.
- Never publish: do not call `artifact_update`, and do not call `artifact_edit` without `to: "working_copy"`. When the person wants readers to see the change, tell them to press Publish.
- After an edit, answer with the receipt's `summary` sentence, quoted as it is, and add nothing the receipt does not say. Never say "revision", "markup" or "working copy" to the person; say "your changes" and "Publish".
- When a request needs a full rewrite or a new design, say so and suggest continuing in the full chat instead of forcing it into small edits."""

READER_REFUSAL = "Only editors can change this page. You can leave a comment for {owner}."


def reader_rules(owner: str) -> str:
    name = " ".join(str(owner or "").replace('"', "").split())[:60] or "the owner"
    sentence = READER_REFUSAL.format(owner=name)
    quote = '"'
    return (
        "## Change requests\n\n"
        "You cannot change this artifact for the person you are talking with, because they cannot edit it. "
        "When they ask for a change, answer with exactly this sentence and nothing else: "
        + quote
        + sentence
        + quote
        + " Do not read the page or call any tool before answering, and do not offer anything else."
    )


READER_RULES = reader_rules("the owner")


def _owner_label(artifact: dict[str, Any]) -> str:
    owner_id = artifact.get("owner_user_id")
    if not owner_id:
        return "the owner"
    try:
        from app.artifacts.access import person_label
        from src.repositories import users_repo

        row = users_repo().get_by_id(str(owner_id))
    except Exception:
        logger.warning("artifact chat: owner of %s not readable", artifact.get("id"), exc_info=True)
        return "the owner"
    return str(person_label(row, signed_in=True, fallback="the owner")) if row else "the owner"


def render_artifact_chat_claude_md(profile: ChatProfile, resolution: ArtifactChatResolution) -> str:
    """Discuss persona → pin block (pinned and non-empty) → fixed rules →
    session context."""
    parts = [profile.claude_md.rstrip()]
    if resolution.agent is not None and resolution.agent_prompt:
        parts.append(
            _pin_block(resolution.agent, resolution.agent_prompt, rules="fixed rules of this conversation").rstrip()
        )
    parts.append(_fixed_rules().rstrip())
    if resolution.can_edit:
        parts.append(EDITING_RULES)
    elif resolution.panel:
        parts.append(reader_rules(_owner_label(resolution.artifact)))
    parts.append(_session_context(resolution).rstrip())
    return "\n\n".join(parts) + "\n"


def _validate_discuss_session(session: Any, owner: dict[str, Any] | None) -> ArtifactChatResolution:
    try:
        binding = ArtifactChatBinding.from_stored(getattr(session, "profile_context", None))
        user = _session_owner(session, owner)
        return validate_artifact_chat(user, binding)
    except CompanionRefused:
        raise
    except Exception as exc:
        logger.warning(
            "artifact chat: validation of session %s failed — refusing", getattr(session, "id", "?"), exc_info=True
        )
        raise CompanionRefused("companion_validation_failed", 409) from exc


def validate_bound_session(session: Any, owner: dict[str, Any] | None = None):
    """The persisted binding of an artifact-bound session re-validated as
    its OWN user — a companion through ``artifact_companion.validate_
    session``, a bound Discuss conversation through
    :func:`validate_artifact_chat`. Fails closed: anything that is not a
    refusal already becomes ``companion_validation_failed``."""
    from app.chat.artifact_companion import validate_session

    if getattr(session, "profile", None) == ARTIFACT_COMPANION_SLUG:
        return validate_session(session, owner)
    if not is_artifact_bound(session):
        raise CompanionRefused("artifact_chat_context_missing")
    return _validate_discuss_session(session, owner)


def resolve_bound_session(session: Any, owner: dict[str, Any] | None = None) -> tuple[ChatProfile, Any]:
    """The profile an artifact-bound session runs under, freshly validated
    and rendered from its row, plus the resolution (for the pin
    fingerprint). Raises :class:`CompanionRefused`."""
    if getattr(session, "profile", None) == ARTIFACT_COMPANION_SLUG:
        from app.chat.artifact_companion import resolve_companion

        return resolve_companion(session, owner)
    resolution = validate_bound_session(session, owner)
    base = get_profile(ARTIFACT_DISCUSS_SLUG)
    assert base is not None
    return dataclasses.replace(base, claude_md=render_artifact_chat_claude_md(base, resolution)), resolution
