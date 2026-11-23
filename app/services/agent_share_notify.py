from __future__ import annotations

import html
import logging
import threading
from collections.abc import Collection
from typing import Any

from src.notification_wording import person_name, row_body

logger = logging.getLogger(__name__)


def _one_line(value: str) -> str:
    return " ".join((value or "").split())


def _display_name(user: dict | None) -> str:
    if not user:
        return "An admin"
    return _one_line(user.get("name") or user.get("email") or "An admin")


def _inbox_name(user: dict | None, fallback: str) -> str:
    return _one_line((user or {}).get("name") or "") or fallback


def _agent_url(agent_id: str) -> str:
    from app.auth.public_url import public_base_url

    return f"{public_base_url()}/agents?open={agent_id}"


def _group_label(row: dict[str, Any]) -> str:
    from app.auth.group_sources import group_labels
    from src.grant_scopes import carrier_group_id
    from src.repositories import user_groups_repo

    if row["requested_group_id"] == carrier_group_id():
        return "everyone"
    group = user_groups_repo().get(row["requested_group_id"]) or {}
    return _one_line(group_labels.display_name(group) or group.get("name") or row["requested_group_id"])


def decision_message(row: dict[str, Any], *, agent_name: str, group: str, decider: str) -> str:
    if row["status"] == "approved":
        return f"{decider} approved sharing “{agent_name}” with {group}. They can use it now."
    sentence = f"{decider} declined sharing “{agent_name}” with {group}."
    note = _one_line(row.get("note") or "")
    return f"{sentence} Reason: {note}" if note else sentence


def template_url(template_id: str) -> str:
    from urllib.parse import quote

    return f"/agents?view=templates&tpl={quote(template_id, safe='')}"


def _template_name(template_id: str) -> tuple[str, dict[str, Any] | None]:
    from app.services.library_sharing import agent_template

    row = agent_template(template_id)
    return _one_line((row or {}).get("title") or (row or {}).get("name") or "your template"), row


def template_decision_message(row: dict[str, Any], *, template_name: str, group: str, decider: str) -> str:
    if row["status"] == "approved":
        return f"{decider} approved sharing the template “{template_name}” with {group}. They can use it now."
    sentence = f"{decider} declined sharing the template “{template_name}” with {group}."
    note = _one_line(row.get("note") or "")
    return f"{sentence} Reason: {note}" if note else sentence


def _inbox_template_decision(row: dict[str, Any]) -> None:
    if row.get("status") not in ("approved", "rejected") or row.get("decided_by") == row.get("requested_by"):
        return
    from app.notifications import publish_notification
    from src.repositories import users_repo

    requester = users_repo().get_by_id(row["requested_by"])
    if requester is None or requester.get("active") is False:
        return
    name, template = _template_name(row["resource_id"])
    if template is None:
        return
    group = _group_label(row)
    group_label = "Everyone" if group == "everyone" else group
    if row["status"] == "approved":
        body = f"Shared with {group_label}"
    else:
        decider = person_name(users_repo().get_by_id(row["decided_by"]) if row.get("decided_by") else None, "An admin")
        note = _one_line(row.get("note") or "")
        body = row_body(f"Share with {group_label} declined", decider, f"“{note}”" if note else None)
    publish_notification(
        str(requester["id"]),
        {
            "kind": "template_share_decision" if row["status"] == "approved" else "template_share_declined",
            "title": name,
            "body": body,
            "url": template_url(row["resource_id"]),
            "event_key": f"template_share_decision:{row['id']}"
            if row["status"] == "approved"
            else template_declines_event_key(row["resource_id"]),
            "target_type": "store_entity",
            "target_id": row["resource_id"],
        },
        reopen=row["status"] != "approved",
    )


def template_declines_event_key(template_id: str) -> str:
    return f"template_share_declined:{template_id}"


def sync_template_declines(template_id: str) -> None:
    try:
        from app.notifications import resolve_notifications
        from app.services.library_sharing import unseen_declines

        if not unseen_declines("store_entity", template_id):
            resolve_notifications(template_declines_event_key(template_id), "No declines left to act on")
    except Exception:
        logger.warning("template-share: declines notice sync failed for %s", template_id, exc_info=True)


