from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from src.agent_tasks.working_days import add_working_time, zone_of
from src.repositories import agent_questions_pg as qstore
from src.repositories.agent_pauses_pg import is_paused_on, lock_agent_shared_on

logger = logging.getLogger(__name__)

OWNER = "owner"
BACKUP = "backup"
MANAGER = "manager"
DEFAULT_HOURS = 4
MAX_MANAGER_STEPS = 12
BATCH = 50


def hours() -> int:
    from app.instance_config import get_value

    raw = get_value("people", "handover_after_hours", default=None)
    if raw is None or isinstance(raw, bool):
        return DEFAULT_HOURS
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_HOURS
    return number if number > 0 else DEFAULT_HOURS


def enabled() -> bool:
    from src.people.switch import people_enabled

    return people_enabled()


def applies(approval: dict[str, str] | None, contact_id: str, run: dict[str, Any]) -> bool:
    from src.agent_tasks.commands import _outside_origin_of

    return (
        approval is None
        and str(contact_id) == str(run["owner_user_id"])
        and enabled()
        and _outside_origin_of(run) is None
    )


def due_for_owner(now: datetime, zone_name: str) -> datetime:
    return add_working_time(now, timedelta(hours=hours()), zone_of(zone_name))


def _active(account: dict[str, Any] | None) -> bool:
    return account is not None and account.get("active") is not False and account.get("deactivated_at") is None


def _label(account: dict[str, Any] | None, email: str) -> str:
    return str((account or {}).get("name") or "").strip() or email


def _wait_phrase() -> str:
    count = hours()
    return f"{count} working hour" if count == 1 else f"{count} working hours"


def _manager_of(base_email: str, chain: set[str], hidden: dict[str, str]) -> tuple[dict[str, Any], str] | None:
    from src.people.hidden import is_hidden
    from src.repositories import directory_repo, users_repo
    from src.service_accounts import is_person
    from src.user_identity import normalize_email

    email = normalize_email(base_email)
    subject = email
    seen = {email}
    for _ in range(MAX_MANAGER_STEPS):
        attributes = directory_repo().attributes_by_email([email]).get(email) or {}
        manager_email = normalize_email(attributes.get("manager_email"))
        if not manager_email or manager_email in seen:
            return None
        seen.add(manager_email)
        account = users_repo().get_by_email_ci(manager_email)
        concealed = is_hidden({"email": manager_email, "user_id": account["id"] if account else None}, hidden)
        if (
            _active(account)
            and account is not None
            and is_person(account)
            and str(account["id"]) not in chain
            and not concealed
        ):
            return account, subject
        email = manager_email
        if not concealed:
            subject = manager_email
    return None


def next_person(agent: dict[str, Any], question: dict[str, Any], hops: list[dict[str, Any]]) -> dict[str, Any] | None:
    from src.people.hidden import hidden_people, is_hidden
    from src.repositories import agent_questions_repo, users_repo

    chain = {str(h["user_id"]) for h in hops} | {str(question["addressee_user_id"])}
    hidden = hidden_people()
    owner_hop = hops[0]
    owner_label = _label(users_repo().get_by_id(str(owner_hop["user_id"])), str(owner_hop.get("email") or ""))
    agent_name = str(agent.get("name") or "the agent")
    wait = _wait_phrase()
    if hops[-1]["role"] == OWNER:
        backup = agent_questions_repo().backups_for([str(agent["id"])]).get(str(agent["id"]))
        if backup and str(backup["user_id"]) not in chain and not is_hidden(backup, hidden):
            return {
                "user_id": str(backup["user_id"]),
                "email": backup["email"],
                "name": backup.get("name"),
                "role": BACKUP,
                "reason": f"You are {owner_label}'s backup for {agent_name}; {owner_label} did not answer for {wait}.",
            }
    base = next(h for h in reversed(hops) if h["role"] != BACKUP)
    found = _manager_of(str(base["email"]), chain, hidden)
    if found is None:
        return None
    account, subject_email = found
    subject = _label(users_repo().get_by_email_ci(subject_email), subject_email)
    reason = (
        f"You are {subject}'s manager; {subject} did not answer {agent_name}'s question for {wait}."
        if subject_email == str(owner_hop["email"]).strip().lower()
        else f"You are {subject}'s manager; {agent_name}'s question to {owner_label} went unanswered for {wait} "
        f"and {subject} did not pick it up."
    )
    return {
        "user_id": str(account["id"]),
        "email": account["email"],
        "name": account.get("name"),
        "role": MANAGER,
        "reason": reason,
    }


def _chat_agent(user_id: str, agent_id: str) -> str | None:
    from src.agent_tasks.questions import _may_run
    from src.chief_of_staff import provisioning

    if _may_run(user_id, agent_id):
        return agent_id
    cos = provisioning.ensure_if_enabled(user_id)
    return str(cos["id"]) if cos else None


