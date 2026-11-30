from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

SWITCH = "agent_flags"
INBOX_KIND = "agent_flag"
TARGET_TYPE = "agent_flag"
KINDS = ("finding", "action")
KEY_MAX = 100
TITLE_MAX = 200
BODY_MAX = 2000
LINK_MAX = 2000
DOCUMENT_MAX = 100
REPORT_MAX = 100
LINE_MAX = 200
RESOLUTION_MAX = 200
GROUP_MEMBERS_MAX = 500
LIST_MAX = 200
DEFAULT_RESOLUTION = "The agent no longer finds this"
MOVED = "The agent sent this to someone else"
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]*")


class FlagRefusal(Exception):
    def __init__(self, status: int, code: str, detail: Mapping[str, Any] | None = None):
        super().__init__(code)
        self.status = status
        self.code = code
        self.detail = dict(detail or {})


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _text(value: Any, limit: int, field: str, *, required: bool = False, one_line: bool = True) -> str | None:
    if value is None or value == "":
        if required:
            raise FlagRefusal(422, f"{field}_required")
        return None
    if not isinstance(value, str) or "\x00" in value:
        raise FlagRefusal(422, f"{field}_invalid")
    text = " ".join(value.split()) if one_line else value.strip()
    if not text:
        if required:
            raise FlagRefusal(422, f"{field}_required")
        return None
    if len(text) > limit:
        raise FlagRefusal(422, f"{field}_too_long", {"max_chars": limit})
    return text


def _link(value: Any) -> str | None:
    from app.notifications import safe_inbox_url

    text = _text(value, LINK_MAX, "link")
    if text is None:
        return None
    safe = safe_inbox_url(text)
    if safe is None:
        raise FlagRefusal(422, "link_not_agnes")
    return safe


def _key(value: Any) -> str:
    if not isinstance(value, str) or len(value) > KEY_MAX or not _KEY.fullmatch(value):
        raise FlagRefusal(422, "key_invalid", {"max_chars": KEY_MAX, "pattern": _KEY.pattern})
    return value


def run_url(row: Mapping[str, Any]) -> str | None:
    if row.get("run_id"):
        return f"/agents?open={quote(str(row['agent_id']), safe='')}&run={quote(str(row['run_id']), safe='')}"
    if row.get("session_id"):
        return f"/chat?session={quote(str(row['session_id']), safe='')}"
    return None


def _session_agent(session_id: str, caller_email: str) -> dict[str, Any]:
    from app.chat.agent_conversations import main_conversation_runnable
    from src.repositories import agents_repo, chat_session_repo

    session = chat_session_repo().get_session(session_id)
    if session is None or not session.agent_id:
        raise FlagRefusal(409, "flag_requires_agent_session")
    if session.user_email.lower() != caller_email.lower():
        raise FlagRefusal(403, "flag_session_mismatch")
    if not main_conversation_runnable(session):
        raise FlagRefusal(403, "agent_access_revoked")
    agent = agents_repo().get_by_id(session.agent_id)
    if agent is None or agent.get("deleted_at") is not None:
        raise FlagRefusal(404, "agent_not_found")
    return agent


def shared_groups(agent_id: str) -> dict[str, dict[str, Any]]:
    from src.grant_scopes import carrier_group_id
    from src.repositories import resource_grants_repo

    carrier = carrier_group_id()
    return {
        str(g["group_id"]): {"id": str(g["group_id"]), "name": g.get("group_name")}
        for g in resource_grants_repo().list_all(resource_type="agent", resource_id=agent_id)
        if str(g["group_id"]) != carrier and g.get("scope") != "everyone"
    }


def _recipient(agent: Mapping[str, Any], to_email: Any, to_group: Any) -> dict[str, str | None]:
    from src.repositories import user_group_members_repo, users_repo

    email = _text(to_email, 320, "to_email")
    group = _text(to_group, 200, "to_group")
    if email and group:
        raise FlagRefusal(422, "flag_one_recipient_only")
    owner_id = str(agent["owner_user_id"])
    if not email and not group:
        return {"recipient_user_id": owner_id, "recipient_group_id": None}
    groups = shared_groups(str(agent["id"]))
    if group:
        match = groups.get(group) or next(
            (g for g in groups.values() if (g.get("name") or "").casefold() == group.casefold()), None
        )
        if match is None:
            raise FlagRefusal(403, "flag_recipient_not_allowed")
        return {"recipient_user_id": None, "recipient_group_id": match["id"]}
    person = users_repo().get_by_email_ci(email)
    if person is None or person.get("active") is False:
        raise FlagRefusal(403, "flag_recipient_not_allowed")
    person_id = str(person["id"])
    if person_id != owner_id and not set(user_group_members_repo().list_groups_for_user(person_id)) & set(groups):
        raise FlagRefusal(403, "flag_recipient_not_allowed")
    return {"recipient_user_id": person_id, "recipient_group_id": None}


