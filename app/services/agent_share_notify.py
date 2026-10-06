from __future__ import annotations

import html
import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)


def _one_line(value: str) -> str:
    return " ".join((value or "").split())


def _display_name(user: dict | None) -> str:
    if not user:
        return "An admin"
    return _one_line(user.get("name") or user.get("email") or "An admin")


def _agent_url(agent_id: str) -> str:
    from app.auth.public_url import public_base_url

    return f"{public_base_url()}/agents?open={agent_id}"


def _group_label(row: dict[str, Any]) -> str:
    from src.grant_scopes import carrier_group_id
    from src.repositories import user_groups_repo

    if row["requested_group_id"] == carrier_group_id():
        return "everyone"
    group = user_groups_repo().get(row["requested_group_id"]) or {}
    return _one_line(group.get("name") or row["requested_group_id"])


def decision_message(row: dict[str, Any], *, agent_name: str, group: str, decider: str) -> str:
    if row["status"] == "approved":
        return f"{decider} approved sharing “{agent_name}” with {group}. They can use it now."
    sentence = f"{decider} declined sharing “{agent_name}” with {group}."
    note = _one_line(row.get("note") or "")
    return f"{sentence} Reason: {note}" if note else sentence


def notify_decision(row: dict[str, Any]) -> None:
    threading.Thread(target=_notify_decision_safely, args=(dict(row),), daemon=True).start()


def _notify_decision_safely(row: dict[str, Any]) -> None:
    try:
        _notify_decision(row)
    except Exception:
        logger.warning("agent-share: decision notification failed for %s", row.get("id"), exc_info=True)


def _notify_decision(row: dict[str, Any]) -> None:
    if row.get("resource_type") != "agent" or row.get("status") not in ("approved", "rejected"):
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
    subject = (
        f"“{agent_name}” can now be used by more people"
        if row["status"] == "approved"
        else f"Sharing “{agent_name}” was declined"
    )
    send_user_email(
        requester,
        subject,
        f"{message}\n{url}",
        f'<p>{html.escape(message)}</p><p><a href="{html.escape(url)}">{html.escape(url)}</a></p>',
    )
    send_user_chat(
        str(requester["id"]),
        f"{neutralise_chat(message)}\n{url}",
        unfurl=False,
        slack_text=f"{neutralise_chat(message, slack=True)}\n{url}",
    )
