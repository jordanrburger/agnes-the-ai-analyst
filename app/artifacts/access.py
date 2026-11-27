"""Who may do what to an artifact — spec §7 in one place.

Roles (product names, Google-Docs style, 2026-09-23) over the STORED level
values, which never changed:

========== ============== ================================================
role       stored level   may
========== ============== ================================================
Reader     ``read``       read
Commenter  ``contribute`` read + comment
Editor     ``manage``     publish versions, change settings, moderate
                          comments (mark addressed / dismiss / reopen)
========== ============== ================================================

The owner and Admins are full Editors. Wherever a level is GIVEN (REST,
CLI, MCP) the role names are accepted too, case-insensitively —
:func:`normalize_level` is the one parser.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from fastapi import Depends, HTTPException, Path, Request

from app.auth.dependencies import get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES

LEVEL_ORDER: tuple[str, ...] = ("read", "contribute", "manage", "owner", "admin")

#: The product name of each stored level — what every UI, doc and CLI line
#: says. The stored values are the dict keys.
ROLE_NAMES: dict[str, str] = {
    "read": "Reader",
    "contribute": "Commenter",
    "manage": "Editor",
    "owner": "Owner",
    "admin": "Admin",
}

NARROWED_ADMIN_MESSAGE = (
    "This credential reads artifacts like any analyst, so its Admin level does not apply here. "
    "Use a browser session or a full-surface personal token."
)
NARROWED_ADMIN_CLI_MESSAGE = (
    "This CLI sign-in reads artifacts like any analyst, so its Admin level does not apply here. "
    "Run `agnes auth elevate` for one hour of full admin access, or use a browser session."
)


def narrowed_admin_message(user: Any) -> str:
    if isinstance(user, dict) and user.get("token_type") == "pat":
        return NARROWED_ADMIN_CLI_MESSAGE
    return NARROWED_ADMIN_MESSAGE


#: The grantable levels, and the role names accepted for them.
GRANTABLE_LEVELS: tuple[str, ...] = ("read", "contribute", "manage")
LEVEL_ALIASES: dict[str, str] = {"reader": "read", "commenter": "contribute", "editor": "manage"}


def normalize_level(value: object) -> str | None:
    """A grantable stored level from a stored value or a role name
    (``Reader``/``Commenter``/``Editor``, any case), else ``None``."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    key = LEVEL_ALIASES.get(key, key)
    return key if key in GRANTABLE_LEVELS else None


def role_name(level: str | None) -> str | None:
    return ROLE_NAMES.get(level or "")


def _rank(level: str | None) -> int:
    return LEVEL_ORDER.index(level) if level in LEVEL_ORDER else -1


def at_least(level: str | None, required: str) -> bool:
    return _rank(level) >= _rank(required)


def human_id(user: Any) -> str:
    from app.auth.session_principal import AgentPrincipal, ChannelAnswerPrincipal, DataAppViewerPrincipal

    if isinstance(user, AgentPrincipal):
        return str(user.caller_user_id or user.owner_user_id)
    if isinstance(user, DataAppViewerPrincipal):
        return str(user.viewer_user_id)
    if isinstance(user, ChannelAnswerPrincipal):
        return str(user.participant_user_ids[0])
    return str(user["id"])


def require_person(user: Any) -> str:
    """The signed-in person's id, or ``403 principal_not_supported`` for a
    restricted principal (agent / data-app viewer credential).

    For the surfaces that act as, or on the private state of, the PERSON —
    their design systems, their private tags — which a principal's intersection cannot express."""
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "principal_not_supported",
                "message": "this action needs a person's own credential, not an agent one",
            },
        )
    return human_id(user)


def real_person(user: Any) -> str | None:
    return None if isinstance(user, PRINCIPAL_TYPES) else human_id(user)


UNKNOWN_PERSON = "Unknown author"


def person_label(person: dict | None, *, signed_in: bool, fallback: str | None = UNKNOWN_PERSON) -> str | None:
    row = person or {}
    if row.get("name"):
        return str(row["name"])
    if signed_in and row.get("email"):
        return str(row["email"])
    return fallback


