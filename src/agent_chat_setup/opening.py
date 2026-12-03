from __future__ import annotations

from typing import Any

from src.agent_chat_setup.check_before import (
    CHECK_BEFORE,
    DEFAULT_CHECK_BEFORE,
    check_before_of,
    with_check_before_removed,
)

OPENING: dict[str, dict[str, str]] = {
    "en": {
        "ask_job": "Hi, I'm **{name}**. **What should I do for you?** Tell me in a sentence or two.",
        "ready": "Hi, I'm **{name}**. What can I do for you?",
    },
    "cs": {
        "ask_job": "Ahoj, jsem **{name}**. **Co pro tebe mám dělat?** Napiš mi to jednou nebo dvěma větami.",
        "ready": "Ahoj, jsem **{name}**. S čím ti můžu pomoct?",
    },
}


def _language(language: str) -> str:
    return language if language in OPENING else "en"


def job_question(name: str, *, language: str = "en") -> str:
    return OPENING[_language(language)]["ask_job"].format(name=name)


def _owner_language(agent: dict[str, Any]) -> str:
    from src.person_language import detect, person_language

    own = detect([str(agent.get("greeting") or ""), _job(agent)])
    return own or person_language(str(agent.get("owner_user_id") or "") or None)


def _job(agent: dict[str, Any]) -> str:
    return with_check_before_removed(str(agent.get("system_prompt") or "")).strip()


def _setup_open(agent: dict[str, Any]) -> bool:
    return not _job(agent) or check_before_of(str(agent.get("system_prompt") or "")) is None


def ready_greeting(agent: dict[str, Any]) -> str:
    own = str(agent.get("greeting") or "").strip()
    if own:
        return own
    return OPENING[_language(_owner_language(agent))]["ready"].format(name=str(agent.get("name") or "your agent"))


def seed_opening(agent: dict[str, Any], conversation_id: str) -> None:
    from src.agent_chat_setup.names import is_placeholder_name
    from src.repositories import agent_conversation_repo

    if is_placeholder_name(agent.get("name")) and not _job(agent):
        text = job_question(str(agent.get("name") or "your agent"), language=_owner_language(agent))
        client_msg_id = f"agent-setup-{agent['id']}"
    else:
        text = ready_greeting(agent)
        client_msg_id = f"agent-greeting-{agent['id']}"
    agent_conversation_repo().append_opening(session_id=conversation_id, content=text, client_msg_id=client_msg_id)


SETUP_WITHDRAWN = (
    "The setup questions in your opening message are withdrawn: you are ready to work. Never ask them again, "
    "never mention them and never wait for an answer to them. "
)

JOB_OPEN = (
    "Your opening message asked what you should do, and your job is still unsaved. It never blocks work. "
    'A description of your own lasting work ("watch our churn every week", or a bare purpose such as '
    '"weekly report of X") is your job: save it with `agent_settings_update` as `instructions`. '
    "A request (a question, a task to do now, or creating an agent) is not your job: never save it as "
    "`instructions`; do it right away. "
    '"Create (a new) agent…" or "another agent" always means a separate agent: create it with '
    "`create_agent_from_conversation` at once, without a clarifying question. "
    "A message with both saves the job first, then does the request. After a request, do not ask for your job "
    "again. "
)

NO_CHECK_SAVED = (
    "No check-before rule is saved for you: until the person sets one, check with them "
    f"{CHECK_BEFORE[DEFAULT_CHECK_BEFORE]}. When they tell you what to check with them before acting, save it with "
    "`agent_settings_update` as `check_before`; never ask them for it."
)

NAMES_ITSELF = (
    "[Your name is still `New agent`. When the person tells you your job, save it, and in the same "
    "`agent_settings_update` call set `name` to a short name for that job (two to four words, at most 40 "
    "characters, no quotes) and `role` to one line on what you do. Tell them your new name in one sentence and "
    "that they can rename you. A request that is not your job does not name you.]"
)


def ready_turn_note(agent: dict[str, Any], session_id: str) -> str:
    from src.agent_chat_setup.names import is_placeholder_name
    from src.repositories import chat_message_repo

    messages = chat_message_repo()
    asked = messages.get_message_by_client_msg_id(session_id, f"agent-setup-{agent['id']}") is not None
    greeted = asked or messages.get_message_by_client_msg_id(session_id, f"agent-greeting-{agent['id']}") is not None
    if not greeted:
        return ""
    if is_placeholder_name(agent.get("name")):
        opening = JOB_OPEN if asked and not _job(agent) else ""
    else:
        opening = SETUP_WITHDRAWN if asked and _setup_open(agent) else ""
    unchecked = NO_CHECK_SAVED if check_before_of(str(agent.get("system_prompt") or "")) is None else ""
    note = f"{opening}{unchecked}".strip()
    return f"[{note}]" if note else ""


def setup_turn_note(agent_id: str, session_id: str) -> str:
    from src.agent_chat_setup.names import is_placeholder_name
    from src.agent_chat_setup.switch import enabled
    from src.repositories import agents_repo

    if not enabled():
        return ""
    agent = agents_repo().get_by_id(agent_id)
    if agent is None:
        return ""
    note = ready_turn_note(agent, session_id)
    if not is_placeholder_name(agent.get("name")):
        return note
    return f"{note}{NAMES_ITSELF}"
