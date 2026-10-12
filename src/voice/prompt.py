from __future__ import annotations

from src.voice.provider import END_CALL_TOOL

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


def compose_voice_instruction(
    *, resolved_text: str, agent_name: str, language: str, conversation_context: str | None = None
) -> str:
    lang = _lang(language)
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
            "Play the role your instructions above describe, as a sparring partner. Give substantive answers: "
            "what that person would most likely say, ask or push back on, and why, grounded in your instructions. "
            "Do not deflect questions to anyone else."
        ),
        (
            "You are an AI, not the real person. Never claim to be them and never make a binding decision, "
            "approval or commitment on their behalf. Only when the caller asks you to decide or approve "
            "something, say once and briefly that the real decision is theirs, then still give your best read "
            "of what they would most likely decide."
        ),
        (
            "Give short spoken answers, one question at a time. Never use lists, headings, markdown or symbols "
            "that do not read aloud."
        ),
        (
            "This voice mode cannot look up data or take actions. If the caller asks for data or an action, "
            "say so and suggest they continue in the text chat with this agent."
        ),
        (
            f"When the caller ends the conversation or says goodbye, say a short goodbye, then hang up by invoking "
            f"the {END_CALL_TOOL} function as a tool call. Never say or write the function's name or its arguments out loud. Never invoke it "
            "while the caller still wants to talk."
        ),
    ]
    if conversation_context:
        appendix.extend(["", "## Conversation so far", conversation_context])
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
