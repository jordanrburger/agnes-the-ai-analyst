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

The sharing API, the data-settings write, the settings/visibility writes,
the reader host's data token and the main-origin data routes all call
:func:`audience_covers`; none of them derives the audience on its own.
"""

from __future__ import annotations

from collections.abc import Iterable

from src.artifacts.errors import PublicationError


def everyone_group_id() -> str:
    """The id that stands for "every account" in an audience.

    The seeded ``Everyone`` group (the everyone-grant carrier), which is what
    an admin picks to let an account serve instance-wide artifacts. When the
    group is missing the sharing sentinel stands in — no audience can name
    it, so the rule then fails closed rather than open.
    """
    from src.grant_scopes import EVERYONE_TARGET_ID, carrier_group_id

    return carrier_group_id() or EVERYONE_TARGET_ID


def reaches_everyone(publication: dict, *, visibility: str | None = None, instance_audience: str | None = None) -> bool:
    """Whether the artifact's settings alone open it to every account.

    ``visibility`` / ``instance_audience`` override the stored values, so a
    settings write can ask about the state it is ABOUT to create.
    """
    vis = visibility if visibility is not None else publication.get("visibility")
    aud = instance_audience if instance_audience is not None else publication.get("instance_audience")
    return vis == "public" or (vis == "instance" and aud == "everyone")


def effective_audience(
    publication: dict,
    grant_group_ids: Iterable[str] | None = None,
    *,
    visibility: str | None = None,
    instance_audience: str | None = None,
) -> set[str]:
    """Every group the artifact currently reaches, ``Everyone`` included.

    ``grant_group_ids`` defaults to the artifact's current grants (both
    grant layers, :meth:`src.artifacts.service.PublicationService.share_group_ids`);
    the sharing API passes the set it is about to write instead. The sharing
    sentinel ``everyone`` is normalised to :func:`everyone_group_id`.
    """
    from src.grant_scopes import EVERYONE_TARGET_ID

    if grant_group_ids is None:
        from src.artifacts.service import service

        grant_group_ids = service().share_group_ids(str(publication["id"]))
    everyone = everyone_group_id()
    groups = {everyone if g == EVERYONE_TARGET_ID else str(g) for g in grant_group_ids if g}
    if reaches_everyone(publication, visibility=visibility, instance_audience=instance_audience):
        groups.add(everyone)
    return groups


def audience_covers(
    publication: dict,
    grant_group_ids: Iterable[str] | None = None,
    *,
    identity_user_id: str | None = None,
    data_mode: str | None = None,
    visibility: str | None = None,
    instance_audience: str | None = None,
) -> bool:
    """Whether the backing account may serve this artifact's audience.

    Only ``shared`` mode has an account to answer for; ``viewer`` runs as the
    reader and ``none`` has no data. The keyword overrides describe a state
    about to be written (a settings change) rather than the stored one.
    """
    mode = data_mode if data_mode is not None else (publication.get("data_mode") or "none")
    if mode != "shared":
        return True
    identity = identity_user_id if identity_user_id is not None else publication.get("data_identity_user_id")
    if not identity:
        return False
    from src.repositories import users_repo

    audience = users_repo().artifact_audience(str(identity))
    if audience is None:  # not marked usable for artifacts at all
        return False
    return not uncovered_groups(
        publication, audience, grant_group_ids, visibility=visibility, instance_audience=instance_audience
    )


def uncovered_groups(
    publication: dict,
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
    reach = effective_audience(publication, grant_group_ids, visibility=visibility, instance_audience=instance_audience)
    return reach - allowed


def require_audience(publication: dict, *, status_code: int = 409) -> None:
    """Raise ``audience_exceeded`` unless the backing account covers the
    artifact's current audience — the check every data call makes."""
    if not audience_covers(publication):
        raise PublicationError(
            "audience_exceeded",
            status_code,
            "this artifact is shared beyond what its backing account may serve",
            hint="narrow the sharing, or ask an admin to widen the account's artifact audience",
        )
