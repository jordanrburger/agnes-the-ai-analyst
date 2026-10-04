"""Head-version keywords read as topics: lowercase, collapsed whitespace, stoplist dropped."""

from __future__ import annotations

TOPIC_STOPLIST = frozenset({"draft", "final", "artifact", "artifacts", "agnes", "document", "within"})


def normalize_topic(raw: str) -> str | None:
    if not isinstance(raw, str):
        return None
    value = " ".join(raw.lower().split())
    if not value or value in TOPIC_STOPLIST:
        return None
    return value


def row_topics(keywords: list[str] | None, limit: int = 2) -> list[str]:
    out: list[str] = []
    for raw in keywords or []:
        topic = normalize_topic(raw)
        if topic and topic not in out:
            out.append(topic)
            if len(out) >= limit:
                break
    return out
