"""Who an artifact's live data reaches — the audience rule in one place.

Spec §2.1: "an artifact backed by that account cannot be shared beyond those
groups; every data call re-checks current access and audience". A ``shared``
artifact runs every query under a service account whose
``artifact_audience`` an admin sets, so the question every surface asks is
the same: does the artifact's EFFECTIVE audience fit inside that list?

The effective audience is not just the grant rows. Two settings open the
document to everyone without writing a grant at all:

* ``visibility="instance"`` + ``instance_audience="everyone"`` gives every
  signed-in account read access (``app.artifacts.access.effective_level``);
* ``visibility="public"`` puts the document behind a link anyone can open.

Both therefore count as the ``Everyone`` system group. An account whose
audience names ``Everyone`` covers any sharing — the admin has already said
its data may reach every account — and that is the only way an instance-wide
or public artifact can run ``shared`` data.

Nor is it only groups. The OWNER reads the artifact with no grant at all
(``app.artifacts.access.effective_level``), so the owner is part of the
audience too: a ``shared`` artifact whose owner is outside the account's
allowed groups is refused exactly like one shared with an uncovered group —
otherwise an unshared, private artifact would have an empty audience that
every account "covers", and anyone could read a restricted account's rows by
backing their own draft with it. The other implicit reader, an Admin, is
covered by definition: god-mode already reads every table the account can.
The owner is resolved from the row and their groups from the membership
table on every call, so an ownership transfer or a membership change takes
effect at the next data call, not at the next settings write.

The sharing API, the data-settings write, the settings/visibility writes,
the reader host's data token and the main-origin data routes all call
:func:`audience_covers`; none of them derives the audience on its own.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import Enum
from typing import Any

from src.artifacts.errors import ArtifactError
from src.artifacts.session_readers import AgentOwner, BrowserReader, SessionReaders, agent_owners, session_readers

READER_SESSION_KEY = "reader_session_id"


class NotAPerson(Enum):
    COMPUTE = "compute"
    ANYONE = "anyone"


COMPUTE = NotAPerson.COMPUTE
ANYONE = NotAPerson.ANYONE

REASON_READER = "reader"
REASON_ARTIFACT = "artifact"


def data_approvals_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_data_approvals"))


def everyone_group_id() -> str:
    """The id that stands for "every account" in an audience.

    The seeded ``Everyone`` group (the everyone-grant carrier), which is what
    an admin picks to let an account serve instance-wide artifacts. When the
    group is missing the sharing sentinel stands in — no audience can name
    it, so the rule then fails closed rather than open.
    """
    from src.grant_scopes import EVERYONE_TARGET_ID, carrier_group_id

    return carrier_group_id() or EVERYONE_TARGET_ID


def reaches_everyone(artifact: dict, *, visibility: str | None = None, instance_audience: str | None = None) -> bool:
    """Whether the artifact's settings alone open it to every account.

    ``visibility`` / ``instance_audience`` override the stored values, so a
    settings write can ask about the state it is ABOUT to create.
    """
    vis = visibility if visibility is not None else artifact.get("visibility")
    aud = instance_audience if instance_audience is not None else artifact.get("instance_audience")
    return vis == "public" or (vis == "instance" and aud == "everyone")


def ended_targets(artifact_id: str) -> set[tuple[str, str]]:
    from src.request_memo import memoized

    return memoized(("artifact_ended_targets", str(artifact_id)), lambda: _ended_targets(str(artifact_id)))


def _ended_targets(artifact_id: str) -> set[tuple[str, str]]:
    from src.repositories import RequiresPostgresBackend, artifact_access_ends_repo

    try:
        rows = artifact_access_ends_repo().list_for(artifact_id)
    except RequiresPostgresBackend:
        return set()
    return {(str(r["target_kind"]), str(r["target_id"])) for r in rows if r.get("ended")}


def prefetch_ended_targets(artifact_ids: Iterable[str]) -> None:
    from src import request_memo
    from src.repositories import RequiresPostgresBackend, artifact_access_ends_repo

    if not request_memo.active():
        return
    ids = sorted({str(i) for i in artifact_ids})
    if not ids:
        return
    try:
        rows = artifact_access_ends_repo().list_for_many(ids)
    except RequiresPostgresBackend:
        rows = []
    ended: dict[str, set[tuple[str, str]]] = {i: set() for i in ids}
    for row in rows:
        if row.get("ended"):
            ended[str(row["artifact_id"])].add((str(row["target_kind"]), str(row["target_id"])))
    for artifact_id, targets in ended.items():
        request_memo.prime(("artifact_ended_targets", artifact_id), targets)


def live_reach(
    artifact: dict,
    grant_group_ids: Iterable[str] | None = None,
    grant_user_ids: Iterable[str] | None = None,
    *,
    visibility: str | None = None,
    instance_audience: str | None = None,
    inactive: set[tuple[str, str]] | None = None,
) -> dict:
    from src.artifacts.access_ends import EVERYONE, GROUP, PUBLIC_LINK, USER
    from src.grant_scopes import EVERYONE_TARGET_ID

    if inactive is None:
        inactive = ended_targets(str(artifact["id"]))
    if not inactive:
        return {
            "grant_group_ids": grant_group_ids,
            "grant_user_ids": grant_user_ids,
            "visibility": visibility,
            "instance_audience": instance_audience,
        }
    vis = visibility if visibility is not None else artifact.get("visibility")
    aud = instance_audience if instance_audience is not None else artifact.get("instance_audience")
    if vis == "public" and (PUBLIC_LINK, "") in inactive:
        vis, aud = "instance", "shared"
    everyone_out = (EVERYONE, "") in inactive
    if vis == "instance" and aud == "everyone" and everyone_out:
        aud = "shared"
    if grant_group_ids is None:
        from src.artifacts.service import service

        grant_group_ids = service().share_group_ids(str(artifact["id"]))
    if grant_user_ids is None:
        from src.repositories import artifacts_repo

        grant_user_ids = artifacts_repo().share_user_ids(str(artifact["id"]))
    everyone_ids = {EVERYONE_TARGET_ID, everyone_group_id()}
    groups = [
        g
        for g in grant_group_ids
        if g and (GROUP, str(g)) not in inactive and not (everyone_out and str(g) in everyone_ids)
    ]
    users = [u for u in grant_user_ids if (USER, str(u)) not in inactive]
    return {"grant_group_ids": groups, "grant_user_ids": users, "visibility": vis, "instance_audience": aud}


def effective_audience(
    artifact: dict,
    grant_group_ids: Iterable[str] | None = None,
    *,
    visibility: str | None = None,
    instance_audience: str | None = None,
) -> set[str]:
    """Every group the artifact currently reaches, ``Everyone`` included.

    ``grant_group_ids`` defaults to the artifact's current grants (both
    grant layers, :meth:`src.artifacts.service.ArtifactService.share_group_ids`);
    the sharing API passes the set it is about to write instead. The sharing
    sentinel ``everyone`` is normalised to :func:`everyone_group_id`.
    """
    from src.grant_scopes import EVERYONE_TARGET_ID

    if grant_group_ids is None:
        from src.artifacts.service import service

        grant_group_ids = service().share_group_ids(str(artifact["id"]))
    everyone = everyone_group_id()
    groups = {everyone if g == EVERYONE_TARGET_ID else str(g) for g in grant_group_ids if g}
    if reaches_everyone(artifact, visibility=visibility, instance_audience=instance_audience):
        groups.add(everyone)
    return groups


def audience_covers(
    artifact: dict,
    grant_group_ids: Iterable[str] | None = None,
    *,
    grant_user_ids: Iterable[str] | None = None,
    identity_user_id: str | None = None,
    data_mode: str | None = None,
    visibility: str | None = None,
    instance_audience: str | None = None,
) -> bool:
    """Whether the backing account may serve this artifact's audience.

    Only ``shared`` mode has an account to answer for; ``viewer`` runs as the
    reader and ``none`` has no data. The keyword overrides describe a state
    about to be written (a settings change) rather than the stored one.

    ``grant_user_ids`` follows the same "prospective set" convention as
    ``grant_group_ids``: ``None`` means the artifact's current direct
    (per-user) grants, ``[]`` means none, and a list is the set a caller is
    about to write.
    """
    mode = data_mode if data_mode is not None else (artifact.get("data_mode") or "none")
    if mode != "shared":
        return True
    identity = identity_user_id if identity_user_id is not None else artifact.get("data_identity_user_id")
    if not identity:
        return False
    from src.repositories import users_repo
    from src.request_memo import memoized

    audience = memoized(
        ("artifact_account_audience", str(identity)), lambda: users_repo().artifact_audience(str(identity))
    )
    if audience is None:  # not marked usable for artifacts at all
        return False
    if not owner_covered(artifact, audience):
        return False
    if uncovered_groups(
        artifact, audience, grant_group_ids, visibility=visibility, instance_audience=instance_audience
    ):
        return False
    return not uncovered_users(artifact, audience, grant_user_ids)


def live_audience_covers(artifact: dict) -> bool:
    if (artifact.get("data_mode") or "none") != "shared":
        return True
    return audience_covers(artifact, **live_reach(artifact))


def artifact_part(reach: dict) -> dict:
    return {**reach, "grant_user_ids": []}


def artifact_part_covers(artifact: dict) -> bool:
    if (artifact.get("data_mode") or "none") != "shared":
        return True
    return audience_covers(artifact, **live_reach(artifact, grant_user_ids=[]))


def readers_of(principal: Any) -> frozenset[str]:
    from app.auth.session_principal import (
        AgentPrincipal,
        ChannelPrincipal,
        DataAppViewerPrincipal,
        MonitoringPrincipal,
    )

    if isinstance(principal, tuple):
        parts = [readers_of(part) for part in principal]
        return frozenset().union(*parts) if all(parts) else frozenset()
    if isinstance(principal, BrowserReader):
        return readers_of(principal.user)
    if isinstance(principal, SessionReaders):
        return session_readers(principal.session_id)
    if isinstance(principal, AgentOwner):
        return agent_owners({principal.agent_id})
    ids: tuple[Any, ...]
    session_id = None
    if isinstance(principal, AgentPrincipal):
        ids = (principal.caller_user_id or principal.owner_user_id, principal.owner_user_id)
        session_id = principal.session_id or ""
    elif isinstance(principal, DataAppViewerPrincipal):
        ids = (principal.viewer_user_id, principal.owner_user_id)
        session_id = principal.chat_session_id
    elif isinstance(principal, ChannelPrincipal):
        ids = (principal.actor_user_id, *principal.member_user_ids)
    elif isinstance(principal, MonitoringPrincipal):
        ids = principal.member_user_ids
    elif isinstance(principal, dict):
        ids = (principal.get("id"),)
        session_id = principal.get(READER_SESSION_KEY)
    else:
        ids = ()
    if not all(ids):
        return frozenset()
    people = frozenset(str(i) for i in ids)
    if session_id is None:
        return people
    behind = session_readers(session_id)
    return people | behind if behind else frozenset()


def with_agent_owner(reader: Any, agent_id: str | None) -> Any:
    return (reader, AgentOwner(str(agent_id))) if agent_id else reader


def _person_active(user_id: str) -> bool:
    from src.repositories import users_repo
    from src.request_memo import memoized

    def compute() -> bool:
        row = users_repo().get_by_id(user_id)
        return row is not None and bool(row.get("active", True)) and not row.get("deactivated_at")

    return memoized(("artifact_person_active", user_id), compute)


def _readers_covered(artifact: dict, reader_ids: frozenset[str]) -> bool:
    if not reader_ids or not all(_person_active(uid) for uid in reader_ids):
        return False
    from src.repositories import users_repo
    from src.request_memo import memoized

    identity = str(artifact.get("data_identity_user_id") or "")
    allowed = memoized(("artifact_account_audience", identity), lambda: users_repo().artifact_audience(identity))
    return allowed is not None and not uncovered_users(artifact, allowed, sorted(reader_ids))


def _withheld(artifact: dict, reader: Any) -> str | None:
    if reader is ANYONE:
        return None if live_audience_covers(artifact) else REASON_ARTIFACT
    if not artifact_part_covers(artifact):
        return REASON_ARTIFACT
    if reader is COMPUTE:
        return None
    if _readers_covered(artifact, readers_of(reader)):
        return None
    from src.artifacts.data_approvals import approved

    return None if approved(artifact, reader) else REASON_READER


def needs_approval(artifact: dict, reader: BrowserReader) -> bool:
    return not _readers_covered(artifact, readers_of(reader))


def people_without_data(artifact: dict, user_ids: Iterable[str]) -> list[str]:
    uncovered = people_not_covered(artifact, user_ids)
    if not uncovered or not data_approvals_enabled():
        return uncovered
    from src.artifacts.data_approvals import approved_people

    held = approved_people(artifact)
    return [uid for uid in uncovered if uid not in held]


def conversation_of(principal: Any) -> tuple[str, ...] | None:
    from app.auth.session_principal import AgentPrincipal

    if isinstance(principal, AgentPrincipal):
        return (principal.session_id, principal.agent_id, principal.owner_user_id, str(principal.caller_user_id))
    if isinstance(principal, dict) and principal.get(READER_SESSION_KEY) is not None:
        return (str(principal[READER_SESSION_KEY]), str(principal.get("id")))
    return None


def all_open_to(artifact_ids: Iterable[str], principal: Any) -> bool:
    from src.repositories import artifacts_repo

    for artifact_id in artifact_ids:
        artifact = artifacts_repo().get(artifact_id)
        shared = artifact is not None and (artifact.get("data_mode") or "none") == "shared"
        if artifact is not None and shared and _withheld(artifact, principal) is not None:
            return False
    return True


def reader_open(artifact: dict, *, reader: Any) -> bool | None:
    if not data_approvals_enabled():
        return None
    if (artifact.get("data_mode") or "none") != "shared":
        return True
    return _withheld(artifact, reader) is None


def owner_covered(artifact: dict, allowed_group_ids: Iterable[str]) -> bool:
    """Whether the account's allowed groups cover the artifact's OWNER.

    The owner always reads the artifact, grant or no grant, so they are the
    one member of every audience. Covered when the list names ``Everyone``,
    when the owner belongs to one of its groups, or when the owner is an
    Admin (who reads every table the account can anyway). An artifact row
    with no owner is not covered: there is nobody to answer for, and the
    rule fails closed rather than open.
    """
    allowed = {str(g) for g in allowed_group_ids}
    if everyone_group_id() in allowed:
        return True
    owner = artifact.get("owner_user_id")
    if not owner:
        return False
    groups = _member_group_ids(str(owner))
    if allowed & groups:
        return True
    return _is_admin(groups) or _is_super_admin(str(owner))


def _member_group_ids(user_id: str) -> set[str]:
    """The groups ``user_id`` is a member of right now — the membership rows
    the authorization layer itself reads, never a session's cached claims."""
    from app.auth.access import _user_group_ids
    from src.request_memo import memoized

    return memoized(("artifact_member_group_ids", user_id), lambda: {str(g) for g in _user_group_ids(user_id)})