def artifacts_enabled() -> bool:
    from app.instance_config import artifacts_config

    return bool(artifacts_config().get("enabled"))


def ensure_artifacts_enabled() -> None:
    if not artifacts_enabled():
        raise HTTPException(status_code=404, detail={"error": "artifacts_disabled"})


def require_artifacts_enabled(user: Any = Depends(get_current_user)) -> None:
    ensure_artifacts_enabled()


def _is_admin(user: Any) -> bool:
    return (not isinstance(user, PRINCIPAL_TYPES)) and bool(user.get("is_admin"))


def _group_ids(user_id: str) -> list[str]:
    from app.auth.access import _user_group_ids

    return sorted(_user_group_ids(user_id))


def _reaches_everyone(user_id: str) -> bool:
    from app.auth.access import _reaches_everyone_scope

    return _reaches_everyone_scope(user_id)


def _instant_passed(value: Any) -> bool:
    from datetime import UTC, datetime

    if value is None:
        return False
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment <= datetime.now(UTC)


def _target_ended(artifact: dict, flag: str, at_key: str, kind: str) -> bool:
    if artifact.get(flag) is True:
        return True
    if _instant_passed(artifact.get(at_key)):
        return True
    if artifact.get(flag) is False and at_key in artifact:
        return False
    from src.repositories import RequiresPostgresBackend, artifact_access_ends_repo

    if not artifact.get("id"):
        return False
    try:
        return bool(artifact_access_ends_repo().is_ended(str(artifact["id"]), kind))
    except RequiresPostgresBackend:
        return False


def access_end_rows(artifact_id: str) -> list[dict]:
    from src.repositories import RequiresPostgresBackend, artifact_access_ends_repo

    try:
        return artifact_access_ends_repo().list_for(artifact_id)
    except RequiresPostgresBackend:
        return []


def public_link_ended(artifact: dict) -> bool:
    return _target_ended(artifact, "public_link_ended", "public_link_ends_at", "public_link")


def everyone_ended(artifact: dict) -> bool:
    return _target_ended(artifact, "everyone_ended", "everyone_ends_at", "everyone")


def public_link_active(artifact: dict) -> bool:
    return artifact.get("visibility") == "public" and not public_link_ended(artifact)


def everyone_column_active(artifact: dict) -> bool:
    return (
        artifact.get("visibility") == "instance"
        and artifact.get("instance_audience") == "everyone"
        and not everyone_ended(artifact)
    )


def _read_grant_matches(artifact_id: str, group_ids: list[str], *, include_everyone: bool) -> bool:
    from src.repositories import artifacts_repo

    return artifacts_repo().has_read_grant(artifact_id, group_ids, include_everyone=include_everyone)


def _level_for_groups(artifact_id: str, group_ids: list[str]) -> str | None:
    from src.repositories import artifacts_repo

    return artifacts_repo().level_for_groups(artifact_id, group_ids)


def _level_for_user(artifact_id: str, user_id: str) -> str | None:
    from src.repositories import artifacts_repo

    return artifacts_repo().user_level(artifact_id, user_id)


def restricted_principal_scope(user: Any) -> tuple[list[str], str | None] | None:
    """For a restricted principal, ``(artifact ids in its intersection,
    its agent id or None)``; ``None`` for a person.

    The list query (``ArtifactsPgRepository.list_view``) narrows by exactly
    this, so the list and :func:`effective_level` answer the same rule."""
    if not isinstance(user, PRINCIPAL_TYPES):
        return None
    from app.auth.session_principal import AgentPrincipal

    intersection: dict[str, frozenset[str]] = getattr(user, "intersection", {})
    ids = sorted(intersection.get("artifact", frozenset()))
    return ids, (str(user.agent_id) if isinstance(user, AgentPrincipal) else None)