def hand_over(question_id: str, now: datetime | None = None) -> str:
    from app.chat.agent_notify import link_for
    from app.chat.agent_conversations import new_thread_session_id
    from src.agent_tasks import questions
    from src.agent_tasks.commands import _conversations, _notify_enabled, _notify_title, _repo
    from src.repositories import agent_notify_outbox_repo, agents_repo, notifications_inbox_repo
    from src.repositories.agent_conversations_pg import AGENT_POST_KEY_PREFIX, TopicClosed

    when = now or datetime.now(UTC)
    repo = _repo()
    with repo.engine.connect() as conn:
        probe = qstore.question_on(conn, question_id)
        hops_seen = qstore.hops_on(conn, question_id) if probe else []
    if probe is None:
        return "gone"
    agent = agents_repo().get_by_id(str(probe["agent_id"])) or {}
    if not hops_seen or not enabled():
        return "stale"
    chosen = next_person(agent, probe, hops_seen)
    target_agent = _chat_agent(chosen["user_id"], str(probe["agent_id"])) if chosen else None
    zone_name = questions.addressee_timezone(chosen["user_id"]) if chosen else "UTC"
    enqueued = False
    conversations = _conversations()
    with repo.engine.begin() as conn:
        lock_agent_shared_on(conn, probe["agent_id"])
        if is_paused_on(conn, probe["agent_id"]):
            return "paused"
        locked = questions._lock_question_context(conn, question_id)
        if locked is None:
            return "gone"
        question, task = locked
        if (
            question["state"] != "open"
            or question["handover_at"] is None
            or question["handover_at"] > when
            or question["expires_at"] <= when
        ):
            return "stale"
        if task.get("outside_origin"):
            qstore.clear_handover_on(conn, question_id)
            return "stale"
        hops = qstore.hops_on(conn, question_id)
        if len(hops) != len(hops_seen):
            return "stale"
        if chosen is None:
            qstore.clear_handover_on(conn, question_id)
            return "end"
        card_id: str | None = None
        main_id: str | None = None
        if target_agent:
            try:
                main = conversations.ensure_main_on(
                    conn, session_id=new_thread_session_id(), user_email=str(chosen["email"]), agent_id=target_agent
                )
                conversations.lock_thread_on(conn, main.id)
                card = conversations.append_agent_post(
                    conn,
                    session_id=main.id,
                    content=f"{chosen['reason']}\n\n"
                    + questions._card_text(
                        str(agent.get("name") or "Your agent"), question["question_text"], question["tried_text"]
                    ),
                    client_msg_id=f"{AGENT_POST_KEY_PREFIX}{questions.CARD_KEY}:{question_id}",
                )
                card_id = card.message.id
                main_id = main.id
            except (TopicClosed, LookupError):
                logger.warning("question handover: no card for %s on %s", chosen["user_id"], question_id, exc_info=True)
        seq = qstore.add_hop_on(
            conn,
            question_id,
            user_id=chosen["user_id"],
            role=chosen["role"],
            reason=chosen["reason"],
            handed_at=when,
            card_message_id=card_id,
        )
        qstore.set_handover_on(
            conn,
            question_id,
            addressee_user_id=chosen["user_id"],
            handover_at=add_working_time(when, timedelta(hours=hours()), zone_of(zone_name)),
            addressee_message_id=card_id,
        )
        before = hops[-1]
        questions._mirror(
            conn,
            task,
            f"question_handover:{question_id}:{seq}",
            f"{questions._quoted(str(before.get('name') or before.get('email')))} did not answer in "
            f"{_wait_phrase()}, so I handed the question to {questions._quoted(str(chosen['name'] or chosen['email']))} "
            f"({chosen['role']}).",
        )
        title = f"{agent.get('name') or 'An agent'} has a question for you"[:200]
        key = f"question:{question_id}:hop{seq}"
        url = link_for(main_id) if main_id else None
        notifications_inbox_repo().add_on(
            conn,
            user_id=chosen["user_id"],
            kind=questions.KIND_QUESTION,
            title=title,
            event_key=key,
            body=f"{chosen['reason']}\n\n{str(question['question_text'])[: questions.INBOX_BODY_MAX_CHARS]}",
            url=url,
            target_type=questions.TARGET_TYPE,
            target_id=question_id,
        )
        if _notify_enabled() and main_id:
            enqueued = agent_notify_outbox_repo().enqueue_on(
                conn,
                key=key,
                user_id=chosen["user_id"],
                title=_notify_title(title),
                url=url,
                thread_session_id=main_id,
            )
    questions._announce(chosen["user_id"], questions.KIND_QUESTION, title, key, url or "/chat")
    if enqueued:
        questions._kick_notify()
    return "handed"
