"""The artifact detail page's "Who sees what" card.

Three questions an owner could not answer from the page before (PO
feedback, 2026-09-23): who can open this artifact, with whose access are
its numbers fetched, and do those two agree. The answer is computed here,
server-side, in plain language.

Split in two on purpose:

* :func:`compose_reach_summary` is pure — resolved names in, sentences out —
  so every reach x data combination is a table-driven unit test;
* :func:`reach_summary_for` resolves those names for one artifact. The
  audience gap comes from :func:`src.artifacts.audience.uncovered_groups`,
  the same comparison :func:`~src.artifacts.audience.audience_covers`
  enforces on every data call, so the card can never tell an owner "OK"
  while the data routes refuse.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_MANAGE_LEVELS = ("manage", "owner", "admin")
# Who may see individual grantees named — the same viewers the page shows its
# owner-only People list to. Everyone else gets a count (PR #2961 review).
NAMES_PEOPLE_LEVELS = ("owner", "admin")


def _people_count(n: int) -> str:
    return f"{n} person shared directly" if n == 1 else f"{n} people shared directly"


def _join(names: list[str]) -> str:
    return ", ".join(names)


def _and_join(names: list[str]) -> str:
    """Natural-language join: ``"A"`` / ``"A and B"`` / ``"A, B and C"``."""
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def compose_reach_summary(
    *,
    visibility: str,
    instance_audience: str,
    shared_with: list[dict],
    has_password: bool,
    external_denied: bool,
    instance_name: str,
    viewer_level: str,
    viewer_is_owner: bool,
    owner_label: str,
    data_mode: str,
    account_name: str | None,
    account_audience_names: list[str] | None,
    account_serves_everyone: bool,
    uncovered_names: list[str],
    public_snapshot: bool,
    owner_uncovered: bool = False,
    people: list[dict] | None = None,
    uncovered_people_names: list[str] | None = None,
    data_approvals: bool = False,
) -> dict[str, Any]:
    people = people or []
    uncovered_people_names = uncovered_people_names or []
    can_manage = viewer_level in _MANAGE_LEVELS
    is_public = visibility == "public"
    anonymous_possible = is_public and not external_denied
    signed_in_all = f"Everyone signed in to {instance_name}"

    # -- who can open it ------------------------------------------------------
    groups = [g for g in shared_with if not g.get("is_everyone")]
    names_people = viewer_level in NAMES_PEOPLE_LEVELS
    person_names = [str(p["name"]) for p in people]
    people_phrase = _and_join(person_names) if names_people else _people_count(len(people))
    if anonymous_possible:
        who = "Anyone with the link"
    elif (instance_audience == "everyone" and not is_public) or any(g.get("is_everyone") for g in shared_with):
        who = signed_in_all
    elif groups and person_names:
        who = (
            "Only people in: "
            + _and_join([str(g["name"]) for g in groups])
            + ", plus "
            + (people_phrase + " (shared directly)" if names_people else people_phrase)
        )
    elif groups:
        who = "Only people in: " + _join([str(g["name"]) for g in groups])
    elif person_names:
        who = "Only " + people_phrase
    else:
        who = "Only you" if viewer_is_owner else f"Only {owner_label}"
    if is_public and external_denied:
        who += " (public links are turned off on this instance)"
    if is_public and has_password:
        who += " — password required"
    managers = [str(g["name"]) for g in shared_with if g.get("level") == "manage"]
    managing_people = [str(p["name"]) for p in people if p.get("level") == "manage"]
    if names_people:
        managers += managing_people
    elif managing_people:
        managers.append(_people_count(len(managing_people)))
    detail = "You own it" if viewer_is_owner else f"{owner_label} owns it"
    if managers:
        detail += f"; {_join(managers)} can manage"
    detail += "."

    # -- live data -------------------------------------------------------------
    checks: list[dict[str, str]] = []
    if data_mode == "shared":
        if not can_manage:
            data = "Same numbers for everyone, fetched with a service account."
        elif not account_name:
            data = "Same numbers for everyone, but no service account is chosen yet."
            checks.append(
                {"tone": "danger", "text": "No service account is chosen — nobody sees the numbers until one is."}
            )
        else:
            data = f"Same numbers for everyone, fetched as the service account {account_name}."
            if account_audience_names is None:
                data += " That account is no longer allowed to back artifacts."
                checks.append(
                    {
                        "tone": "danger",
                        "text": "The service account may no longer back artifacts — the numbers are blocked "
                        "for every reader. Choose another account or ask an admin to allow it again.",
                    }
                )
            elif account_serves_everyone:
                data += " That account may serve everyone."
            elif account_audience_names:
                data += f" That account may serve: {_join(account_audience_names)}."
            else:
                data += " That account may not serve any group yet."
            if owner_uncovered and account_audience_names is not None:
                # The owner reads the artifact without a grant, so the
                # audience rule counts them too (`owner_covered`).
                checks.append(
                    {
                        "tone": "danger",
                        "text": f"The account may not serve {owner_label}, who owns this artifact — the numbers "
                        "are blocked for every reader. Ask an admin to add a group the owner is in to the "
                        "account's audience, or choose another account.",
                    }
                )
            if uncovered_names and account_audience_names is not None:
                names = _join(uncovered_names)
                # Accurate on purpose: the data routes check the WHOLE
                # audience (`require_audience`), so one uncovered group
                # blocks the numbers for every reader, not just that group.
                checks.append(
                    {
                        "tone": "danger",
                        "text": f"{names} can open this artifact but the account may not serve {names} — "
                        "the numbers are blocked for every reader until this is fixed. "
                        "Narrow the sharing or ask an admin to widen the account's audience.",
                    }
                )
            if uncovered_people_names and account_audience_names is not None:
                # Same rule as the group check above, for people shared with
                # directly rather than through a group. A manager who is not
                # the owner is still warned (never a false "OK"), by count.
                subject = (
                    f"{_join(uncovered_people_names)} can open this artifact directly"
                    if names_people
                    else f"{_people_count(len(uncovered_people_names))} can open this artifact"
                )
                if data_approvals:
                    advice = (
                        "An admin can allow them the data in Share on the open artifact, or add them to a group "
                        "the account may serve."
                        if account_audience_names
                        else "Ask an admin to widen the account's audience, or choose another account."
                    )
                    checks.append(
                        {
                            "tone": "warn",
                            "text": f"{subject} but the account may not serve them — they do not see the numbers. "
                            f"This does not affect other readers. {advice}",
                        }
                    )
                else:
                    checks.append(
                        {
                            "tone": "danger",
                            "text": f"{subject} but the account may not serve them — "
                            "the numbers are blocked for every reader until this is fixed. "
                            "Narrow the sharing or ask an admin to widen the account's audience.",
                        }
                    )
    elif data_mode == "viewer":
        data = "Each reader sees their own numbers, fetched with their own access."
    else:
        data = "No live data."

    if can_manage and anonymous_possible and data_mode in ("shared", "viewer") and not checks:
        if data_mode == "shared" and public_snapshot and not has_password:
            text = "Anonymous readers see only the last stored snapshot, never fresh numbers."
        else:
            text = "Anonymous readers never see the numbers — only signed-in readers do."
        checks.append({"tone": "warn", "text": text})

    ok: bool | None
    if not can_manage:
        checks, ok = [], None
    elif checks:
        ok = False
    else:
        ok = True
        checks.append(
            {
                "tone": "ok",
                "text": "OK — nothing to check: no live data."
                if data_mode == "none"
                else "OK — everyone who can open it can see the numbers.",
            }
        )

    # -- password --------------------------------------------------------------
    password_badge = None
    password_inert_note = None
    if has_password and is_public and can_manage:
        password_badge = "Password-protected — you skip it as owner/manager; others must enter it."
    if has_password and not is_public and can_manage:
        password_inert_note = (
            "A password is stored but has no effect while only signed-in people can open this artifact. "
            "It applies again if you switch back to a public link."
        )

    return {
        "who": {"text": who, "detail": detail},
        "data": {"text": data},
        "checks": checks,
        "ok": ok,
        "password_badge": password_badge,
        "password_inert_note": password_inert_note,
    }


def reach_summary_for(
    pub: dict,
    *,
    svc: Any,
    viewer_id: str,
    level: str,
    owner_label: str,
    shared_with: list[dict],
    data_settings: dict | None,
    people: list[dict] | None = None,
) -> dict[str, Any]:
    """Resolve names and the audience gap for one artifact, then compose.

    ``pub`` is the RAW row (``password_hash`` present). A lookup failure
    degrades to "unknown account" rather than a 500 — the card is advice,
    the data routes are the enforcement.

    ``people`` is the artifact's direct grants, already resolved to
    ``{"user_id", "name"}`` (the caller's job, same as ``shared_with`` for
    groups); it defaults to none so a caller that does not yet pass it keeps
    today's "Only people in: ..." / "Only you" behaviour.
    """
    from app.artifacts.reader_auth import public_snapshot_allowed
    from app.instance_config import artifacts_config, get_instance_name
    from src.artifacts.audience import (
        data_approvals_enabled,
        everyone_group_id,
        owner_covered,
        uncovered_groups,
        uncovered_users,
    )

    people = people or []
    settings = data_settings or {}
    data_mode = str(settings.get("data_mode") or pub.get("data_mode") or "none")
    identity = settings.get("data_identity_user_id") or pub.get("data_identity_user_id")

    account_name = None
    audience_names: list[str] | None = None
    serves_everyone = False
    uncovered_names: list[str] = []
    uncovered_people_names: list[str] = []
    owner_uncovered = False
    if data_mode == "shared" and identity and level in _MANAGE_LEVELS:
        try:
            from app.auth.group_sources import group_labels
            from src.repositories import user_groups_repo, users_repo

            account = users_repo().get_by_id(str(identity)) or {}
            account_name = account.get("name") or account.get("email") or str(identity)
            audience = users_repo().artifact_audience(str(identity))
            names = {g["id"]: group_labels.display_name(g) or g["name"] for g in user_groups_repo().list_all()}
            everyone = everyone_group_id()
            if audience is not None:
                serves_everyone = everyone in audience
                audience_names = [names.get(g, g) for g in audience]
                gap = uncovered_groups(pub, audience, svc.share_group_ids(str(pub["id"])))
                uncovered_names = sorted("Everyone" if g == everyone else names.get(g, g) for g in gap)
                owner_uncovered = not owner_covered(pub, audience)
                # The stored grants, not the display list `people` — same
                # split as groups above (`shared_with` display vs.
                # `svc.share_group_ids` for the check).
                person_gap = uncovered_users(pub, audience, svc.share_user_ids(str(pub["id"])))
                if person_gap and data_approvals_enabled():
                    from src.artifacts.data_approvals import approved_people

                    allowed = approved_people({**pub, "data_mode": data_mode, "data_identity_user_id": identity})
                    person_gap = [uid for uid in person_gap if uid not in allowed]
                person_names_by_id = {str(p["user_id"]): str(p["name"]) for p in people}
                uncovered_people_names = sorted(person_names_by_id.get(uid, uid) for uid in person_gap)
        except Exception:
            logger.warning("reach summary: could not resolve the backing account", exc_info=True)

    try:
        snapshot = public_snapshot_allowed(pub)
    except Exception:  # noqa: BLE001
        snapshot = False

    from app.artifacts.access import everyone_ended, public_link_ended

    visibility = str(pub.get("visibility") or "instance")
    instance_audience = str(pub.get("instance_audience") or "shared")
    if visibility == "public" and public_link_ended(pub):
        visibility = "instance"
        instance_audience = "shared"
    if instance_audience == "everyone" and everyone_ended(pub):
        instance_audience = "shared"

    summary = compose_reach_summary(
        visibility=visibility,
        instance_audience=instance_audience,
        shared_with=[g for g in shared_with if not g.get("ended")],
        # The STORED password: on a public link it gates, on instance the
        # card calls it out as inert (`password_active` is the gate's rule).
        has_password=bool(pub.get("password_hash") or pub.get("has_password")),
        external_denied=artifacts_config().get("external_access") == "deny",
        instance_name=get_instance_name(),
        viewer_level=level,
        viewer_is_owner=str(pub.get("owner_user_id")) == str(viewer_id),
        owner_label=owner_label,
        data_mode=data_mode,
        account_name=account_name,
        account_audience_names=audience_names,
        account_serves_everyone=serves_everyone,
        uncovered_names=uncovered_names,
        public_snapshot=snapshot,
        owner_uncovered=owner_uncovered,
        people=[p for p in people if not p.get("ended")],
        uncovered_people_names=uncovered_people_names,
        data_approvals=data_approvals_enabled(),
    )
    # The page links the account's name to its admin page for an admin; the
    # sentence itself stays plain text, so the name and id ride alongside.
    if account_name and identity:
        summary["data"]["account_name"] = account_name
        summary["data"]["account_id"] = str(identity)
    return summary
