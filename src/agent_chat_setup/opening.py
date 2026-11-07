from __future__ import annotations

from typing import Any

from src.agent_chat_setup.check_before import (
    CHECK_BEFORE,
    DEFAULT_CHECK_BEFORE,
    check_before_of,
    with_check_before_removed,
)

SETUP_FENCE = "setup_choices"


def opening_text(name: str, *, ask_job: bool) -> str:
    choices = "\n".join(f"{index}. {text[0].upper()}{text[1:]}" for index, text in enumerate(CHECK_BEFORE.values(), 1))
    intro = f"Hi, I'm **{name}**. Before I start:" if ask_job else f"Hi, I'm **{name}**. One question before I start:"
    job = "**What should I do for you?** Tell me in a sentence or two.\n\n" if ask_job else ""
    return (
        f"{intro}\n\n{job}**What should I check with you before acting?**\n\n{choices}\n\n"
        f"Answer 1–4, or S to skip: I'll ask {CHECK_BEFORE[DEFAULT_CHECK_BEFORE]}.\n\n"
        f"{_choices_fence()}"
    )


def _job(agent: dict[str, Any]) -> str:
    return with_check_before_removed(str(agent.get("system_prompt") or "")).strip()


def open_questions(agent: dict[str, Any]) -> bool:
    return not _job(agent) or check_before_of(str(agent.get("system_prompt") or "")) is None


def seed_opening(agent: dict[str, Any], conversation_id: str) -> None:
    from app.chat.types import DuplicateClientMessage
    from src.repositories import chat_message_repo

    if not open_questions(agent):
        return
    text = opening_text(str(agent.get("name") or "your agent"), ask_job=not _job(agent))
    try:
        chat_message_repo().append_message(
            session_id=conversation_id,
            role="assistant",
            content=text,
            client_msg_id=f"agent-setup-{agent['id']}",
        )
    except DuplicateClientMessage:
        return


def setup_turn_note(agent_id: str, session_id: str) -> str:
    from src.agent_chat_setup.switch import enabled
    from src.repositories import agents_repo, chat_message_repo

    if not enabled():
        return ""
    agent = agents_repo().get_by_id(agent_id)
    if agent is None or not open_questions(agent):
        return ""
    if chat_message_repo().get_message_by_client_msg_id(session_id, f"agent-setup-{agent_id}") is None:
        return ""
    choices = ", ".join(f"{index} `{choice}`" for index, choice in enumerate(CHECK_BEFORE, 1))
    still_open = []
    if not _job(agent):
        still_open.append("what you should do")
    if check_before_of(str(agent.get("system_prompt") or "")) is None:
        still_open.append(
            f"what to check with them before acting ({choices}; S or a skip means `{DEFAULT_CHECK_BEFORE}`)"
        )
    return (
        f"[Your setup is still open. Still unanswered: {' and '.join(still_open)}. If this message answers a "
        "setup question, "
        "save the answer now with `agent_settings_update` (the job as `instructions`, the other as `check_before`) "
        "before anything else, then ask only what is still open. Do not start the work until both are answered. "
        "When you ask what to check before acting, end your reply with this block, unchanged, so the person can "
        f"answer with a click or a key:\n{_choices_fence()}]"
    )


def _choices_fence() -> str:
    keys = "\n".join(f"- {choice}: {text[0].upper()}{text[1:]}" for choice, text in CHECK_BEFORE.items())
    return f"```{SETUP_FENCE}\n{keys}\n```"