def _is_admin(group_ids: set[str]) -> bool:
    """Whether these memberships include the Admin system group."""
    from app.auth.access import _get_group_id_by_name
    from src.db import SYSTEM_ADMIN_GROUP

    admin = _get_group_id_by_name(SYSTEM_ADMIN_GROUP)
    return admin is not None and str(admin) in group_ids


def _is_super_admin(user_id: str) -> bool:
    from app.auth.super_admin import is_super_admin_in_mode

    return is_super_admin_in_mode(user_id)


def uncovered_groups(
    artifact: dict,
    allowed_group_ids: Iterable[str],
    grant_group_ids: Iterable[str] | None = None,
    *,
    visibility: str | None = None,
    instance_audience: str | None = None,
) -> set[str]:
    """The groups the artifact reaches that ``allowed_group_ids`` does not
    cover — empty when the account may serve everyone the artifact reaches.

    The one comparison :func:`audience_covers` enforces, exposed so the
    detail page can NAME the groups whose data is blocked instead of
    re-deriving the rule. An allowed list naming ``Everyone`` covers any
    reach; the ``Everyone`` group itself appears in the result when the
    artifact is instance-wide or public and the list does not name it.
    """
    allowed = {str(g) for g in allowed_group_ids}
    if everyone_group_id() in allowed:
        return set()
    reach = effective_audience(artifact, grant_group_ids, visibility=visibility, instance_audience=instance_audience)
    return reach - allowed