def _principal_level(principal: Any, artifact: dict) -> str | None:
    """A restricted principal's level: never the person it acts for.

    Same authority as ``require_resource_access`` gives it on every other
    resource family — membership in its live ``intersection`` (``read``;
    a grant row carries no Commenter/Editor level into it) — plus one thing
    only an agent has: it OWNS what it published itself for this person
    (``created_by_agent_id``), which is how an agent updates its own
    artifact. No ownership, group levels, instance-wide visibility or Admin
    of the human behind it (review #4)."""
    from app.auth.session_principal import AgentPrincipal

    if (
        isinstance(principal, AgentPrincipal)
        and not principal.channel_answer
        and artifact.get("created_by_agent_id")
        and str(artifact["created_by_agent_id"]) == str(principal.agent_id)
        and artifact["owner_user_id"] == human_id(principal)
    ):
        return "owner"
    if artifact["id"] in principal.intersection.get("artifact", frozenset()):
        return "read"
    return None


def effective_level(user: Any, artifact: dict) -> str | None:
    """The caller's level on ``artifact``, or ``None`` when they cannot see it.

    A TRASHED artifact is visible to its owner and Admins only (PR #2969
    decision 4): every other level — a grant, a role, instance-wide
    visibility — answers ``None``, so each route that resolves an artifact
    through here (and ``require_artifact_level``) 404s it uniformly, and
    ``ArtifactsPgRepository.list_view`` applies the same rule to lists.
    """
    if artifact.get("import_state") or brain_page_off(artifact):
        return None
    level = _brain_level(user, artifact) if _is_brain(artifact) else _live_level(user, artifact)
    if artifact.get("status") == "trashed" and level not in ("owner", "admin"):
        return None
    return level


def _is_brain(artifact: dict) -> bool:
    from app.auth.system_users import is_brain_artifact

    return is_brain_artifact(artifact)


def brain_page_off(artifact: dict) -> bool:
    if not _is_brain(artifact):
        return False
    from src.brain_pages.sync import enabled

    return not enabled()


def _brain_owner(user: Any, artifact: dict) -> bool:
    return not isinstance(user, PRINCIPAL_TYPES) and artifact["owner_user_id"] == human_id(user)


def _brain_level(user: Any, artifact: dict) -> str | None:
    from src.brain_pages.access import brain_key_of, brain_read

    if _brain_owner(user, artifact):
        return "owner"
    key = brain_key_of(str(artifact["id"]))
    return "read" if key is not None and brain_read(user, key) else None


def effective_levels(user: Any, artifacts: dict[str, dict], *, repo: Any = None) -> dict[str, str | None]:
    if isinstance(user, PRINCIPAL_TYPES) or admin_sees_every_artifact(user):
        return {key: effective_level(user, artifact) for key, artifact in artifacts.items()}
    if repo is None:
        from src.repositories import artifacts_repo

        repo = artifacts_repo()
    uid = human_id(user)
    reach = _reaches_everyone(uid)
    grants = repo.levels_for_artifacts(list(artifacts), uid, _group_ids(uid), include_everyone=reach)
    brains: frozenset[str] | None = None
    levels: dict[str, str | None] = {}
    for key, artifact in artifacts.items():
        if artifact.get("import_state") or brain_page_off(artifact):
            levels[key] = None
        elif artifact["owner_user_id"] == uid:
            levels[key] = "owner"
        elif artifact.get("status") == "trashed":
            levels[key] = None
        elif _is_brain(artifact):
            if brains is None:
                from src.brain_pages.access import readable_brain_ids

                brains = readable_brain_ids(user)
            levels[key] = "read" if str(artifact["id"]) in brains else None
        else:
            levels[key] = grants.get(key) or ("read" if reach and everyone_column_active(artifact) else None)
    return levels


