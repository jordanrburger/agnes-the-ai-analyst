from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from src.semantic.addresses import glossary_entries

_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`")
_GENERIC_NOUNS = frozenset(
    {
        "dataset",
        "table",
        "row",
        "record",
        "column",
        "field",
        "metric",
        "measure",
        "dimension",
        "relationship",
        "model",
        "view",
        "entry",
    }
)


@dataclass(frozen=True)
class VolatileCount:
    number: str
    noun: str
    excerpt: str

    def to_dict(self) -> dict:
        return asdict(self)


def _normalised(name: str) -> str:
    return " ".join(str(name).replace("_", " ").replace(".", " ").split()).casefold()


def _variants(noun: str) -> set[str]:
    base = _normalised(noun)
    if not base:
        return set()
    out = {base}
    if base.endswith("s"):
        out.add(base[:-1])
    else:
        out.add(f"{base}s")
    if base.endswith("y"):
        out.add(f"{base[:-1]}ies")
    return out


def _noun_alternation(nouns: Sequence[str]) -> str:
    variants: set[str] = set()
    for noun in nouns:
        variants |= _variants(noun)
    escaped = sorted((re.escape(v).replace(r"\ ", r"\s+") for v in variants), key=len, reverse=True)
    return "|".join(escaped)


def find_volatile_counts(text: str, nouns: Sequence[str]) -> list[VolatileCount]:
    alternation = _noun_alternation(nouns)
    if not alternation:
        return []
    pattern = re.compile(
        r"(?<![\w#$.,/:'-])(\d{1,3}(?:,\d{3})+|\d+)(?![\w.,/:%'-])\s+(?:[a-z][\w-]*\s+){0,1}?("
        + alternation
        + r")\b",
        re.IGNORECASE,
    )
    masked = _QUOTED.sub(lambda m: " " * len(m.group(0)), text)
    found: list[VolatileCount] = []
    for match in pattern.finditer(masked):
        raw = match.group(1)
        significant = raw.replace(",", "").lstrip("0")
        if len(significant) <= 4:
            value = int(significant or "0")
            if value < 2:
                continue
            if len(raw) == 4 and 1900 <= value <= 2100:
                continue
        found.append(VolatileCount(number=raw, noun=match.group(2), excerpt=text[match.start() : match.end()]))
    return found


def nouns_from_document(document_json: dict) -> list[str]:
    nouns: set[str] = set(_GENERIC_NOUNS)
    for model in (document_json or {}).get("semantic_model") or []:
        if not isinstance(model, dict):
            continue
        for dataset in model.get("datasets") or []:
            if not isinstance(dataset, dict):
                continue
            for name in (dataset.get("name"), str(dataset.get("source") or "").rsplit(".", 1)[-1]):
                normalised = _normalised(name or "")
                if normalised:
                    nouns.add(normalised)
                    nouns.add(normalised.split()[-1])
        for entry in glossary_entries(model):
            normalised = _normalised(entry.get("term") or "")
            if normalised:
                nouns.add(normalised)
    return sorted(nouns)