def uncovered_users(
    artifact: dict,
    allowed_group_ids: Iterable[str],
    grant_user_ids: Iterable[str] | None = None,
) -> list[str]:
    """The directly-granted user ids the account's allowed groups do not
    cover — empty when every direct grantee is reachable.

    ``grant_user_ids`` defaults to the artifact's stored direct grants
    (:meth:`src.repositories.artifacts_pg.ArtifactsPgRepository.share_user_ids`);
    the sharing PUT passes the prospective set it is about to write instead,
    same convention as :func:`uncovered_groups`. A user is covered when the
    allowed list names ``Everyone``, intersects the user's OWN groups (never
    a session's cached claims — :func:`_member_group_ids`), or the user is an
    Admin — the same three ways :func:`owner_covered` covers the owner.
    """
    allowed = {str(g) for g in allowed_group_ids}
    if everyone_group_id() in allowed:
        return []
    if grant_user_ids is None:
        from src.repositories import artifacts_repo

        grant_user_ids = artifacts_repo().share_user_ids(str(artifact["id"]))
    uncovered: list[str] = []
    for uid in grant_user_ids:
        uid = str(uid)
        groups = _member_group_ids(uid)
        if allowed & groups:
            continue
        if _is_admin(groups) or _is_super_admin(uid):
            continue
        uncovered.append(uid)
    return uncovered


