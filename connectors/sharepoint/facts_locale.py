from __future__ import annotations

import re
from functools import lru_cache
from collections.abc import Callable

CURRENCY_CODES = (
    "USD",
    "EUR",
    "GBP",
    "CHF",
    "CZK",
    "PLN",
    "HUF",
    "RON",
    "BGN",
    "SEK",
    "NOK",
    "DKK",
    "JPY",
    "CNY",
    "INR",
    "CAD",
    "AUD",
    "RUB",
    "UAH",
    "TRY",
    "BRL",
)
CURRENCY_SIGNS = "$€£¥₽₴₹₩₺₪"
_CURRENCY_WORDS = ("Kč", "zł", "Ft", "lei", "kr", "руб", "грн")
_SCALE_WORDS = {
    "k": 1_000.0,
    "thousand": 1_000.0,
    "tis": 1_000.0,
    "тыс": 1_000.0,
    "m": 1_000_000.0,
    "million": 1_000_000.0,
    "mil": 1_000_000.0,
    "mln": 1_000_000.0,
    "mio": 1_000_000.0,
    "млн": 1_000_000.0,
    "bn": 1_000_000_000.0,
    "mld": 1_000_000_000.0,
    "mrd": 1_000_000_000.0,
    "млрд": 1_000_000_000.0,
}

_LETTER = r"[^\W\d_]"
NUMBER = (
    rf"(?<!{_LETTER})"
    r"\d{1,3}(?:(?: \d{3})+|(?:\u00a0\d{3})+|(?:\u202f\d{3})+|(?:['\u2019]\d{3})+|(?:\.\d{3})+|(?:,\d{3})+)(?:[.,]\d+)?"
    r"|\d+(?:[.,]\d+)?"
)
_SCALE = "|".join(sorted((re.escape(w) for w in _SCALE_WORDS), key=len, reverse=True))
_ABBREVIATED_SCALES = "|".join(w for w in _SCALE_WORDS if 3 <= len(w) <= 4)
_CODES = "|".join(CURRENCY_CODES)
_WORDS = "|".join(re.escape(w) for w in _CURRENCY_WORDS)
_SIGNS = f"[{re.escape(CURRENCY_SIGNS)}]"

_NUMBER_PATTERN = re.compile(
    rf"({NUMBER})(?:\s?({_SCALE})\.?(?![\w]))?(?:(?!\w)|(?=(?:{_CODES}|{_WORDS})(?![\w])))", re.IGNORECASE
)
_GROUP_SPACE = r"[ \u00a0\u202f]"
_GROUPED_START = (
    r"(?<!\d)(?<!\d[.,'\u2019])"
    rf"(?<!(?<!\w)\d{_GROUP_SPACE})(?<!(?<!\w)\d\d{_GROUP_SPACE})(?<!(?<!\w)\d\d\d{_GROUP_SPACE})"
)
_SPACED_LETTER = r"[A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u024f\u0370-\u03ff\u0400-\u04ff]"
_START = rf"{_GROUPED_START}(?<!{_SPACED_LETTER})"
_PREFIXED_NUMBER = rf"{_GROUPED_START}(?>{NUMBER})"
_AMOUNT_NUMBER = rf"{_START}(?>{NUMBER})"
AMOUNT = re.compile(
    rf"(?:(?:{_CODES})\s?|(?<![A-Za-z{re.escape(CURRENCY_SIGNS)}!]){_SIGNS}){_PREFIXED_NUMBER}(?:\s?(?i:{_SCALE})\.?)?(?![\w])"
    rf"|{_AMOUNT_NUMBER}\s?(?:(?i:{_SCALE})\.?\s?)?(?:{_CODES}|{_WORDS}|{_SIGNS})(?![\w])"
    rf"|{_AMOUNT_NUMBER}\s?%"
    rf"|{_AMOUNT_NUMBER}\s?out of\s?\d+"
    rf"|{_AMOUNT_NUMBER}\s?(?:kg|g|km|cm|mm|hours|days|weeks|months|years|people|employees|staff|units)(?![\w])"
)
CURRENCY_TOKEN = re.compile(rf"{_CODES}|{_SIGNS}|{_WORDS}", re.IGNORECASE)
DATE = re.compile(
    rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}\s?[./]\s?\d{{1,2}}\s?[./]\s?\d{{4}}\b"
    rf"|\b\d{{1,2}}\.?\s+{_LETTER}{{3,}}\.?\s+\d{{4}}\b|\b{_LETTER}{{3,}}\.?\s+\d{{1,2}},?\s+\d{{4}}\b"
    r"|\bFY\s?\d{2,4}\b|\b[Ff]iscal(?: year)?\s+\d{4}\b"
)
SENTENCE_END = re.compile(r"[.!?](?=\s+(\S))")
_ABBREVIATION = re.compile(
    rf"({_LETTER}|Inc|Ltd|Co|Corp|Mr|Mrs|Ms|Dr|No|St|vs|approx|e\.g|i\.e"
    rf"|Ing|Mgr|Bc|MUDr|JUDr|RNDr|Doc|Prof|tj|tzn|např|resp|apod|atd|tzv|Nr|bzw|usw|(?i:{_ABBREVIATED_SCALES}))"
)
_INITIAL_FIRST = re.compile(rf"(?<![\w.])(?=(({_LETTER})\.\s?({_LETTER}+)(?![\w])))")
_INITIAL_LAST = re.compile(rf"(?<![\w.])(?=(({_LETTER}+) ({_LETTER})\.(?![\w])))")
_INVERTED = re.compile(rf"(?<![\w.])(?=(({_LETTER}+), ({_LETTER}+)(?![\w])))")
_ID = re.compile(rf"(?<![\w-]){_LETTER}{{1,6}}(?:-[^\W_]+)*-\d{{2,}}(?:[^\W_]|-)*(?![\w-])")


