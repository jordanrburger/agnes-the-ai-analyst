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

from src.artifacts.errors import ArtifactError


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

    audience = users_repo().artifact_audience(str(identity))
    if audience is None:  # not marked usable for artifacts at all
        return False
    if not owner_covered(artifact, audience):
        return False
    if uncovered_groups(
        artifact, audience, grant_group_ids, visibility=visibility, instance_audience=instance_audience
    ):
        return False
    return not uncovered_users(artifact, audience, grant_user_ids)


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
    return _is_admin(groups)


def _member_group_ids(user_id: str) -> set[str]:
    """The groups ``user_id`` is a member of right now — the membership rows
    the authorization layer itself reads, never a session's cached claims."""
    from app.auth.access import _user_group_ids

    return {str(g) for g in _user_group_ids(user_id)}


def _is_admin(group_ids: set[str]) -> bool:
    """Whether these memberships include the Admin system group."""
    from app.auth.access import _get_group_id_by_name
    from src.db import SYSTEM_ADMIN_GROUP

    admin = _get_group_id_by_name(SYSTEM_ADMIN_GROUP)
    return admin is not None and str(admin) in group_ids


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
        if _is_admin(groups):
            continue
        uncovered.append(uid)
    return uncovered


def require_audience(artifact: dict, *, status_code: int = 409) -> None:
    """Raise ``audience_exceeded`` unless the backing account covers the
    artifact's current audience — the check every data call makes."""
    if not audience_covers(artifact):
        raise ArtifactError(
            "audience_exceeded",
            status_code,
            "this artifact is shared beyond what its backing account may serve",
            hint="narrow the sharing, or ask an admin to widen the account's artifact audience "
            "(it must also cover the artifact's owner)",
        )
