from __future__ import annotations

import logging
import math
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
REPORT_LABEL_MAX = 100
DOCUMENTS_MAX = 20
AMOUNTS_MAX = 20
AMOUNT_ABS_MAX = 1e15
CHECK_MAX = 60
ACTION_LABEL_MAX = 40
ENTITY_MAX = 100
ENTITY_LABEL_MAX = 100
DISMISS_REASON_MAX = 200
GROUP_MEMBERS_MAX = 500
LIST_MAX = 200
DEFAULT_RESOLUTION = "The agent no longer finds this"
MOVED = "The agent sent this to someone else"
GROUP_DELETED = "The group this was sent to was deleted"
AGENT_DELETED = "The agent that raised this was deleted"
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:+-]*")
_PERIOD = re.compile(r"\d{4}-(0[1-9]|1[0-2])")
_CURRENCY = re.compile(r"[A-Z]{3}")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")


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
    if not isinstance(value, str):
        raise FlagRefusal(422, f"{field}_invalid")
    cleaned = _CONTROL.sub(" ", value.replace("\r\n", "\n").replace("\r", "\n"))
    text = " ".join(cleaned.split()) if one_line else "\n".join(line.rstrip() for line in cleaned.split("\n")).strip()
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


def _documents(value: Any, first: str | None) -> list[str] | None:
    if value is None:
        return [first] if first else None
    if not isinstance(value, list) or len(value) > DOCUMENTS_MAX:
        raise FlagRefusal(422, "documents_invalid", {"max_items": DOCUMENTS_MAX})
    out: list[str] = []
    for item in value:
        text = _text(item, DOCUMENT_MAX, "documents", required=True)
        if text and text not in out:
            out.append(text)
    if first and first not in out:
        out.insert(0, first)
    return out or None


def _amounts(value: Any) -> list[dict[str, Any]] | None:
    if value is None:
        return None
    if not isinstance(value, list) or len(value) > AMOUNTS_MAX:
        raise FlagRefusal(422, "amounts_invalid", {"max_items": AMOUNTS_MAX})
    out: list[dict[str, Any]] = []
    for item in value:
        if not isinstance(item, Mapping):
            raise FlagRefusal(422, "amounts_invalid")
        number = item.get("value")
        if isinstance(number, bool) or not isinstance(number, int | float) or not math.isfinite(number):
            raise FlagRefusal(422, "amounts_invalid")
        if abs(number) > AMOUNT_ABS_MAX:
            raise FlagRefusal(422, "amounts_invalid")
        currency = item.get("currency")
        if not isinstance(currency, str) or not _CURRENCY.fullmatch(currency.upper()):
            raise FlagRefusal(422, "amounts_currency_invalid")
        amount: dict[str, Any] = {"value": number, "currency": currency.upper()}
        document = _text(item.get("document"), DOCUMENT_MAX, "amounts")
        if document:
            amount["document"] = document
        out.append(amount)
    return out or None