def recipient_user_ids(row: Mapping[str, Any]) -> list[str]:
    from src.repositories import user_group_members_repo
    from src.service_accounts import is_person

    if row.get("recipient_user_id"):
        return [str(row["recipient_user_id"])]
    if not row.get("recipient_group_id"):
        return []
    members = [
        m
        for m in user_group_members_repo().list_members_for_group(str(row["recipient_group_id"]))
        if m.get("active", True) is not False and is_person(m)
    ]
    return [str(m["id"]) for m in members[:GROUP_MEMBERS_MAX]]


def _agent_name(agent_id: str) -> str:
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id) or {}
    return " ".join(str(agent.get("name") or "An agent").split())


def inbox_item(row: Mapping[str, Any], agent_name: str, *, sees_run: bool) -> dict[str, Any]:
    details = [agent_name]
    if row.get("document_number"):
        details.append(f"Document {row['document_number']}")
    place = ", ".join(str(v) for v in (row.get("report"), row.get("line")) if v)
    if place:
        details.append(place)
    if row.get("body"):
        details.append(str(row["body"]))
    return {
        "kind": INBOX_KIND,
        "title": row["title"],
        "body": " · ".join(details),
        "url": row.get("link") or (run_url(row) if sees_run else None),
        "event_key": f"{INBOX_KIND}:{row['id']}",
        "target_type": TARGET_TYPE,
        "target_id": row["id"],
    }


def _deliver(
    row: Mapping[str, Any], before: Mapping[str, Any] | None, outcome: str, agent: Mapping[str, Any], agent_name: str
) -> int:
    from app.notifications import publish_notification, record_in_inbox, resolve_target_notifications

    users = recipient_user_ids(row)
    if before is not None:
        for gone in set(recipient_user_ids(before)) - set(users):
            resolve_target_notifications(INBOX_KIND, TARGET_TYPE, str(row["id"]), MOVED, user_id=gone)
    run_viewers = {str(row["raised_for_user_id"]), str(agent["owner_user_id"])}
    for user_id in users:
        item = inbox_item(row, agent_name, sees_run=user_id in run_viewers)
        if outcome == "updated":
            record_in_inbox(user_id, item, reopen=True)
        else:
            publish_notification(user_id, item, reopen=True)
    return len(users)


def raise_flag(*, session_id: str, caller_user_id: str, caller_email: str, payload: Mapping[str, Any]) -> dict:
    from src.repositories import agent_flags_repo, agent_runs_repo

    agent = _session_agent(session_id, caller_email)
    kind = payload.get("kind") or "finding"
    if kind not in KINDS:
        raise FlagRefusal(422, "kind_invalid", {"allowed": list(KINDS)})
    fields = {
        "kind": kind,
        "title": _text(payload.get("title"), TITLE_MAX, "title", required=True),
        "body": _text(payload.get("body"), BODY_MAX, "body", one_line=False),
        "link": _link(payload.get("link")),
        "document_number": _text(payload.get("document_number"), DOCUMENT_MAX, "document_number"),
        "report": _text(payload.get("report"), REPORT_MAX, "report"),
        "line": _text(payload.get("line"), LINE_MAX, "line"),
        **_recipient(agent, payload.get("to_email"), payload.get("to_group")),
    }
    key = _key(payload.get("key"))
    row, outcome, before = agent_flags_repo().raise_flag(
        agent_id=str(agent["id"]),
        flag_key=key,
        fields=fields,
        raised_for_user_id=caller_user_id,
        run_id=agent_runs_repo().open_run_id_for_session(session_id),
        session_id=session_id,
    )
    name = " ".join(str(agent.get("name") or "An agent").split())
    delivered = 0 if outcome == "unchanged" else _deliver(row, before, outcome, agent, name)
    return {**view(row, agent_name=name), "outcome": outcome, "delivered_to": delivered}