def people_not_covered(artifact: dict, user_ids: Iterable[str]) -> list[str]:
    from src.repositories import users_repo

    identity = artifact.get("data_identity_user_id")
    ids = list(user_ids)
    if (artifact.get("data_mode") or "none") != "shared" or not identity or not ids:
        return []
    return uncovered_users(artifact, users_repo().artifact_audience(str(identity)) or [], ids)


def account_usable(artifact: dict) -> bool:
    from src.repositories import users_repo

    identity = artifact.get("data_identity_user_id")
    row = users_repo().get_by_id(str(identity)) if identity else None
    if not row or not row.get("active", True):
        return False
    return users_repo().artifact_audience(str(identity)) is not None


def data_blockers(artifact: dict, reach: dict) -> list[dict]:
    from src.grant_scopes import EVERYONE_TARGET_ID

    if (artifact.get("data_mode") or "none") != "shared":
        return []
    if not account_usable(artifact):
        return [{"kind": "account", "id": None, "name": None}]
    gap = audience_gap(artifact, **reach)
    everyone = everyone_group_id()
    granted = {everyone if g == EVERYONE_TARGET_ID else str(g) for g in reach.get("grant_group_ids") or ()}
    visibility = reach.get("visibility") if reach.get("visibility") is not None else artifact.get("visibility")
    audience = reach.get("instance_audience")
    audience = audience if audience is not None else artifact.get("instance_audience")
    out: list[dict] = []
    for group in gap["uncovered_groups"]:
        if group["group_id"] != everyone:
            out.append({"kind": "group", "id": group["group_id"], "name": group["name"]})
            continue
        if everyone in granted or (visibility == "instance" and audience == "everyone"):
            out.append({"kind": "everyone", "id": None, "name": None})
        if visibility == "public":
            out.append({"kind": "public_link", "id": None, "name": None})
    if gap["owner_uncovered"]:
        out.append({"kind": "owner", "id": None, "name": None})
    if not data_approvals_enabled():
        out += [{"kind": "person", "id": p["user_id"], "name": p["name"]} for p in gap["uncovered_people"]]
    return out