def notify_template_shared_with_you(
    template_id: str,
    group_id: str,
    *,
    actor_id: str | None,
    prior_group_ids: Collection[str] | None = None,
    notified: set[str] | None = None,
) -> None:
    try:
        from app.notifications import publish_notification
        from src.grant_scopes import audience_id, carrier_group_id
        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

        carrier = carrier_group_id()
        if not group_id or group_id == carrier:
            return
        name, template = _template_name(template_id)
        if template is None:
            return
        owner_id = str(template.get("owner_user_id") or "")
        owner = users_repo().get_by_id(owner_id) if owner_id else None
        if owner is None or owner.get("active") is False:
            return
        group = user_groups_repo().get(group_id)
        if not group:
            return
        if template.get("visibility_status") == "approved":
            return
        other_groups: set[str] = set()
        for grant in resource_grants_repo().list_all(resource_type="store_entity"):
            if str(grant["resource_id"]) != str(template_id):
                continue
            if audience_id(grant, carrier) == "everyone" and (
                prior_group_ids is None or str(grant["group_id"]) in {str(g) for g in prior_group_ids}
            ):
                return
            if str(grant["group_id"]) != str(group_id):
                other_groups.add(str(grant["group_id"]))
        if prior_group_ids is not None:
            other_groups &= {str(g) for g in prior_group_ids}
        by_group = user_group_members_repo().list_active_member_ids_by_group([group_id, *sorted(other_groups)])
        already = {str(u) for g in other_groups for u in by_group.get(g, [])}
        recipients = sorted(
            {str(u) for u in by_group.get(group_id, [])}
            - already
            - {owner_id, str(actor_id or "")}
            - (notified or set())
        )
        from app.auth.group_sources import group_labels

        group_name = _one_line(group_labels.group_label(group) or "your group")
        body = f"{_inbox_name(owner, 'Someone')} shared the template {name} with {group_name}"
        for user_id in recipients:
            if notified is not None:
                notified.add(user_id)
            publish_notification(
                user_id,
                {
                    "kind": "template_shared_with_you",
                    "title": name,
                    "body": body,
                    "url": template_url(template_id),
                    "event_key": f"template_shared_with_you:{template_id}:{group_id}:{user_id}",
                    "target_type": "store_entity",
                    "target_id": template_id,
                },
            )
    except Exception:
        logger.warning("template-share: recipient notifications failed for %s", template_id, exc_info=True)


def notify_shared_with_you(
    resource_type: str,
    resource_id: str,
    group_id: str,
    *,
    actor_id: str | None,
    prior_group_ids: Collection[str] | None = None,
    notified: set[str] | None = None,
    from_request: bool = False,
) -> None:
    if resource_type == "agent":
        notify_agent_shared_with_you(
            resource_id,
            group_id,
            actor_id=actor_id,
            prior_group_ids=prior_group_ids,
            notified=notified,
            from_request=from_request,
        )
    elif resource_type == "store_entity":
        notify_template_shared_with_you(
            resource_id, group_id, actor_id=actor_id, prior_group_ids=prior_group_ids, notified=notified
        )


def notify_decision(row: dict[str, Any]) -> None:
    """Tell the requester about a decision.

    The in-app inbox entry is written right here (one cheap insert, always
    available); email and chat go out on a background thread and only when
    those channels are configured. Never raises into the request."""
    snapshot = dict(row)
    try:
        if snapshot.get("resource_type") == "store_entity":
            _inbox_template_decision(snapshot)
        else:
            _inbox_decision(snapshot)
    except Exception:
        logger.warning("agent-share: inbox notice failed for %s", row.get("id"), exc_info=True)
    if snapshot.get("resource_type") == "agent" and snapshot.get("resource_id"):
        sync_owner_declines(str(snapshot["resource_id"]))
    threading.Thread(target=_notify_decision_safely, args=(snapshot,), daemon=True).start()


def owner_declines_event_key(agent_id: str) -> str:
    return f"agent_share_declined:{agent_id}"


def sync_owner_declines(agent_id: str) -> None:
    try:
        _sync_owner_declines(agent_id)
    except Exception:
        logger.warning("agent-share: declines notice sync failed for %s", agent_id, exc_info=True)


