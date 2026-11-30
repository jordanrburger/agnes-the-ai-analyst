from __future__ import annotations

import logging
from typing import Any

from src.agent_chat_setup.check_before import (
    CHECK_BEFORE,
    DEFAULT_CHECK_BEFORE,
    check_before_of,
    with_check_before_removed,
)

logger = logging.getLogger(__name__)

SETUP_FENCE = "setup_choices"

OPENING: dict[str, dict[str, str]] = {
    "en": {
        "intro": "Hi, I'm **{name}**. One question before I start:",
        "intro_job": "Hi, I'm **{name}**. Before I start:",
        "job": "**What should I do for you?** Tell me in a sentence or two.",
        "check": "**What should I check with you before acting?**",
        "answer": "Answer 1–4, or S to skip: I'll ask {default}.",
        "ready": "Hi, I'm **{name}**. What can I do for you?",
    },
    "cs": {
        "intro": "Ahoj, jsem **{name}**. Než začnu, jedna otázka:",
        "intro_job": "Ahoj, jsem **{name}**. Než začnu:",
        "job": "**Co pro tebe mám dělat?** Napiš mi to jednou nebo dvěma větami.",
        "check": "**Na co se tě mám zeptat, než něco udělám?**",
        "answer": "Odpověz 1–4, nebo S pro přeskočení: zeptám se {default}.",
        "ready": "Ahoj, jsem **{name}**. S čím ti můžu pomoct?",
    },
}

CHECK_BEFORE_SHOWN: dict[str, dict[str, str]] = {
    "en": CHECK_BEFORE,
    "cs": {
        "writes": "před jakýmkoli zápisem, odesláním nebo smazáním",
        "outside": "před čímkoli, co opouští Agnes: odesláním, sdílením nebo zveřejněním",
        "deletes": "před smazáním čehokoli nebo utracením peněz",
        "every_step": "před každým krokem: nejdřív mi ukaž plán",
    },
}


def _language(language: str) -> str:
    return language if language in OPENING else "en"


def _shown(choice: str, language: str) -> str:
    return CHECK_BEFORE_SHOWN[_language(language)][choice]


def _capital(text: str) -> str:
    return f"{text[0].upper()}{text[1:]}"


def opening_text(name: str, *, ask_job: bool, language: str = "en", greeting: str = "") -> str:
    lang = _language(language)
    words = OPENING[lang]
    choices = "\n".join(f"{index}. {_capital(_shown(choice, lang))}" for index, choice in enumerate(CHECK_BEFORE, 1))
    own_greeting = "" if ask_job else greeting.strip()
    intro = own_greeting or (words["intro_job"] if ask_job else words["intro"]).format(name=name)
    job = f"{words['job']}\n\n" if ask_job else ""
    return (
        f"{intro}\n\n{job}{words['check']}\n\n{choices}\n\n"
        f"{words['answer'].format(default=_shown(DEFAULT_CHECK_BEFORE, lang))}\n\n"
        f"{_choices_fence(lang)}"
    )


def _owner_language(agent: dict[str, Any]) -> str:
    from src.person_language import detect, person_language

    own = detect([str(agent.get("greeting") or ""), _job(agent)])
    return own or person_language(str(agent.get("owner_user_id") or "") or None)


def _job(agent: dict[str, Any]) -> str:
    return with_check_before_removed(str(agent.get("system_prompt") or "")).strip()


def open_questions(agent: dict[str, Any]) -> bool:
    return not _job(agent) or check_before_of(str(agent.get("system_prompt") or "")) is None


def ready_greeting(agent: dict[str, Any]) -> str:
    own = str(agent.get("greeting") or "").strip()
    if own:
        return own
    return OPENING[_language(_owner_language(agent))]["ready"].format(name=str(agent.get("name") or "your agent"))


def seed_opening(agent: dict[str, Any], conversation_id: str) -> None:
    from src.agent_chat_setup.names import is_placeholder_name
    from src.agent_chat_setup.switch import opens_ready
    from src.repositories import agent_conversation_repo

    greeting = str(agent.get("greeting") or "").strip()
    if opens_ready() and not is_placeholder_name(agent.get("name")):
        text = ready_greeting(agent)
        client_msg_id = f"agent-greeting-{agent['id']}"
    elif open_questions(agent):
        text = opening_text(
            str(agent.get("name") or "your agent"),
            ask_job=not _job(agent),
            language=_owner_language(agent),
            greeting=greeting,
        )
        client_msg_id = f"agent-setup-{agent['id']}"
    else:
        text = greeting
        client_msg_id = f"agent-greeting-{agent['id']}"
    if not text:
        return
    starters = (
        starter_templates(str(agent.get("owner_user_id") or "")) if is_placeholder_name(agent.get("name")) else []
    )
    if starters:
        chips = "\n".join(f"- Start from the “{name}” template" for _, name in starters)
        offer = "Or start from a template, or see [all templates](/agents?from_template=1)."
        fence = f"```{SETUP_FENCE}"
        head, _, tail = text.partition(fence)
        text = f"{head}{offer}\n\n{fence}{tail}" if tail else f"{text}\n\n{offer}"
        text = f"{text}\n\n```next_actions\n{chips}\n```"
    agent_conversation_repo().append_opening(session_id=conversation_id, content=text, client_msg_id=client_msg_id)