def _period(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not _PERIOD.fullmatch(value):
        raise FlagRefusal(422, "period_invalid", {"pattern": "YYYY-MM"})
    return value


def _action(value: Any) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    if not isinstance(value, Mapping):
        raise FlagRefusal(422, "action_invalid")
    label = _text(value.get("label"), ACTION_LABEL_MAX, "action_label", required=True)
    return label, _link(value.get("link"))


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
    return _name_of(agent)


def _agent_look(agent_id: str, cache: dict[str, Any] | None = None) -> dict[str, str] | None:
    """The agent's avatar, so a flag shows who found it the way the agents list does (None when avatars are off)."""
    from app.agent_looks import avatars_enabled, look_for_agent
    from src.repositories import agents_repo

    key = f"look:{agent_id}"
    if cache is not None and key in cache:
        return cache[key]
    look = None
    try:
        if avatars_enabled():
            agent = agents_repo().get_by_id(agent_id) or {}
            look = look_for_agent(agent, allow_ai=False) if agent else None
    except Exception:
        look = None
    if cache is not None:
        cache[key] = look
    return look


def _name_of(agent: Mapping[str, Any]) -> str:
    return " ".join(str(agent.get("name") or "An agent").split())


def sees_run(row: Mapping[str, Any], user_id: str) -> bool:
    return bool(row.get("raised_for_user_id")) and str(row["raised_for_user_id"]) == user_id


def thing_line(row: Mapping[str, Any]) -> str | None:
    documents = list(row.get("documents") or ([row["document_number"]] if row.get("document_number") else []))
    parts: list[str] = []
    if documents:
        more = f" +{len(documents) - 1}" if len(documents) > 1 else ""
        parts.append(f"{documents[0]}{more}")
    if row.get("check_label"):
        parts.append(str(row["check_label"]))
    if row.get("entity_label"):
        parts.insert(0, str(row["entity_label"]))
    place = ", ".join(str(v) for v in (row.get("report_label") or row.get("report"), row.get("line")) if v)
    if place and not parts:
        parts.append(place)
    return " · ".join(parts) or None


def inbox_item(row: Mapping[str, Any], agent_name: str, *, show_run: bool) -> dict[str, Any]:
    # The company leads the title: it's what a person scans a list of flags for. "Blocks the close"
    # goes last, for channels without the Inbox's severity tag (the Inbox list cuts the line before it).
    details: list[str] = [agent_name]
    thing = thing_line({**row, "entity_label": None})
    if thing:
        details.append(thing)
    if row.get("blocks_close"):
        details.append("Blocks the close")
    company = row.get("entity_label")
    return {
        "kind": INBOX_KIND,
        "title": f"{company} · {row['title']}" if company else row["title"],
        "body": " · ".join(details),
        "url": row.get("action_link") or row.get("link") or (run_url(row) if show_run else None),
        "event_key": f"{INBOX_KIND}:{row['id']}",
        "target_type": TARGET_TYPE,
        "target_id": row["id"],
    }


def _project_on(
    conn: Any, row: Mapping[str, Any], agent_name: str, users: list[str], *, rearm: bool
) -> tuple[int, list[tuple]]:
    from app.notifications import inbox_envelope
    from src.repositories import notifications_inbox_repo

    inbox = notifications_inbox_repo()
    announced: list[tuple] = []
    for user_id in users:
        item = inbox_item(row, agent_name, show_run=sees_run(row, user_id))
        envelope = inbox_envelope(item)
        if envelope is None:
            continue
        if inbox.upsert_rolling_on(conn, user_id=user_id, rearm=rearm, **envelope):
            announced.append((user_id, item))
    inbox.resolve_target_on(conn, INBOX_KIND, TARGET_TYPE, str(row["id"]), MOVED, keep_user_ids=users)
    return len(users), announced


def _announce(announced: list[tuple]) -> None:
    from app.notifications import publish_notification

    for user_id, item in announced:
        try:
            publish_notification(user_id, item, inbox=False)
        except Exception:
            logger.warning("agent flag: live notification failed for %s", user_id, exc_info=True)


def _may_change(row: Mapping[str, Any], caller_user_id: str, agent: Mapping[str, Any]) -> bool:
    return caller_user_id in (str(row.get("raised_for_user_id") or ""), str(agent["owner_user_id"]))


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
        "report": _text(payload.get("report"), REPORT_MAX, "report"),
        "line": _text(payload.get("line"), LINE_MAX, "line"),
        "report_label": _text(payload.get("report_label"), REPORT_LABEL_MAX, "report_label"),
        "amounts": _amounts(payload.get("amounts")),
        "check_label": _text(payload.get("check"), CHECK_MAX, "check"),
        "period": _period(payload.get("period")),
        "blocks_close": bool(payload.get("blocks_close")),
        "entity": _text(payload.get("entity"), ENTITY_MAX, "entity"),
        "entity_label": _text(payload.get("entity_label"), ENTITY_LABEL_MAX, "entity_label"),
        **_recipient(agent, payload.get("to_email"), payload.get("to_group")),
    }
    documents = _documents(
        payload.get("documents"), _text(payload.get("document_number"), DOCUMENT_MAX, "document_number")
    )
    action_label, action_link = _action(payload.get("action"))
    fields.update(
        documents=documents,
        document_number=documents[0] if documents else None,
        action_label=action_label,
        action_link=action_link,
    )
    key = _key(payload.get("key"))
    agent_id = str(agent["id"])
    run_id = agent_runs_repo().open_run_id_for_session(session_id)
    name = _name_of(agent)
    users = recipient_user_ids(fields)
    repo = agent_flags_repo()
    with repo.engine.begin() as conn:
        repo.lock_key_on(conn, agent_id, key)
        before = repo.get_by_key_on(conn, agent_id, key, lock=True)
        if before is not None and not _may_change(before, caller_user_id, agent):
            raise FlagRefusal(409, "flag_key_in_use")
        row, outcome = repo.raise_on(
            conn,
            before=before,
            agent_id=agent_id,
            flag_key=key,
            fields=fields,
            raised_for_user_id=caller_user_id,
            run_id=run_id,
            session_id=session_id,
        )
        if outcome == "kept_dismissed":
            delivered, announced = 0, []
        else:
            delivered, announced = _project_on(conn, row, name, users, rearm=outcome in ("created", "reopened"))
    _announce(announced)
    return {**view(row, agent_name=name, viewer_id=caller_user_id), "outcome": outcome, "delivered_to": delivered}


