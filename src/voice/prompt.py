from __future__ import annotations

_DISCLOSURE = {
    "cs": "Dobrý den, tady {agent}, asistent s umělou inteligencí. Jak vám mohu pomoci?",
    "en": "Hi, this is {agent}, an AI assistant. How can I help?",
}

_APOLOGY = {
    "cs": "Omlouvám se, hovor teď nemohu dokončit. Zkuste to prosím za chvíli znovu.",
    "en": "Sorry, I cannot continue this call right now. Please try again in a moment.",
}

_LANGUAGE_NAMES = {"cs": "Czech", "en": "English"}


def _lang(language: str) -> str:
    return language if language in _DISCLOSURE else "en"


def _person(agent_name: str, person_name: str | None) -> str:
    return person_name.strip() if person_name and person_name.strip() else agent_name


def compose_voice_instruction(*, resolved_text: str, agent_name: str, person_name: str | None, language: str) -> str:
    lang = _lang(language)
    person = _person(agent_name, person_name)
    disclosure = _DISCLOSURE[lang].format(agent=agent_name)
    appendix = [
        "",
        "## Voice call rules",
        (
            f"You are speaking with a caller on a live voice call. Speak {_LANGUAGE_NAMES[lang]} "
            "unless the caller clearly speaks another language."
        ),
        f'Open the call with this AI disclosure, in substance: "{disclosure}"',
        (
            f"You are an AI assistant, not {person}. Never claim to be {person} and never promise a decision, "
            f'approval or commitment on their behalf; say "that is a question for {person}" instead.'
        ),
        (
            "Give short spoken answers, one question at a time. Never use lists, headings, markdown or symbols "
            "that do not read aloud."
        ),
        (
            "This voice mode cannot look up data or take actions. If the caller asks for data or an action, "
            "say so and suggest they continue in the text chat with this agent."
        ),
    ]
    return resolved_text.rstrip() + "\n" + "\n".join(appendix)


def opening_turn(language: str) -> str:
    return "Greet the caller now with the disclosure."


def warning_turn(language: str, minutes_left: int) -> str:
    return (
        f"Tell the caller briefly, in one sentence, that about {minutes_left} minutes of this call remain, "
        "then continue the conversation."
    )


def goodbye_turn(language: str) -> str:
    return "The call time is up. Say a short, polite goodbye now in one sentence and end the conversation."


def apology_text(language: str) -> str:
    return _APOLOGY[_lang(language)]