SETUP_WITHDRAWN = (
    "The setup questions in your opening message are withdrawn: you are ready to work. Never ask them again, "
    "never mention them and never wait for an answer to them. "
)

NO_CHECK_SAVED = (
    "No check-before rule is saved for you: until the person sets one, check with them "
    f"{CHECK_BEFORE[DEFAULT_CHECK_BEFORE]}. When they tell you what to check with them before acting, save it with "
    "`agent_settings_update` as `check_before`; never ask them for it."
)


def ready_turn_note(agent: dict[str, Any], session_id: str) -> str:
    from src.repositories import chat_message_repo

    messages = chat_message_repo()
    asked = messages.get_message_by_client_msg_id(session_id, f"agent-setup-{agent['id']}") is not None
    greeted = asked or messages.get_message_by_client_msg_id(session_id, f"agent-greeting-{agent['id']}") is not None
    if not greeted:
        return ""
    withdrawn = SETUP_WITHDRAWN if asked and open_questions(agent) else ""
    unchecked = NO_CHECK_SAVED if check_before_of(str(agent.get("system_prompt") or "")) is None else ""
    note = f"{withdrawn}{unchecked}".strip()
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
    note = _open_setup_note(agent, agent_id, session_id)
    if not is_placeholder_name(agent.get("name")):
        return note
    starters = starter_templates(str(agent.get("owner_user_id") or ""))
    offered = (
        "[Your opening offered these templates: "
        + "; ".join(f"“{name}” (id `{template_id}`)" for template_id, name in starters)
        + ". When the person picks one, or names another template, call `agent_template_apply` with its id "
        "(`agent_templates_list` finds other ids), then tell them what was set and that a card holds the rest.]"
        if starters
        else ""
    )
    return f"{note}{NAMES_ITSELF}{offered}"


STARTER_TEMPLATES = 3


def starter_templates(owner_id: str) -> list[tuple[str, str]]:
    from app.api.agent_templates import list_agent_templates
    from app.instance_config import get_agent_builder_retired

    if not owner_id or not get_agent_builder_retired():
        return []
    try:
        sections = {s["key"]: s["templates"] for s in list_agent_templates({"id": owner_id})["sections"]}
    except Exception:
        logger.warning("starter templates unavailable for %s", owner_id, exc_info=True)
        return []
    people = sorted([*sections.get("team", []), *sections.get("mine", [])], key=lambda t: -int(t["used_count"] or 0))
    return [(t["id"], t["name"]) for t in [*people, *sections.get("builtin", [])][:STARTER_TEMPLATES]]


NAMES_ITSELF = (
    "[Your name is still `New agent`. When the person tells you your job, save it, and in the same "
    "`agent_settings_update` call set `name` to a short name for that job (two to four words, at most 40 "
    "characters, no quotes) and `role` to one line on what you do. Tell them your new name in one sentence and "
    "that they can rename you. A request that is not your job does not name you.]"
)


def _open_setup_note(agent: dict[str, Any], agent_id: str, session_id: str) -> str:
    from src.agent_chat_setup.names import is_placeholder_name
    from src.agent_chat_setup.switch import opens_ready
    from src.repositories import chat_message_repo

    if opens_ready() and not is_placeholder_name(agent.get("name")):
        return ready_turn_note(agent, session_id)
    if not open_questions(agent):
        return ""
    if chat_message_repo().get_message_by_client_msg_id(session_id, f"agent-setup-{agent_id}") is None:
        return ""
    choices = ", ".join(f"{index} `{choice}`" for index, choice in enumerate(CHECK_BEFORE, 1))
    saved_check = check_before_of(str(agent.get("system_prompt") or ""))
    still_open = []
    if not _job(agent):
        still_open.append("what you should do")
    if saved_check is None:
        still_open.append(
            f"what to check with them before acting ({choices}; S or a skip means `{DEFAULT_CHECK_BEFORE}`)"
        )
    check_until_answered = (
        f"until they answer, check with them {CHECK_BEFORE[DEFAULT_CHECK_BEFORE]} (`{DEFAULT_CHECK_BEFORE}`)"
        if saved_check is None
        else "check with them as your saved check-before rule says"
    )
    return (
        f"[Your setup is still open. Still unanswered: {' and '.join(still_open)}. Setup never blocks work. "
        "First decide what this message is. "
        'A description of your own lasting work ("watch our churn every week", or a bare purpose such as '
        '"weekly report of X") is your job: save it with `agent_settings_update` as `instructions`, and an answer '
        "to what to check before acting as `check_before`, then ask only what is still open. "
        "Save `check_before` only from their own answer to that question, never a default you assumed. "
        "A request (a question, a task to do now, or creating an agent) is not your job: never save it as "
        f"`instructions`; do it right away, and {check_until_answered}. "
        '"Create (a new) agent…" or "another agent" always means a separate agent: create it with '
        "`create_agent_from_conversation` at once, without a clarifying question. "
        "A message with both saves the job first, then does the request. "
        "After a request, do not ask the setup questions again; the person answers them when they want. "
        "Only when this reply asks what to check before acting, end it with this block, unchanged, so the person "
        f"can answer with a click or a key; otherwise leave it out:\n{_choices_fence(_owner_language(agent))}]"
    )


def _choices_fence(language: str = "en") -> str:
    keys = "\n".join(f"- {choice}: {_capital(_shown(choice, language))}" for choice in CHECK_BEFORE)
    return f"```{SETUP_FENCE}\n{keys}\n```"