def require_audience(artifact: dict, *, reader: Any, status_code: int = 409) -> None:
    if (artifact.get("data_mode") or "none") != "shared":
        return
    approvals = data_approvals_enabled()
    reason = _withheld(artifact, reader if approvals else ANYONE)
    if reason is None:
        return
    if reason == REASON_READER:
        raise ArtifactError(
            "audience_exceeded",
            status_code,
            "the live data of this artifact is not open to you",
            hint="ask the artifact's owner; through an agent, a channel or an app it must be open to everyone "
            "who can see the answer",
            extra={"reason": reason},
        )
    raise ArtifactError(
        "audience_exceeded",
        status_code,
        "this artifact is shared beyond what its backing account may serve",
        hint="narrow the sharing, or ask an admin to widen the account's artifact audience "
        "(it must also cover the artifact's owner)",
        extra={"reason": reason} if approvals else None,
    )


def audience_gap(
    artifact: dict,
    grant_group_ids: Iterable[str] | None = None,
    *,
    grant_user_ids: Iterable[str] | None = None,
    identity_user_id: str | None = None,
    visibility: str | None = None,
    instance_audience: str | None = None,
    owner_user_id: str | None = None,
    name_people: bool = True,
) -> dict:
    """WHO the backing account does not cover — the body an
    ``audience_exceeded`` refusal carries, so the person refused can act.

    ``uncovered_groups`` is ``[{group_id, name}]`` (``Everyone`` when a
    public or instance-wide link is what reaches past the account);
    ``uncovered_people`` is ``[{user_id, name}]`` — named only when
    ``name_people`` (the owner or an Admin asks, same rule as the detail
    page's People list), otherwise ``uncovered_people_count``;
    ``owner_uncovered`` says the owner themself is outside it. Same
    overrides as :func:`audience_covers`. Never an email.
    """
    from app.auth.group_sources import group_labels
    from src.repositories import user_groups_repo, users_repo

    identity = identity_user_id or artifact.get("data_identity_user_id")
    audience = (users_repo().artifact_audience(str(identity)) if identity else None) or []
    subject = {**artifact, "owner_user_id": owner_user_id} if owner_user_id else artifact
    group_ids = uncovered_groups(
        subject, audience, grant_group_ids, visibility=visibility, instance_audience=instance_audience
    )
    everyone = everyone_group_id()
    names = {str(g["id"]): group_labels.group_label(g) for g in user_groups_repo().list_all()} if group_ids else {}
    groups = sorted(
        ({"group_id": g, "name": "Everyone" if g == everyone else names.get(g, g)} for g in group_ids),
        key=lambda g: str(g["name"]).lower(),
    )
    user_ids = uncovered_users(subject, audience, grant_user_ids)
    out: dict = {"uncovered_groups": groups, "owner_uncovered": not owner_covered(subject, audience)}
    if name_people:
        info = users_repo().get_info_by_ids(user_ids) if user_ids else {}
        out["uncovered_people"] = [{"user_id": uid, "name": (info.get(uid) or {}).get("name")} for uid in user_ids]
    else:
        out["uncovered_people_count"] = len(user_ids)
    return out