def resolve_flag(*, session_id: str, caller_user_id: str, caller_email: str, flag: str, resolution: Any) -> dict:
    from src.repositories import agent_flags_repo, notifications_inbox_repo

    agent = _session_agent(session_id, caller_email)
    agent_id = str(agent["id"])
    text = _text(resolution, RESOLUTION_MAX, "resolution") or DEFAULT_RESOLUTION
    repo = agent_flags_repo()
    with repo.engine.begin() as conn:
        found = repo.get_on(conn, flag) or repo.get_by_key_on(conn, agent_id, flag)
        if found is None or str(found["agent_id"]) != agent_id:
            raise FlagRefusal(404, "flag_not_found")
        repo.lock_key_on(conn, agent_id, str(found["flag_key"]))
        row = repo.get_on(conn, str(found["id"]), lock=True)
        if row is None or not _may_change(row, caller_user_id, agent):
            raise FlagRefusal(404, "flag_not_found")
        done = repo.resolve_on(conn, str(row["id"]), text, None)
        if done is None and row.get("resolved_by_user_id"):
            # The agent sees the problem is gone: a person's earlier dismissal no longer holds,
            # so if the same thing comes back later it reaches them again.
            done = repo.clear_dismissal_on(conn, str(row["id"]), text)
        final = done or row
        notifications_inbox_repo().resolve_target_on(
            conn, INBOX_KIND, TARGET_TYPE, str(final["id"]), final.get("resolution") or text
        )
    outcome = "resolved" if done is not None else "already_resolved"
    return {**view(final, agent_name=_name_of(agent), viewer_id=caller_user_id), "outcome": outcome}


def _recipient_of(row: Mapping[str, Any], user_id: str) -> bool:
    from src.repositories import user_group_members_repo

    if row.get("recipient_user_id"):
        return str(row["recipient_user_id"]) == user_id
    group = str(row.get("recipient_group_id") or "")
    return bool(group) and group in set(user_group_members_repo().list_groups_for_user(user_id))


def _person_name(user_id: str, cache: dict[str, Any] | None = None) -> str:
    from src.repositories import users_repo

    key = f"person:{user_id}"
    if cache is not None and key in cache:
        return cache[key]
    person = users_repo().get_by_id(user_id) or {}
    name = " ".join(str(person.get("name") or person.get("email") or "Someone").split())
    if cache is not None:
        cache[key] = name
    return name


