from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PERSONAL_KIND = "user_stated_self"

SIGNAL_KINDS = ("user_taught", "user_corrected", "source_gap", "knowledge_missing", PERSONAL_KIND)

ORGANISATION_KINDS = frozenset(SIGNAL_KINDS) - {PERSONAL_KIND}

EXCERPTABLE_KINDS = frozenset({"user_taught", "user_corrected", "source_gap"})

USER_EVIDENCE_KINDS = frozenset({"user_taught", "user_corrected"})

MAX_KNOWLEDGE_SIGNALS = 5

MAX_PERSONAL_SIGNALS = 3

MAX_SUBJECT_CHARS = 120


@dataclass(frozen=True)
class KnowledgeSignalRef:
    kind: str
    subject: str
    turn_ids: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "subject": self.subject, "turn_ids": list(self.turn_ids)}


def _valid_turn_ids(raw: Any, message_count: int) -> tuple[int, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(
        sorted(
            {
                value
                for value in raw
                if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < message_count
            }
        )
    )


def parse_knowledge_signals(value: Any, *, message_count: int) -> tuple[KnowledgeSignalRef, ...]:
    if not isinstance(value, list):
        return ()
    parsed: list[KnowledgeSignalRef] = []
    personal_count = organisation_count = 0
    seen: set[tuple[str, str]] = set()
    for entry in value:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("kind")
        subject = entry.get("subject")
        if kind not in SIGNAL_KINDS or not isinstance(subject, str) or not subject.strip():
            continue
        turn_ids = _valid_turn_ids(entry.get("turn_ids"), message_count)
        if not turn_ids:
            continue
        subject = subject.strip()[:MAX_SUBJECT_CHARS]
        key = (kind, subject.lower())
        if key in seen:
            continue
        seen.add(key)
        personal = kind == PERSONAL_KIND
        if personal and personal_count == MAX_PERSONAL_SIGNALS:
            continue
        if not personal and organisation_count == MAX_KNOWLEDGE_SIGNALS:
            continue
        parsed.append(KnowledgeSignalRef(kind=kind, subject=subject, turn_ids=turn_ids))
        if personal:
            personal_count += 1
        else:
            organisation_count += 1
        if personal_count == MAX_PERSONAL_SIGNALS and organisation_count == MAX_KNOWLEDGE_SIGNALS:
            break
    return tuple(parsed)