def audience_hint(gap: dict, *, first_option: str | None = None) -> str:
    """The three ways out of an ``audience_exceeded``, naming who is not
    covered: take their access away, have an admin widen the account, or
    stop borrowing the account (per-reader data)."""
    who = [str(g["name"]) for g in gap.get("uncovered_groups") or []]
    people = gap.get("uncovered_people")
    if people:
        who += [str(p.get("name") or "a person") for p in people]
    elif gap.get("uncovered_people_count"):
        n = int(gap["uncovered_people_count"])
        who.append(f"{n} {'person' if n == 1 else 'people'} shared with directly")
    if gap.get("owner_uncovered"):
        who.append("the owner")
    lead = (
        "The service account that fetches this artifact's live data may not serve "
        + (", ".join(who) if who else "everyone it is shared with")
        + ". "
    )
    first = first_option or "remove those grants (Share → Remove)"
    return (
        lead + f"To fix it: {first}; or ask an admin to widen the service account's artifact audience "
        "(Admin → Service accounts); or switch live data to per-reader (viewer) mode, "
        "where each reader sees only their own data."
    )


def audience_exceeded(message: str, gap: dict, *, first_option: str | None = None, status_code: int = 409):
    """An ``audience_exceeded`` :class:`ArtifactError` that explains itself —
    ``gap`` from :func:`audience_gap` rides in the body."""
    return ArtifactError(
        "audience_exceeded",
        status_code,
        message,
        hint=audience_hint(gap, first_option=first_option),
        extra=gap,
    )