def dismiss_flag(*, user_id: str, flag: str, reason: Any) -> dict:
    """A person the flag reached sets it aside with a reason. A flag that blocks the close can't be
    dismissed: what blocks has to be fixed. The agent sees the reason, and the flag stays dismissed
    while the agent keeps raising the same thing; it comes back only when what it reports changes."""
    from src.repositories import agent_flags_repo, notifications_inbox_repo

    text = _text(reason, DISMISS_REASON_MAX, "reason", required=True)
    repo = agent_flags_repo()
    with repo.engine.begin() as conn:
        row = repo.get_on(conn, flag, lock=True)
        if row is None or not _recipient_of(row, user_id):
            raise FlagRefusal(404, "flag_not_found")
        if row.get("resolved_at"):
            raise FlagRefusal(409, "flag_not_open")
        if row.get("blocks_close"):
            raise FlagRefusal(409, "flag_blocks_close")
        done = repo.dismiss_on(conn, str(row["id"]), text, user_id)
        if done is None:
            raise FlagRefusal(409, "flag_not_open")
        notifications_inbox_repo().resolve_target_on(
            conn, INBOX_KIND, TARGET_TYPE, str(done["id"]), f"Dismissed by {_person_name(user_id)}: {text}"
        )
    return {**view(done, agent_name=_agent_name(str(done["agent_id"])), viewer_id=user_id), "outcome": "dismissed"}


def undo_dismiss(*, user_id: str, flag: str) -> dict:
    """Take back your own dismissal: the flag is open again for everyone it reached. Not once its
    agent is deleted, since nothing could then resolve it."""
    from src.repositories import agent_flags_repo, agents_repo

    repo = agent_flags_repo()
    with repo.engine.begin() as conn:
        row = repo.get_on(conn, flag, lock=True)
        if row is None or not _recipient_of(row, user_id):
            raise FlagRefusal(404, "flag_not_found")
        if agents_repo().get_by_id(str(row["agent_id"])) is None:
            raise FlagRefusal(409, "flag_agent_deleted")
        done = repo.undo_dismiss_on(conn, str(row["id"]), user_id)
        if done is None:
            raise FlagRefusal(409, "flag_not_dismissed_by_you")
        name = _agent_name(str(done["agent_id"]))
        _delivered, announced = _project_on(conn, done, name, recipient_user_ids(done), rearm=True)
    _announce(announced)
    return {**view(done, agent_name=name, viewer_id=user_id), "outcome": "reopened"}


def _close_open(resolution: str, *, agent_id: str | None = None, group_id: str | None = None) -> int:
    from src.repositories import RequiresPostgresBackend, agent_flags_repo, notifications_inbox_repo

    try:
        repo = agent_flags_repo()
    except RequiresPostgresBackend:
        return 0
    with repo.engine.begin() as conn:
        ids = repo.resolve_open_on(conn, resolution, agent_id=agent_id, recipient_group_id=group_id)
        notifications_inbox_repo().resolve_targets_on(conn, INBOX_KIND, TARGET_TYPE, ids, resolution)
    return len(ids)


def close_for_group(group_id: str) -> int:
    return _close_open(GROUP_DELETED, group_id=group_id)


def close_for_agent(agent_id: str) -> int:
    return _close_open(AGENT_DELETED, agent_id=agent_id)


def _audience(user_id: str) -> tuple[list[str], list[str]]:
    from src.repositories import agents_repo, user_group_members_repo

    groups = list(user_group_members_repo().list_groups_for_user(user_id))
    owned = [str(a["id"]) for a in agents_repo().list_for_user(user_id)]
    return groups, owned