def parse_number(raw: str) -> float:
    text = re.sub(r"[ \u00a0\u202f'\u2019]", "", raw)
    dots, commas = text.count("."), text.count(",")
    decimal = None
    if dots and commas:
        decimal = "." if text.rfind(".") > text.rfind(",") else ","
    elif commas == 1:
        head, tail = text.split(",")
        decimal = None if len(tail) == 3 and 1 <= len(head) <= 3 and head != "0" else ","
    elif dots == 1:
        decimal = "."
    if decimal is None:
        return float(text.replace(".", "").replace(",", ""))
    other = "," if decimal == "." else "."
    return float(text.replace(other, "").replace(decimal, "."))


@lru_cache(maxsize=8192)
def _numbers(text: str) -> tuple[float, ...]:
    return tuple(
        parse_number(digits) * _SCALE_WORDS.get(scale.lower(), 1.0) for digits, scale in _NUMBER_PATTERN.findall(text)
    )


def numbers_in(text: str) -> list[float]:
    return list(_numbers(text))


def _capitalised(word: str) -> bool:
    return len(word) >= 2 and word[0].isupper() and word[1:].islower()


def sentence_ends(body: str) -> list[int]:
    return [m.end() for m in SENTENCE_END.finditer(body) if m.group(1) in "\"'([" or m.group(1).isupper()]


def is_abbreviation(tail: str) -> bool:
    if not tail or tail[-1].isspace():
        return False
    match = _ABBREVIATION.fullmatch(tail.rsplit(None, 1)[-1])
    if match is None:
        return False
    word = match.group(1)
    return len(word) > 1 or word.isupper()


def id_tokens(body: str) -> list[re.Match[str]]:
    return [
        m for m in _ID.finditer(body) if m.group(0).split("-")[0].isupper() and not any(c.islower() for c in m.group(0))
    ]


def person_spans(body: str, name_words: frozenset[str], fold: Callable[[str], str]) -> list[tuple[int, int]]:
    spans = [m.span(1) for m in _INITIAL_FIRST.finditer(body) if m.group(2).isupper() and _capitalised(m.group(3))]
    spans += [m.span(1) for m in _INITIAL_LAST.finditer(body) if _capitalised(m.group(2)) and m.group(3).isupper()]
    spans += [
        m.span(1)
        for m in _INVERTED.finditer(body)
        if _capitalised(m.group(2))
        and _capitalised(m.group(3))
        and ({fold(m.group(2)), fold(m.group(3))} | {m.group(2).casefold(), m.group(3).casefold()}) & name_words
    ]
    kept: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if not kept or start >= kept[-1][1]:
            kept.append((start, end))
    return kept


CURRENCY_OR_PERCENT = re.compile(rf"[{re.escape(CURRENCY_SIGNS)}%]")
NUMERIC_CELL = re.compile(rf"[-+(]?\s?(?:{NUMBER})\)?")
