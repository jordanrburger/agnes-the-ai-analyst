from __future__ import annotations

from typing import Any

ANSWER_SYSTEM = "You answer questions about a person's past conversations using only the memory you are given."

ANSWER_PROMPT = """<memory>
{context}
</memory>

Today is {today}.
Question: {question}

Answer from the memory above. Be concise: a short phrase or one sentence. When the memory dates an event, \
give an absolute date rather than a relative one. If the memory does not contain the answer, say that you do not know."""

ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def answer(extractor: Any, *, context: str, today: str, question: str) -> str:
    raw = extractor.extract_json(
        ANSWER_PROMPT.format(context=context, today=today, question=question),
        max_tokens=300,
        json_schema=ANSWER_SCHEMA,
        schema_name="answer",
        system=ANSWER_SYSTEM,
    )
    return str(raw.get("answer") or "").strip()