def _sync_owner_declines(agent_id: str) -> None:
    from app.notifications import publish_notification, resolve_notifications
    from app.services.library_sharing import unseen_declines
    from src.repositories import agents_repo, users_repo

    key = owner_declines_event_key(agent_id)
    agent = agents_repo().get_by_id(agent_id) or {}
    owner = users_repo().get_by_id(str(agent.get("owner_user_id") or "")) if agent else None
    declines = unseen_declines("agent", agent_id) if agent and agent.get("deleted_at") is None else []
    if not declines or owner is None or owner.get("active") is False:
        resolve_notifications(key, "Nothing left to do")
        return
    names = [_one_line(d.get("group_name") or d["group_id"]) for d in declines]
    if len(declines) == 1:
        decider = declines[0].get("decided_by_name")
        note = _one_line(declines[0].get("note") or "")
        body = row_body(
            f"Share with {names[0]} declined",
            person_name({"name": decider, "email": decider} if decider else None, "An admin"),
            f"“{note}”" if note else None,
        )
    else:
        body = row_body(f"Share with {len(names)} groups declined", ", ".join(sorted(names, key=str.lower)))
    title = _one_line(agent.get("name") or "your agent")
    if _open_notice_says(str(owner["id"]), agent_id, title, body):
        return
    publish_notification(
        str(owner["id"]),
        {
            "kind": "agent_share_declined",
            "title": title,
            "body": body,
            "url": f"/agents?open={agent_id}&share=1",
            "event_key": key,
            "target_type": "agent",
            "target_id": agent_id,
        },
        reopen=True,
    )


def _open_notice_says(owner_id: str, agent_id: str, title: str, body: str) -> bool:
    from app.notifications import INBOX_BODY_MAX, INBOX_TITLE_MAX, clip_text

    title, body = clip_text(title, INBOX_TITLE_MAX) or "", clip_text(body, INBOX_BODY_MAX) or ""
    try:
        from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

        try:
            rows = notifications_inbox_repo().open_target_rows("agent_share_declined", "agent")
        except RequiresPostgresBackend:
            return False
    except Exception:
        logger.warning("agent-share: could not read the open declines item for %s", agent_id, exc_info=True)
        return False
    return any(
        str(r["user_id"]) == owner_id and str(r["target_id"]) == agent_id and r["title"] == title and r["body"] == body
        for r in rows
    )


def _agent_display_name(agent_id: str) -> tuple[str, bool]:
    """``(name, live)`` — a missing or deleted agent reads as live=False."""
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id) or {}
    return _one_line(agent.get("name") or "your agent"), bool(agent) and agent.get("deleted_at") is None


def _inbox_decision(row: dict[str, Any]) -> None:
    if row.get("resource_type") != "agent" or row.get("status") != "approved":
        return
    if row.get("decided_by") == row.get("requested_by"):
        return
    from app.notifications import publish_notification
    from src.repositories import users_repo

    requester = users_repo().get_by_id(row["requested_by"])
    if requester is None or requester.get("active") is False:
        return
    agent_name, live = _agent_display_name(row["resource_id"])
    if not live:
        return
    group = _group_label(row)
    group_label = "Everyone" if group == "everyone" else group
    body = f"Shared with {group_label}"
    publish_notification(
        str(requester["id"]),
        {
            "kind": "agent_share_decision",
            "title": agent_name,
            "body": body,
            "url": f"/agents?open={row['resource_id']}",
            "event_key": f"agent_share_decision:{row['id']}",
            "target_type": "agent",
            "target_id": row["resource_id"],
        },
    )