def list_flags(
    user_id: str,
    *,
    agent: str | None = None,
    report: str | None = None,
    state: str = "open",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    from src.repositories import agent_flags_repo

    groups, owned = _audience(user_id)
    size = min(max(limit, 1), LIST_MAX)
    rows = agent_flags_repo().list_visible(
        user_id=user_id,
        group_ids=groups,
        owned_agent_ids=owned,
        agent_id=agent or None,
        report=report or None,
        state=state,
        limit=size + 1,
        offset=max(offset, 0),
    )
    names: dict[str, str] = {}
    cache: dict[str, Any] = {}
    out = []
    for row in rows[:size]:
        agent_id = str(row["agent_id"])
        if agent_id not in names:
            names[agent_id] = _agent_name(agent_id)
        out.append(view(row, agent_name=names[agent_id], viewer_id=user_id, cache=cache))
    return {"data": out, "has_more": len(rows) > size}


def get_flag(user_id: str, flag_id: str) -> dict[str, Any]:
    from src.repositories import agent_flags_repo

    row = agent_flags_repo().get(flag_id)
    if row is None:
        raise FlagRefusal(404, "flag_not_found")
    groups, owned = _audience(user_id)
    visible = (
        str(row.get("recipient_user_id") or "") == user_id
        or str(row.get("recipient_group_id") or "") in groups
        or str(row.get("raised_for_user_id") or "") == user_id
        or str(row["agent_id"]) in owned
    )
    if not visible:
        raise FlagRefusal(404, "flag_not_found")
    return view(row, agent_name=_agent_name(str(row["agent_id"])), viewer_id=user_id)


def _recipient_view(row: Mapping[str, Any], cache: dict[str, Any] | None = None) -> dict[str, Any]:
    key = f"to:{row.get('recipient_group_id') or ''}:{row.get('recipient_user_id') or ''}"
    if cache is not None and key in cache:
        return cache[key]
    out = _recipient_lookup(row)
    if cache is not None:
        cache[key] = out
    return out


def _recipient_lookup(row: Mapping[str, Any]) -> dict[str, Any]:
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


def view(
    row: Mapping[str, Any], *, agent_name: str, viewer_id: str, cache: dict[str, Any] | None = None
) -> dict[str, Any]:
    show_run = sees_run(row, viewer_id)
    return {
        "id": row["id"],
        "key": row["flag_key"],
        "kind": row["kind"],
        "state": "resolved" if row.get("resolved_at") else "open",
        "title": row["title"],
        "body": row.get("body"),
        "link": row.get("link"),
        "document_number": row.get("document_number"),
        "documents": list(row.get("documents") or ([row["document_number"]] if row.get("document_number") else [])),
        "amounts": list(row.get("amounts") or []),
        "report": row.get("report"),
        "report_label": row.get("report_label"),
        "line": row.get("line"),
        "check": row.get("check_label"),
        "period": row.get("period"),
        "blocks_close": bool(row.get("blocks_close")),
        "entity": row.get("entity"),
        "entity_label": row.get("entity_label"),
        "action": {"label": row["action_label"], "link": row.get("action_link")} if row.get("action_label") else None,
        "agent": {"id": row["agent_id"], "name": agent_name, "avatar": _agent_look(str(row["agent_id"]), cache)},
        "to": _recipient_view(row, cache),
        "run_id": row.get("run_id") if show_run else None,
        "run_url": run_url(row) if show_run else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "resolved_at": row.get("resolved_at"),
        "resolution": row.get("resolution"),
        "resolved_by": _resolved_by(row, cache),
        "dismissed_by_you": bool(row.get("resolved_at"))
        and str(row.get("resolved_by_user_id") or "") == str(viewer_id),
        "back_again": _back_again(row, cache),
    }


def _resolved_by(row: Mapping[str, Any], cache: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if not row.get("resolved_at"):
        return None
    if row.get("resolved_by_user_id"):
        person = str(row["resolved_by_user_id"])
        return {"type": "person", "id": person, "name": _person_name(person, cache)}
    return {"type": "agent", "id": None, "name": None}


def _back_again(row: Mapping[str, Any], cache: dict[str, Any] | None = None) -> dict[str, Any] | None:
    last = row.get("last_dismissal")
    if row.get("resolved_at") or not isinstance(last, Mapping) or not last.get("reason"):
        return None
    by = str(last.get("by") or "")
    return {
        "reason": last.get("reason"),
        "at": last.get("at"),
        "by": {"id": by, "name": _person_name(by, cache) if by else None},
    }