def locked_level_reader(user: Any) -> Callable[[dict, Any], str | None]:
    if isinstance(user, PRINCIPAL_TYPES):
        return lambda artifact, conn: effective_level(user, artifact)
    if admin_sees_every_artifact(user):

        def admin_level(artifact: dict, conn: Any) -> str | None:
            if _is_brain(artifact):
                return effective_level(user, artifact)
            return None if artifact.get("import_state") else "admin"

        return admin_level
    uid = human_id(user)

    def level(artifact: dict, conn: Any) -> str | None:
        if artifact.get("import_state") or brain_page_off(artifact):
            return None
        if _is_brain(artifact):
            return effective_level(user, artifact)
        if artifact["owner_user_id"] == uid:
            return "owner"
        if artifact.get("status") == "trashed":
            return None
        from app.auth.access import reaches_everyone_from_row
        from src.repositories import artifacts_repo

        facts = artifacts_repo().grant_facts_in(conn, artifact["id"], uid)
        reach = reaches_everyone_from_row(facts["user_row"])
        granted = facts["group_level"]
        if not granted and (facts["read_by_group"] or (reach and facts["read_by_everyone"])):
            granted = "read"
        if not granted and reach and everyone_column_active(artifact):
            granted = "read"
        if granted == "manage":
            return granted
        if _rank(facts["user_level"]) > _rank(granted):
            return facts["user_level"]
        return granted

    return level


def readable_artifact_ids(user: Any) -> frozenset[str] | None:
    from app.auth.elevation import admin_reach
    from src.repositories import artifacts_repo

    from src.brain_pages.access import readable_brain_ids

    restricted = restricted_principal_scope(user)
    if restricted is not None:
        ids, agent_id = restricted
        owner_id = human_id(user) if agent_id else None
        repo = artifacts_repo()
        brains = readable_brain_ids(user)
        granted = set(ids) - set(repo.ids_with_origin("brain"))
        return frozenset(repo.live_ids_for_principal(sorted(granted | brains), agent_id, owner_id))
    if admin_sees_every_artifact(user) and admin_reach(user):
        repo = artifacts_repo()
        hidden = set(repo.ids_with_origin("brain")) - readable_brain_ids(user)
        return frozenset(repo.ids_except(hidden)) if hidden else None
    uid = human_id(user)
    return frozenset(
        artifacts_repo().reachable_ids_for_user(
            uid, _group_ids(uid), include_everyone=_reaches_everyone(uid), brain_ids=readable_brain_ids(user)
        )
    )


def admin_sees_every_artifact(user: Any) -> bool:
    from app.auth.super_admin import admin_reaches_private_content
    from src.rbac import _credential_surface

    return _is_admin(user) and _credential_surface(user) == "all" and admin_reaches_private_content(user)


def admin_level_withheld(user: Any) -> bool:
    from app.auth.super_admin import admin_reaches_private_content

    return _is_admin(user) and not admin_reaches_private_content(user)


def admin_level_narrowed(user: Any) -> bool:
    from src.rbac import _credential_surface

    return _is_admin(user) and _credential_surface(user) != "all"


_OWNER_ONLY_MESSAGE = "Only the artifact's owner can do this."
_OWNER_ONLY_HINT = "Ask the artifact's owner to do it."


def _insufficient_level(user: Any, required: str, message: str | None = None, hint: str | None = None) -> HTTPException:
    if admin_level_withheld(user):
        from app.auth.super_admin import super_admin_refusal

        return super_admin_refusal(
            "With super admin mode on, only a super admin has the admin level on someone else's artifact. "
            "Ask its owner or a super admin.",
            required=required,
        )
    if admin_level_narrowed(user):
        return HTTPException(
            status_code=403,
            detail={"error": "insufficient_level", "required": required, "message": narrowed_admin_message(user)},
        )
    if required == "owner":
        message, hint = message or _OWNER_ONLY_MESSAGE, hint or _OWNER_ONLY_HINT
    detail: dict[str, Any] = {"error": "insufficient_level", "required": required}
    if message:
        detail["message"] = message
    if hint:
        detail["hint"] = hint
    return HTTPException(status_code=403, detail=detail)


def _live_level(user: Any, artifact: dict) -> str | None:
    if isinstance(user, PRINCIPAL_TYPES):
        return _principal_level(user, artifact)
    if admin_sees_every_artifact(user):
        return "admin"
    return _person_level(user, artifact)