def notify_owner_share_changed(agent_id: str, group_id: str, *, actor_id: str, via: str, added: bool) -> None:
    """Tell the owner when someone else (an admin) adds or removes a group on
    their agent outside the request flow. Best-effort: never raises."""
    try:
        from datetime import UTC, datetime

        from app.notifications import publish_notification
        from src.grant_scopes import carrier_group_id
        from src.repositories import agents_repo, user_groups_repo, users_repo

        agent = agents_repo().get_by_id(agent_id) or {}
        owner_id = agent.get("owner_user_id")
        if not owner_id or str(owner_id) == str(actor_id) or agent.get("deleted_at") is not None:
            return
        owner = users_repo().get_by_id(owner_id)
        if owner is None or owner.get("active") is False:
            return
        name = _one_line(agent.get("name") or "your agent")
        if group_id == carrier_group_id():
            group = "Everyone"
        else:
            from app.auth.group_sources import group_labels

            group = _one_line(group_labels.group_label(user_groups_repo().get(group_id) or {}) or "a group")
        event = f"Shared with {group}" if added else f"Removed from {group}"
        body = row_body(event, person_name(users_repo().get_by_id(actor_id) if actor_id else None, "An admin"))
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        publish_notification(
            str(owner_id),
            {
                "kind": "agent_share_changed",
                "title": name,
                "body": body,
                "url": f"/agents?open={agent_id}",
                "event_key": f"agent_share_changed:{agent_id}:{group_id}:{'added' if added else 'removed'}:{stamp}",
                "target_type": "agent",
                "target_id": agent_id,
            },
        )
    except Exception:
        logger.warning("agent-share: owner change notification failed for %s", agent_id, exc_info=True)


def notify_agent_shared_with_you(
    agent_id: str,
    group_id: str,
    *,
    actor_id: str | None,
    prior_group_ids: Collection[str] | None = None,
    notified: set[str] | None = None,
    from_request: bool = False,
) -> None:
    try:
        from app.notifications import publish_notification
        from src.grant_scopes import audience_id, carrier_group_id
        from src.repositories import (
            agents_repo,
            resource_grants_repo,
            user_group_members_repo,
            user_groups_repo,
            users_repo,
        )

        carrier = carrier_group_id()
        if not group_id or group_id == carrier:
            return
        agent = agents_repo().get_by_id(agent_id) or {}
        owner_id = str(agent.get("owner_user_id") or "")
        if not owner_id or agent.get("deleted_at") is not None:
            return
        owner = users_repo().get_by_id(owner_id)
        if owner is None or owner.get("active") is False:
            return
        group = user_groups_repo().get(group_id)
        if not group:
            return

        other_groups: set[str] = set()
        for grant in resource_grants_repo().list_all(resource_type="agent"):
            if str(grant["resource_id"]) != str(agent_id):
                continue
            if audience_id(grant, carrier) == "everyone" and (
                prior_group_ids is None or str(grant["group_id"]) in {str(g) for g in prior_group_ids}
            ):
                return
            if str(grant["group_id"]) != str(group_id):
                other_groups.add(str(grant["group_id"]))
        if prior_group_ids is not None:
            other_groups &= {str(g) for g in prior_group_ids}

        members = user_group_members_repo()
        by_group = members.list_active_member_ids_by_group([group_id, *sorted(other_groups)])
        already = {str(u) for g in other_groups for u in by_group.get(g, [])}
        recipients = sorted(
            {str(u) for u in by_group.get(group_id, [])}
            - already
            - {owner_id, str(actor_id or "")}
            - (notified or set())
        )
        if not recipients:
            return

        from app.auth.group_sources import group_labels

        name = _one_line(agent.get("name") or "an agent")
        group_name = _one_line(group_labels.group_label(group) or "your group")
        owner_label = _inbox_name(owner, "the owner")
        if from_request or not actor_id or str(actor_id) == owner_id:
            who = owner_label
        else:
            who = f"added by {_inbox_name(users_repo().get_by_id(str(actor_id)), 'an admin')}"
        title = name
        body = f"Shared with you via {group_name} · {who}"
        for user_id in recipients:
            if notified is not None:
                notified.add(user_id)
            publish_notification(
                user_id,
                {
                    "kind": "agent_shared_with_you",
                    "title": title,
                    "body": body,
                    "url": f"/agents?open={agent_id}",
                    "event_key": f"agent_shared_with_you:{agent_id}:{group_id}:{user_id}",
                    "target_type": "agent",
                    "target_id": agent_id,
                },
            )
    except Exception:
        logger.warning("agent-share: recipient notifications failed for %s", agent_id, exc_info=True)


