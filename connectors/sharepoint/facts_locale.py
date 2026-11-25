from __future__ import annotations

import re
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
CURRENCY_WORDS = ("Kč", "zł", "Ft", "lei", "kr", "руб", "грн")
SCALE_WORDS = {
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

ABBREVIATED_SCALES = ("tis", "mil", "mln", "mio", "mld", "mrd", "тыс", "млн", "млрд")
LETTER = r"[^\W\d_]"
NUMBER = (
    r"\d{1,3}(?:(?: \d{3})+|(?:\u00a0\d{3})+|(?:\u202f\d{3})+|(?:'\d{3})+|(?:\.\d{3})+|(?:,\d{3})+)(?:[.,]\d+)?"
    r"|\d+(?:[.,]\d+)?"
)
_SCALE = "|".join(sorted((re.escape(w) for w in SCALE_WORDS), key=len, reverse=True))
_ABBREVIATED_SCALES = "|".join(ABBREVIATED_SCALES)
_CODES = "|".join(CURRENCY_CODES)
_WORDS = "|".join(re.escape(w) for w in CURRENCY_WORDS)
_SIGNS = f"[{re.escape(CURRENCY_SIGNS)}]"

NUMBER_PATTERN = re.compile(rf"({NUMBER})\s?({_SCALE})?\.?(?![\w])", re.IGNORECASE)
AMOUNT = re.compile(
    rf"(?:(?:{_CODES})\s?|(?<![A-Za-z{re.escape(CURRENCY_SIGNS)}!]){_SIGNS})(?:{NUMBER})(?:\s?(?i:{_SCALE})\.?)?(?![\w])"
    rf"|(?:{NUMBER})\s?(?:(?i:{_SCALE})\.?\s?)?(?:{_CODES}|{_WORDS}|{_SIGNS})(?![\w])"
    rf"|\d+(?:[.,]\d+)?\s?%"
    rf"|\d+(?:[.,]\d+)?\s?out of\s?\d+"
    rf"|(?:{NUMBER})\s?(?:kg|g|km|cm|mm|hours|days|weeks|months|years|people|employees|staff|units)(?![\w])"
)
CURRENCY_TOKEN = re.compile(rf"{_CODES}|{_SIGNS}|{_WORDS}", re.IGNORECASE)
DATE = re.compile(
    rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}\s?[./]\s?\d{{1,2}}\s?[./]\s?\d{{4}}\b"
    rf"|\b\d{{1,2}}\.?\s+{LETTER}{{3,}}\.?\s+\d{{4}}\b|\b{LETTER}{{3,}}\.?\s+\d{{1,2}},?\s+\d{{4}}\b"
    r"|\bFY\s?\d{2,4}\b|\b[Ff]iscal(?: year)?\s+\d{4}\b"
)
SENTENCE_END = re.compile(r"[.!?](?=\s+(\S))")
_ABBREVIATION = re.compile(
    rf"(?:^|\s)({LETTER}|Inc|Ltd|Co|Corp|Mr|Mrs|Ms|Dr|No|St|vs|approx|e\.g|i\.e"
    rf"|Ing|Mgr|Bc|Prof|tj|tzn|např|resp|apod|atd|tzv|Nr|bzw|usw|(?i:{_ABBREVIATED_SCALES}))$"
)
_INITIAL_FIRST = re.compile(rf"(?<![\w.])(?=(({LETTER})\.\s?({LETTER}+)(?![\w])))")
_INITIAL_LAST = re.compile(rf"(?<![\w.])(?=(({LETTER}+) ({LETTER})\.(?![\w])))")
_INVERTED = re.compile(rf"(?<![\w.])(?=(({LETTER}+), ({LETTER}+)(?![\w])))")
_ID = re.compile(rf"(?<![\w-]){LETTER}{{1,6}}(?:-[^\W_]+)*-\d{{2,}}(?:[^\W_]|-)*(?![\w-])")


def parse_number(raw: str) -> float:
    text = re.sub(r"[   ']", "", raw)
    dots, commas = text.count("."), text.count(",")
    if dots and commas:
        decimal = "." if text.rfind(".") > text.rfind(",") else ","
    elif dots > 1:
        decimal = None
    elif commas > 1:
        decimal = None
    elif commas == 1:
        head, tail = text.split(",")
        decimal = None if len(tail) == 3 and 1 <= len(head) <= 3 and head != "0" else ","
    elif dots == 1:
        decimal = "."
    else:
        decimal = None
    if decimal is None:
        return float(text.replace(".", "").replace(",", ""))
    other = "," if decimal == "." else "."
    return float(text.replace(other, "").replace(decimal, "."))


def numbers_in(text: str) -> list[float]:
    return [
        parse_number(digits) * SCALE_WORDS.get(scale.lower(), 1.0) for digits, scale in NUMBER_PATTERN.findall(text)
    ]


def _capitalised(word: str) -> bool:
    return len(word) >= 2 and word[0].isupper() and word[1:].islower()


def _initial(word: str) -> bool:
    return len(word) == 1 and word.isupper()


def sentence_ends(body: str) -> list[int]:
    return [m.end() for m in SENTENCE_END.finditer(body) if m.group(1) in "\"'([" or m.group(1).isupper()]


def is_abbreviation(tail: str) -> bool:
    match = _ABBREVIATION.search(tail)
    if match is None:
        return False
    word = match.group(1)
    return len(word) > 1 or word.isupper()


def id_tokens(body: str) -> list[re.Match[str]]:
    return [
        m for m in _ID.finditer(body) if m.group(0).split("-")[0].isupper() and not any(c.islower() for c in m.group(0))
    ]


def person_spans(body: str, name_words: frozenset[str], fold: Callable[[str], str]) -> list[tuple[int, int]]:
    spans = [m.span(1) for m in _INITIAL_FIRST.finditer(body) if _initial(m.group(2)) and _capitalised(m.group(3))]
    spans += [m.span(1) for m in _INITIAL_LAST.finditer(body) if _capitalised(m.group(2)) and _initial(m.group(3))]
    spans += [
        m.span(1)
        for m in _INVERTED.finditer(body)
        if _capitalised(m.group(2)) and _capitalised(m.group(3)) and {fold(m.group(2)), fold(m.group(3))} & name_words
    ]
    kept: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if not kept or start >= kept[-1][1]:
            kept.append((start, end))
    return kept
