from __future__ import annotations

import math
import re
from collections import Counter

from scripts.bench_memory.items import Item

_TOKEN = re.compile(r"\w+")


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text.lower())


def top_turns(item: Item, query: str, *, k: int, k1: float = 1.5, b: float = 0.75) -> list[dict]:
    entries = item.dated_turns()
    documents = [_tokens(f"{turn.speaker} {turn.text}") for _session, turn in entries]
    if not documents:
        return []
    average = sum(len(d) for d in documents) / len(documents)
    frequency = Counter(term for document in documents for term in set(document))
    total = len(documents)
    terms = set(_tokens(query))
    scored = []
    for position, document in enumerate(documents):
        counts = Counter(document)
        score = 0.0
        for term in terms:
            if term not in counts:
                continue
            idf = math.log(1 + (total - frequency[term] + 0.5) / (frequency[term] + 0.5))
            tf = counts[term]
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(document) / average))
        scored.append((score, position))
    best = sorted(scored, key=lambda pair: (-pair[0], pair[1]))[:k]
    chosen = sorted(position for _score, position in best)
    return [
        {
            "date": entries[p][0].date_text,
            "speaker": entries[p][1].speaker,
            "text": entries[p][1].text,
            "turn_id": entries[p][1].turn_id,
        }
        for p in chosen
    ]


def render(turns: list[dict]) -> str:
    return "\n".join(f"({t['date']}) {t['speaker']}: {t['text']}" for t in turns)