def _person_level(user: Any, artifact: dict) -> str | None:
    uid = human_id(user)
    if artifact["owner_user_id"] == uid:
        return "owner"
    groups = _group_ids(uid)
    reach = _reaches_everyone(uid)
    granted = _level_for_groups(artifact["id"], groups)
    if not granted and _read_grant_matches(artifact["id"], groups, include_everyone=reach):
        granted = "read"
    if not granted and reach and everyone_column_active(artifact):
        granted = "read"
    if granted == "manage":
        # A direct grant is capped at GRANTABLE_LEVELS (read/contribute/
        # manage), the same ceiling as a group grant — it can never beat an
        # already-"manage" result, so skip the query.
        return granted
    user_granted = _level_for_user(artifact["id"], uid)
    if _rank(user_granted) > _rank(granted):
        return user_granted
    return granted


def resolve_agent_artifact(ref: str) -> dict | None:
    """The artifact an agent read surface was addressed by: ``ref`` as the
    internal id first, else as a share id. Which one matched matters —
    :func:`agent_read_level` opens a public link only for the share id."""
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    return repo.get(ref) or repo.get_by_share_id(ref)


def agent_read_level(user: Any, artifact: dict, ref: str) -> str | None:
    """The caller's level for the agent read surfaces (Ask Agnes in Artifacts:
    ``GET /api/artifacts/{ref}/content``, ``.../data/{name}``, the
    ``artifact-discuss`` chat context, and the reader menu's "Discuss in
    Agnes" link), for an artifact the caller addressed as ``ref``.

    :func:`effective_level`, raised to ``read`` for exactly the reader the
    reader host already lets in through a public link
    (``app/artifacts/reader_auth.py::reader_level``): a plain signed-in
    person who addressed a ``public`` artifact by its CURRENT share id,
    while ``artifacts.external_access`` is not ``deny``. Narrower than
    ``reader_level`` on purpose:

    - only the current share id opens the link, never the internal id —
      the id outlives a link rotation (it is in URLs, data tokens,
      responses), and "Rotate link" must cut every link-holder off here as
      it does on the reader host;
    - a restricted principal (agent / data-app viewer) keeps
      :func:`effective_level` alone — its authority is its intersection,
      never the open web's;
    - a trashed artifact is served by no reader route, so it opens nothing;
    - a password-protected public link stays gated by its unlock on the
      reader host — the main origin never bypasses it.
    """
    level = effective_level(user, artifact)
    if level is not None or isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
        return level
    if not ref or ref != artifact.get("share_id"):
        return None
    from src.artifacts.secrets import password_active

    if public_link_active(artifact) and artifact.get("status") != "trashed" and not password_active(artifact):
        from app.instance_config import artifacts_config

        if artifacts_config().get("external_access") != "deny":
            return "read"
    return None


_RESOLVED_WORDS_TTL_S = 600.0
_RESOLVED_WORDS_MAX = 4096
_resolved_words: OrderedDict[tuple[str, str], tuple[float, str]] = OrderedDict()
_resolved_words_lock = threading.Lock()


def _remembered_share_id(key: tuple[str, str]) -> str | None:
    with _resolved_words_lock:
        hit = _resolved_words.get(key)
        if hit is None:
            return None
        if hit[0] <= time.monotonic():
            _resolved_words.pop(key, None)
            return None
        _resolved_words.move_to_end(key)
        return hit[1]


def _remember_share_id(key: tuple[str, str], share_id: str) -> None:
    with _resolved_words_lock:
        _resolved_words[key] = (time.monotonic() + _RESOLVED_WORDS_TTL_S, share_id)
        _resolved_words.move_to_end(key)
        while len(_resolved_words) > _RESOLVED_WORDS_MAX:
            _resolved_words.popitem(last=False)