def _decision_email(
    row: dict[str, Any],
    *,
    kind: str,
    name: str,
    group: str,
    decider: str,
    url: str,
    open_label: str,
    image: str = "",
) -> tuple[str, str, str]:
    from app.auth.email_templates import Card, Notice, Quote, Text, compose_email

    who = "everyone" if group == "everyone" else group
    note = _one_line(row.get("note") or "")
    closed = note.startswith("Closed automatically")
    card = Card(title=name, kind=kind, visual="agent", image=image)
    if row["status"] == "approved":
        subject = f"“{name}” is now shared with {who}"
        users = "Everyone" if who == "everyone" else f"People in {who}"
        blocks: list = [card, Notice(f"{decider} approved your request. {users} can use it now.", "ok")]
        preheader = f"{decider} approved your request."
    elif closed:
        subject = f"“{name}” already works for {who}"
        line = (
            f"{who[:1].upper()}{who[1:]} got access another way, so your request closed. You don't need to do anything."
        )
        blocks = [card, Text(line, html.escape(line))]
        preheader = "Your request closed because nothing more was needed."
    else:
        subject = f"{decider} declined sharing “{name}” with {who}"
        follow = f"It isn't shared with {who}. You can change it and ask again, or ask {decider}."
        blocks = [card, *([Quote(decider, note)] if note else []), Text(follow, html.escape(follow))]
        preheader = note[:140] if note else follow
    text, body = compose_email(
        kind="Sharing",
        preheader=preheader,
        heading=subject,
        blocks=blocks,
        cta=(open_label, url),
        why=f"You're getting this because you asked to share this {kind.lower()}.",
    )
    return subject, text, body


def _notify_decision_safely(row: dict[str, Any]) -> None:
    try:
        _notify_decision(row)
    except Exception:
        logger.warning("agent-share: decision notification failed for %s", row.get("id"), exc_info=True)


def _notify_template_decision(row: dict[str, Any]) -> None:
    from src.artifacts.access_request_notify import neutralise_chat
    from src.artifacts.share_notify import send_user_chat, send_user_email
    from src.repositories import users_repo

    requester = users_repo().get_by_id(row["requested_by"])
    if requester is None or requester.get("active") is False:
        return
    name, template = _template_name(row["resource_id"])
    if template is None:
        return
    from app.auth.public_url import public_base_url

    decider = _display_name(users_repo().get_by_id(row["decided_by"]) if row.get("decided_by") else None)
    message = template_decision_message(row, template_name=name, group=_group_label(row), decider=decider)
    url = f"{public_base_url()}{template_url(row['resource_id'])}"
    subject, text, body = _decision_email(
        row,
        kind="Agent template",
        name=name,
        group=_group_label(row),
        decider=decider,
        url=url,
        open_label="Open template",
    )
    send_user_email(requester, subject, text, body)
    send_user_chat(
        str(requester["id"]),
        f"{neutralise_chat(message)}\n{url}",
        unfurl=False,
        slack_text=f"{neutralise_chat(message, slack=True)}\n{url}",
    )


def _notify_decision(row: dict[str, Any]) -> None:
    if row.get("status") not in ("approved", "rejected") or row.get("decided_by") == row.get("requested_by"):
        return
    if row.get("resource_type") == "store_entity":
        _notify_template_decision(row)
        return
    if row.get("resource_type") != "agent":
        return
    if row.get("decided_by") == row.get("requested_by"):
        return
    from src.artifacts.access_request_notify import neutralise_chat
    from src.artifacts.share_notify import send_user_chat, send_user_email
    from src.repositories import agents_repo, users_repo

    requester = users_repo().get_by_id(row["requested_by"])
    if requester is None or requester.get("active") is False:
        return
    agent = agents_repo().get_by_id(row["resource_id"]) or {}
    if agent.get("deleted_at") is not None:
        return
    agent_name = _one_line(agent.get("name") or "your agent")
    decider = _display_name(users_repo().get_by_id(row["decided_by"]) if row.get("decided_by") else None)
    message = decision_message(row, agent_name=agent_name, group=_group_label(row), decider=decider)
    url = _agent_url(row["resource_id"])
    from app.auth.email_templates import agent_avatar_url

    subject, text, body = _decision_email(
        row,
        kind="Agent",
        name=agent_name,
        group=_group_label(row),
        decider=decider,
        url=url,
        open_label="Open agent",
        image=agent_avatar_url(agent),
    )
    send_user_email(requester, subject, text, body)
    send_user_chat(
        str(requester["id"]),
        f"{neutralise_chat(message)}\n{url}",
        unfurl=False,
        slack_text=f"{neutralise_chat(message, slack=True)}\n{url}",
    )
