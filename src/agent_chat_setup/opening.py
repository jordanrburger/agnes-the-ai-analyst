from __future__ import annotations

from typing import Any

from src.agent_chat_setup.check_before import CHECK_BEFORE, DEFAULT_CHECK_BEFORE, check_before_of

SETUP_FENCE = "setup_choices"


def opening_text(name: str, *, ask_job: bool) -> str:
    choices = "\n".join(f"{index}. {text[0].upper()}{text[1:]}" for index, text in enumerate(CHECK_BEFORE.values(), 1))
    keys = "\n".join(f"- {choice}: {text[0].upper()}{text[1:]}" for choice, text in CHECK_BEFORE.items())
    intro = f"Hi, I'm **{name}**. Before I start:" if ask_job else f"Hi, I'm **{name}**. One question before I start:"
    job = "**What should I do for you?** Tell me in a sentence or two.\n\n" if ask_job else ""
    return (
        f"{intro}\n\n{job}**What should I check with you before acting?**\n\n{choices}\n\n"
        f"Answer 1–4, or S to skip: I'll ask {CHECK_BEFORE[DEFAULT_CHECK_BEFORE]}.\n\n"
        f"```{SETUP_FENCE}\n{keys}\n```"
    )


def open_questions(agent: dict[str, Any]) -> bool:
    return check_before_of(str(agent.get("system_prompt") or "")) is None


def seed_opening(agent: dict[str, Any], conversation_id: str) -> None:
    from app.chat.types import DuplicateClientMessage
    from src.repositories import chat_message_repo

    if not open_questions(agent):
        return
    text = opening_text(
        str(agent.get("name") or "your agent"), ask_job=not str(agent.get("system_prompt") or "").strip()
    )
    try:
        chat_message_repo().append_message(
            session_id=conversation_id,
            role="assistant",
            content=text,
            client_msg_id=f"agent-setup-{agent['id']}",
        )
    except DuplicateClientMessage:
        return