def resolve_flag(*, session_id: str, caller_email: str, flag: str, resolution: Any) -> dict:
    from app.notifications import resolve_target_notifications
    from src.repositories import agent_flags_repo

    agent = _session_agent(session_id, caller_email)
    repo = agent_flags_repo()
    row = repo.get(flag) or repo.get_by_key(str(agent["id"]), flag)
    if row is None or str(row["agent_id"]) != str(agent["id"]):
        raise FlagRefusal(404, "flag_not_found")
    text = _text(resolution, RESOLUTION_MAX, "resolution") or DEFAULT_RESOLUTION
    done = repo.resolve(str(row["id"]), text, None)
    name = " ".join(str(agent.get("name") or "An agent").split())
    if done is None:
        return {**view(row, agent_name=name), "outcome": "already_resolved"}
    resolve_target_notifications(INBOX_KIND, TARGET_TYPE, str(done["id"]), text)
    return {**view(done, agent_name=name), "outcome": "resolved"}


def _audience(user_id: str) -> tuple[list[str], list[str]]:
    from src.repositories import agents_repo, user_group_members_repo

    groups = list(user_group_members_repo().list_groups_for_user(user_id))
    owned = [str(a["id"]) for a in agents_repo().list_for_user(user_id)]
    return groups, owned


def list_flags(
    user_id: str, *, agent: str | None = None, report: str | None = None, state: str = "open", limit: int = 100
) -> list[dict[str, Any]]:
    from src.repositories import agent_flags_repo

    groups, owned = _audience(user_id)
    rows = agent_flags_repo().list_visible(
        user_id=user_id,
        group_ids=groups,
        owned_agent_ids=owned,
        agent_id=agent or None,
        report=report or None,
        state=state,
        limit=min(max(limit, 1), LIST_MAX),
    )
    names: dict[str, str] = {}
    out = []
    for row in rows:
        agent_id = str(row["agent_id"])
        if agent_id not in names:
            names[agent_id] = _agent_name(agent_id)
        out.append(view(row, agent_name=names[agent_id], sees_run=_sees_run(row, user_id, owned)))
    return out


def get_flag(user_id: str, flag_id: str) -> dict[str, Any]:
    from src.repositories import agent_flags_repo

    row = agent_flags_repo().get(flag_id)
    if row is None:
        raise FlagRefusal(404, "flag_not_found")
    groups, owned = _audience(user_id)
    visible = (
        str(row.get("recipient_user_id") or "") == user_id
        or str(row.get("recipient_group_id") or "") in groups
        or str(row["agent_id"]) in owned
    )
    if not visible:
        raise FlagRefusal(404, "flag_not_found")
    return view(row, agent_name=_agent_name(str(row["agent_id"])), sees_run=_sees_run(row, user_id, owned))


def _recipient_view(row: Mapping[str, Any]) -> dict[str, Any]:
    from src.repositories import user_groups_repo, users_repo

    if row.get("recipient_group_id"):
        group = user_groups_repo().get(str(row["recipient_group_id"])) or {}
        return {"type": "group", "id": row["recipient_group_id"], "name": group.get("name")}
    person = users_repo().get_by_id(str(row.get("recipient_user_id") or "")) or {}
    return {
        "type": "user",
        "id": row.get("recipient_user_id"),
        "name": person.get("name") or None,
        "email": person.get("email"),
    }


def _sees_run(row: Mapping[str, Any], user_id: str, owned: list[str]) -> bool:
    return str(row.get("raised_for_user_id") or "") == user_id or str(row["agent_id"]) in owned


def view(row: Mapping[str, Any], *, agent_name: str, sees_run: bool = True) -> dict[str, Any]:
    return {
        "id": row["id"],
        "key": row["flag_key"],
        "kind": row["kind"],
        "state": "resolved" if row.get("resolved_at") else "open",
        "title": row["title"],
        "body": row.get("body"),
        "link": row.get("link"),
        "document_number": row.get("document_number"),
        "report": row.get("report"),
        "line": row.get("line"),
        "agent": {"id": row["agent_id"], "name": agent_name},
        "to": _recipient_view(row),
        "run_id": row.get("run_id") if sees_run else None,
        "run_url": run_url(row) if sees_run else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row.get("resolved_at"),
        "resolution": row.get("resolution"),
    }