def ref_token(ref: str, user: Any, *, client_ip: str | None = None) -> str:
    from src.artifacts.refs import ArtifactRefError, link_origin, parse_artifact_ref

    kind, token = parse_artifact_ref(ref)
    if kind != "words":
        return token
    from app.artifacts import link_throttle
    from app.auth.public_url import shareable_origin
    from src.repositories import artifacts_repo

    if link_origin(ref) != link_origin(shareable_origin() or ""):
        raise ArtifactRefError(f"{ref!r} is a readable link of another instance")
    if user is None:
        raise ArtifactRefError(f"{ref!r} needs a signed-in caller")
    key = (human_id(user), token)
    remembered = _remembered_share_id(key)
    if remembered is not None:
        return remembered
    if not link_throttle.admit_now(user, client_ip):
        raise ArtifactRefError(f"{ref!r} was not looked up: too many readable link lookups")
    pub = artifacts_repo().get_by_link_words(token)
    if pub is None:
        raise ArtifactRefError(f"{ref!r} is not a readable link of an artifact")
    share_id = str(pub["share_id"])
    _remember_share_id(key, share_id)
    return share_id


def sandbox_read_level(user: Any, artifact: dict, ref: str) -> str | None:
    from app.chat.workspace_prompt import sandbox_reader

    return agent_read_level(sandbox_reader(user) if isinstance(user, dict) else user, artifact, ref)


def require_agent_read_level(required: str):
    """:func:`require_artifact_level` for the agent read surfaces: the same
    ``(user, artifact, level)`` contract and the same 404 existence non-leak,
    but the path segment may be the internal id OR the share id
    (:func:`resolve_agent_artifact`), and the level is
    :func:`agent_read_level`'s. Every other route keeps
    :func:`require_artifact_level` and its narrower rule."""

    def _dep(request: Request, user: Any = Depends(get_current_user)):
        ref = request.path_params["artifact_id"]
        pub = resolve_agent_artifact(ref)
        level = agent_read_level(user, pub, ref) if pub else None
        if pub is None or level is None:
            raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
        if not at_least(level, required):
            raise HTTPException(status_code=403, detail={"error": "insufficient_level", "required": required})
        return user, pub, level

    _dep.__qualname__ = f"require_agent_read_level.<locals>._dep[{required}]"
    return _dep


def may_comment(level: str | None, artifact: dict) -> bool:
    """Commenters and Editors always; everyone else who can open the artifact
    only while "Anyone who can open it may comment" (``comments_open``) is on.
    ``level`` is ``None`` for a caller with no identity, who never may."""
    if level is None:
        return False
    if at_least(level, "contribute"):
        return True
    return bool(artifact.get("comments_open", True))


def may_see_all_comments(level: str | None, artifact: dict) -> bool:
    """Editors always; everyone else only while "Comments are visible to
    everyone who can open it" (``comments_visible``) is on — otherwise they
    see only the threads they started."""
    return at_least(level, "manage") or bool(artifact.get("comments_visible", True))


def audience_ok(artifact: dict, group_ids: list[str] | None = None, user_ids: list[str] | None = None) -> bool:
    """Whether the artifact's backing account may still serve this sharing.

    Thin alias of :func:`src.artifacts.audience.audience_covers`, the one
    definition of the rule: the artifact's EFFECTIVE audience — its grant
    groups (``group_ids``, or the current grants when omitted) plus its
    directly-granted people (``user_ids``, or the current direct grants when
    omitted) plus the ``Everyone`` group when ``instance``/``everyone`` or
    ``public`` visibility opens it to every account — must fit inside the
    ``shared`` backing account's ``artifact_audience``. ``viewer`` and
    ``none`` modes have no account to answer for and always pass.
    """
    from src.artifacts.audience import audience_covers

    return audience_covers(artifact, group_ids, grant_user_ids=user_ids)


def require_artifact_level(required: str, *, message: str | None = None, hint: str | None = None):
    """Dependency factory: ``(user, artifact, level)`` or 404/403.

    404 (never 403) when the caller cannot see the artifact at all — the
    same existence non-leak rule as ``app/api/sharing.py``."""

    def _dep(request: Request, artifact_id: str = Path(), user: Any = Depends(get_current_user)):
        from src.repositories import artifacts_repo

        pub = artifacts_repo().get(artifact_id)
        level = effective_level(user, pub) if pub else None
        if pub is None or level is None:
            raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
        if not at_least(level, required):
            raise _insufficient_level(user, required, message, hint)
        return user, pub, level

    _dep.__qualname__ = f"require_artifact_level.<locals>._dep[{required}]"
    return _dep
