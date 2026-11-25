from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import time
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

LANGUAGE_LABELS: dict[str, str] = {
    "cs": "Čeština",
    "en": "English",
    "de": "Deutsch",
    "sk": "Slovenčina",
    "pl": "Polski",
}
FIRST_CHUNK_CHARS = 280
CHUNK_CHARS = 900
MAX_DOCUMENT_CHARS = 120_000
STALLED_AFTER_S = 600
TEXT_REVISION = "visible-1"
VOICE_ID = re.compile(r"^[a-z]{2}-[a-z0-9-]{1,40}$")
LANGUAGE_CODE = re.compile(r"^[a-z]{2,3}$")
VOICES_DIR = Path(__file__).resolve().parent / "read_aloud_voices"

_STOPWORDS: dict[str, frozenset[str]] = {
    "cs": frozenset(
        "a se na že je jsou pro není také jako by být při už ale tak který která které této mezi nebo jsme "
        "jste byl byla bylo jen když může podle však proto tedy než bude budou".split()
    ),
    "sk": frozenset(
        "a sa na že je sú pre nie tiež ako by byť pri už ale tak ktorý ktorá ktoré tejto medzi alebo sme "
        "ste bol bola bolo len keď môže podľa však preto teda než bude budú".split()
    ),
    "en": frozenset(
        "the and of to is are for that with this it on as be by was were from or at an which have has not "
        "but they their will can".split()
    ),
    "de": frozenset(
        "der die das und ist sind nicht mit für auf ein eine den dem des zu von im auch sich wird werden "
        "oder aber wie bei nach".split()
    ),
    "pl": frozenset(
        "i w na z że jest są nie się do to jak ale dla przez tak który która które po od czy oraz także "
        "jego jej być".split()
    ),
}
_LETTER_HINTS: dict[str, str] = {"cs": "ěřů", "sk": "äôľĺŕ", "pl": "łąęśćźżń", "de": "äöüß"}

_BLOCK_TAGS = frozenset(
    "p div section article header footer main aside li ul ol dl dt dd h1 h2 h3 h4 h5 h6 blockquote pre "
    "figure figcaption table thead tbody tfoot tr caption br hr details summary nav form fieldset legend".split()
)
_SKIP_TAGS = frozenset(
    "script style noscript template svg head title iframe object canvas button select pre math".split()
)
_CELL_TAGS = frozenset(("td", "th"))
_VOID_TAGS = frozenset("br hr img input meta link wbr source area col embed track param base".split())
_SENTENCE_END = re.compile(r"(?<=[.!?…:;])\s+")
_SPACES = re.compile(r"\s+")
_HIDDEN_STYLE = re.compile(r"(display\s*:\s*none|visibility\s*:\s*hidden)", re.IGNORECASE)
_STYLE_BLOCK = re.compile(r"<style\b[^>]*>(.*?)</style>", re.IGNORECASE | re.DOTALL)
_CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_SIMPLE_SELECTOR = re.compile(r"^([a-z][a-z0-9]*)?((?:[.#][A-Za-z0-9_-]+)*)$")


@dataclass(frozen=True)
class Voice:
    id: str
    language: str
    name: str
    gender: str
    default: bool
    file: str
    source: str


@lru_cache(maxsize=1)
def voices() -> tuple[Voice, ...]:
    raw = json.loads((VOICES_DIR / "voices.json").read_text(encoding="utf-8"))
    return tuple(Voice(**entry) for entry in raw)


def voice(voice_id: str | None) -> Voice | None:
    return next((v for v in voices() if v.id == voice_id), None)


def default_voice(language: str) -> Voice | None:
    candidates = [v for v in voices() if v.language == language]
    return next((v for v in candidates if v.default), candidates[0] if candidates else None)


def voice_codes(chosen: Voice) -> list[list[int]]:
    import numpy as np

    return np.load(VOICES_DIR / chosen.file).astype(int).tolist()


def languages() -> list[dict[str, Any]]:
    codes = sorted({v.language for v in voices()})
    return [
        {
            "code": code,
            "label": LANGUAGE_LABELS.get(code, code),
            "voices": [
                {"id": v.id, "name": v.name, "gender": v.gender, "default": v.default}
                for v in voices()
                if v.language == code
            ],
        }
        for code in codes
    ]


def hidden_selectors(html: str) -> tuple[set[str], set[str], set[str]]:
    classes: set[str] = set()
    ids: set[str] = set()
    tags: set[str] = set()
    for block in _STYLE_BLOCK.findall(html or ""):
        block = re.sub(r"/\*.*?\*/", " ", block, flags=re.DOTALL)
        for selectors, body in _CSS_RULE.findall(block):
            if not re.search(r"display\s*:\s*none", body, re.IGNORECASE):
                continue
            for selector in selectors.split(","):
                selector = selector.strip()
                if selector.startswith("@"):
                    continue
                match = _SIMPLE_SELECTOR.match(selector)
                if not match or not selector:
                    continue
                tag, rest = match.group(1), match.group(2)
                parts = re.findall(r"[.#][A-Za-z0-9_-]+", rest)
                if tag and not parts:
                    tags.add(tag.lower())
                elif len(parts) == 1:
                    (classes if parts[0][0] == "." else ids).add(parts[0][1:])
    return classes, ids, tags


class _TextCollector(HTMLParser):
    def __init__(self, hidden: tuple[set[str], set[str], set[str]] = (set(), set(), set())) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self._current: list[str] = []
        self._stack: list[tuple[str, bool]] = []
        self._muted = 0
        self._table: list[list[tuple[str, bool]]] | None = None
        self._table_depth = 0
        self._row: list[tuple[str, bool]] | None = None
        self._cell: list[str] | None = None
        self._cell_header = False
        self._hidden_classes, self._hidden_ids, self._hidden_tags = hidden

    def _flush(self) -> None:
        text = _SPACES.sub(" ", "".join(self._current)).strip()
        self._current = []
        if text:
            self.blocks.append(text)

    def _hidden(self, tag: str, attr: dict[str, str | None]) -> bool:
        if tag in _SKIP_TAGS or tag in self._hidden_tags or "hidden" in attr:
            return True
        if (attr.get("aria-hidden") or "").lower() == "true":
            return True
        if _HIDDEN_STYLE.search(attr.get("style") or ""):
            return True
        if (attr.get("id") or "") in self._hidden_ids:
            return True
        return any(name in self._hidden_classes for name in (attr.get("class") or "").split())

    def _table_tag(self, tag: str, opening: bool) -> bool:
        if tag == "table":
            if opening:
                self._table_depth += 1
                if self._table_depth == 1:
                    self._flush()
                    self._table = []
            else:
                self._table_depth = max(0, self._table_depth - 1)
                if self._table_depth == 0 and self._table is not None:
                    self._end_row()
                    self.blocks.extend(table_sentences(self._table))
                    self._table = None
            return True
        if self._table is None or self._table_depth != 1:
            return self._table is not None
        if tag == "tr":
            self._end_row()
            if opening:
                self._row = []
        elif tag in _CELL_TAGS:
            self._end_cell()
            if opening:
                self._cell = []
                self._cell_header = tag == "th"
        elif tag == "caption" and not opening:
            caption = _SPACES.sub(" ", "".join(self._cell or [])).strip()
            if caption:
                self.blocks.append(caption)
            self._cell = None
        elif tag == "caption":
            self._cell = []
        elif self._cell is not None:
            self._cell.append(" ")
        return True

    def _end_cell(self) -> None:
        if self._cell is None:
            return
        text = _SPACES.sub(" ", "".join(self._cell)).strip()
        if self._row is None:
            self._row = []
        self._row.append((text, self._cell_header))
        self._cell = None

    def _end_row(self) -> None:
        self._end_cell()
        if self._row and self._table is not None and any(text for text, _ in self._row):
            self._table.append(self._row)
        self._row = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        mute = self._hidden(tag, attr)
        if tag in _VOID_TAGS:
            if self._muted or mute:
                return
            if self._table is not None:
                if self._cell is not None:
                    self._cell.append(f" {attr.get('alt') or ''} " if tag == "img" else " ")
                return
            if tag in _BLOCK_TAGS:
                self._flush()
            elif tag == "img" and attr.get("alt"):
                self._current.append(f" {attr['alt']} ")
            return
        self._stack.append((tag, mute))
        if mute:
            self._muted += 1
            return
        if self._muted:
            return
        if self._table_tag(tag, True):
            return
        if tag in _BLOCK_TAGS:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS or not any(open_tag == tag for open_tag, _ in self._stack):
            return
        while self._stack:
            open_tag, mute = self._stack.pop()
            if mute:
                self._muted -= 1
            if open_tag == tag:
                break
        if self._muted:
            return
        if self._table_tag(tag, False):
            return
        if tag in _BLOCK_TAGS:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._muted:
            return
        if self._table is not None:
            if self._cell is not None:
                self._cell.append(data)
            return
        self._current.append(data)

    def close(self) -> None:
        super().close()
        if self._table is not None:
            self._end_row()
            self.blocks.extend(table_sentences(self._table))
            self._table = None
        self._flush()


def table_sentences(rows: list[list[tuple[str, bool]]]) -> list[str]:
    if not rows:
        return []
    headers: list[str] = []
    body = rows
    if all(is_header for _, is_header in rows[0]) and len(rows) > 1:
        headers = [text for text, _ in rows[0]]
        body = rows[1:]
    sentences = []
    for row in body:
        cells = [text for text, _ in row]
        if headers and len(headers) == len(cells):
            leads = row[0][1] and bool(cells[0])
            parts = [cells[0]] if leads else []
            parts += [
                f"{headers[i]}: {cells[i]}" if headers[i] else cells[i]
                for i in range(1 if leads else 0, len(cells))
                if cells[i]
            ]
        else:
            parts = [c for c in cells if c]
        if parts:
            sentences.append(". ".join(_sentence_end(part) for part in parts))
    return sentences


def _sentence_end(text: str) -> str:
    return text.rstrip(".!?…:;,")


def limit_blocks(raw_blocks: list[str]) -> tuple[list[str], bool]:
    blocks: list[str] = []
    total = 0
    for block in raw_blocks:
        block = _SPACES.sub(" ", block).strip()
        if not any(ch.isalnum() for ch in block):
            continue
        if blocks and blocks[-1] == block:
            continue
        room = MAX_DOCUMENT_CHARS - total
        if len(block) > room:
            cut = block.rfind(" ", 0, room)
            head = block[: cut if cut > 0 else room].strip()
            if head:
                blocks.append(head)
            return blocks, True
        blocks.append(block)
        total += len(block)
    return blocks, False


def speech_text(html: str) -> tuple[list[str], bool]:
    collector = _TextCollector(hidden_selectors(html))
    collector.feed(html or "")
    collector.close()
    return limit_blocks(collector.blocks)


def speech_blocks(html: str) -> list[str]:
    return speech_text(html)[0]


_NUMBER_WORDS: dict[str, list[tuple[str, str]]] = {
    "cs": [
        (r"(\d+,\d+)\s?mld\.", r"\1 miliardy"),
        (r"(\d+,\d+)\s?mil\.", r"\1 milionu"),
        (r"(\d+,\d+)\s?tis\.", r"\1 tisíce"),
        (r"(?<![\d,])1\s?mld\.", "1 miliarda"),
        (r"(?<![\d,])1\s?mil\.", "1 milion"),
        (r"(?<![\d,])1\s?tis\.", "1 tisíc"),
        (r"(?<![\d,])([234])\s?mld\.", r"\1 miliardy"),
        (r"(?<![\d,])([234])\s?mil\.", r"\1 miliony"),
        (r"(?<![\d,])([234])\s?tis\.", r"\1 tisíce"),
        (r"(\d)\s?mld\.", r"\1 miliard"),
        (r"(\d)\s?mil\.", r"\1 milionů"),
        (r"(\d)\s?tis\.", r"\1 tisíc"),
    ],
}
_ABBREVIATIONS: dict[str, list[tuple[str, str, bool]]] = {
    "cs": [
        (r"např\.", "například", False),
        (r"tj\.", "to jest", False),
        (r"tzn\.", "to znamená", False),
        (r"atd\.", "a tak dále", True),
        (r"apod\.", "a podobně", True),
        (r"resp\.", "respektive", False),
        (r"vč\.", "včetně", False),
        (r"cca", "přibližně", False),
        (r"Kč", "korun", False),
        (r"EUR", "eur", False),
        (r"USD", "dolarů", False),
        (r"hod\.", "hodin", True),
        (r"ks", "kusů", False),
        (r"č\.", "číslo", False),
        (r"vs\.", "versus", False),
    ],
    "sk": [
        (r"napr\.", "napríklad", False),
        (r"t\. j\.", "to jest", False),
        (r"atď\.", "a tak ďalej", True),
        (r"€|EUR", "eur", False),
    ],
    "pl": [
        (r"np\.", "na przykład", False),
        (r"tj\.", "to jest", False),
        (r"itd\.", "i tak dalej", True),
        (r"itp\.", "i tym podobne", True),
        (r"zł", "złotych", False),
    ],
    "de": [
        (r"z\. ?B\.", "zum Beispiel", False),
        (r"d\. ?h\.", "das heißt", False),
        (r"usw\.", "und so weiter", True),
        (r"bzw\.", "beziehungsweise", False),
        (r"ca\.", "circa", False),
    ],
    "en": [
        (r"e\.g\.", "for example", False),
        (r"i\.e\.", "that is", False),
        (r"etc\.", "and so on", True),
        (r"vs\.", "versus", False),
        (r"approx\.", "approximately", False),
        (r"incl\.", "including", False),
        (r"excl\.", "excluding", False),
        (r"no\.(?=\s*\d)", "number", False),
        (r"EUR", "euros", False),
        (r"USD", "dollars", False),
    ],
}
_WORDS: dict[str, dict[str, str]] = {
    "cs": {
        "%": "procent",
        "&": "a",
        "+": "plus",
        "-": "minus",
        "or": "nebo",
        "per": "za",
        "to": "až",
        "->": "na",
        "oclock": "hodin",
        "$": "dolarů",
        "€": "eur",
        "£": "liber",
        "over": "lomeno",
        "<": "méně než",
        ">": "více než",
        "≤": "nejvýše",
        "≥": "nejméně",
        "bn": "miliard",
        "m": "milionů",
        "k": "tisíc",
    },
    "sk": {
        "%": "percent",
        "&": "a",
        "+": "plus",
        "-": "mínus",
        "or": "alebo",
        "per": "za",
        "to": "až",
        "->": "na",
        "oclock": "hodín",
        "$": "dolárov",
        "€": "eur",
        "£": "libier",
        "over": "lomeno",
        "<": "menej ako",
        ">": "viac ako",
        "≤": "najviac",
        "≥": "najmenej",
        "bn": "miliárd",
        "m": "miliónov",
        "k": "tisíc",
    },
    "pl": {
        "%": "procent",
        "&": "i",
        "+": "plus",
        "-": "minus",
        "or": "lub",
        "per": "na",
        "to": "do",
        "->": "na",
        "oclock": "",
        "$": "dolarów",
        "€": "euro",
        "£": "funtów",
        "over": "przez",
        "<": "mniej niż",
        ">": "więcej niż",
        "≤": "co najwyżej",
        "≥": "co najmniej",
        "bn": "miliardów",
        "m": "milionów",
        "k": "tysięcy",
    },
    "de": {
        "%": "Prozent",
        "&": "und",
        "+": "plus",
        "-": "minus",
        "or": "oder",
        "per": "pro",
        "to": "bis",
        "->": "auf",
        "oclock": "Uhr",
        "$": "Dollar",
        "€": "Euro",
        "£": "Pfund",
        "over": "durch",
        "<": "weniger als",
        ">": "mehr als",
        "≤": "höchstens",
        "≥": "mindestens",
        "bn": "Milliarden",
        "m": "Millionen",
        "k": "tausend",
    },
    "en": {
        "%": "percent",
        "&": "and",
        "+": "plus",
        "-": "minus",
        "or": "or",
        "per": "per",
        "to": "to",
        "->": "to",
        "oclock": "o'clock",
        "$": "dollars",
        "€": "euros",
        "£": "pounds",
        "over": "over",
        "<": "less than",
        ">": "more than",
        "≤": "at most",
        "≥": "at least",
        "bn": "billion",
        "m": "million",
        "k": "thousand",
    },
}
_EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿️‍]")
_DROP = re.compile(r"[*_#`~^|<>\[\]{}\\=•·▪►▶→←↑↓✓✔✗✘]")
_QUOTES = re.compile(r"[\"„“”«»‚‘’]|(?<!\w)'|'(?!\w)")
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_EN_MONTHS = "January February March April May June July August September October November December".split()


def _iso_date(match: re.Match[str], language: str) -> str:
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return match.group(0)
    if language == "en":
        return f"{_EN_MONTHS[month - 1]} {day}, {year}"
    return f"{day}. {month}. {year}"


def _currency(match: re.Match[str], words: dict[str, str]) -> str:
    amount, magnitude = match.group(2), (match.group(3) or "").lower()
    scale = {"bn": words["bn"], "billion": words["bn"], "m": words["m"], "million": words["m"]}
    scale.update({"k": words["k"], "thousand": words["k"]})
    spoken = f"{amount} {scale[magnitude]}" if magnitude in scale else amount
    return f"{spoken} {words[match.group(1)]}"


def _negative(match: re.Match[str], words: dict[str, str]) -> str:
    currency, amount, unit = match.group(1) or "", match.group(2), match.group(3) or ""
    if not currency and not unit.strip() and not re.search(r"\d[\s.,]\d", amount):
        return match.group(0)
    return f"{words['-']} {currency}{amount}{unit}"


def _abbreviation(spoken: str, ends: bool) -> Any:
    def replace(match: re.Match[str]) -> str:
        return spoken + ("." if ends and match.group(1) else "")

    return replace


def speakable(text: str, language: str) -> str:
    words = _WORDS.get(language, _WORDS["en"])
    out = unicodedata.normalize("NFC", text)
    out = _EMOJI.sub(" ", out)
    out = _QUOTES.sub("", out)
    out = _ISO_DATE.sub(lambda m: _iso_date(m, language), out)
    out = re.sub(
        r"\(\s*([$€£])?\s?(\d[\d.,\s]*\d|\d)((?:\s?(?:mil\.|mld\.|tis\.|bn|m|k|Kč|CZK|EUR|USD|€))*)\s*\)",
        lambda m: _negative(m, words),
        out,
    )
    out = re.sub(r"\s*[(\[{]\s*", ", ", out)
    out = re.sub(r"\s*[)\]}]\s*", ", ", out)
    out = re.sub(r"\s*(?:->|→|=>)\s*", f" {words['->']} ", out)
    out = out.replace(">=", "≥").replace("<=", "≤")
    for symbol in ("≤", "≥", "<", ">"):
        out = re.sub(rf"\s*{re.escape(symbol)}\s?(?=[-−]?\d)", f" {words[symbol]} ", out)
    out = _DROP.sub(" ", out)
    out = re.sub(r"(?<=\d)[\s  ](?=\d{3}(?!\d))", "", out)
    out = re.sub(r"(?<!\d)(\d{1,2}):00(?!\d)", lambda m: f"{int(m.group(1))} {words['oclock']}".strip(), out)
    out = re.sub(r"(?<!\d)0(\d):(\d{2})(?!\d)", r"\1:\2", out)
    out = re.sub(r"(?<=\d)\s*[–—-]\s*(?=\d)", f" {words['to']} ", out)
    out = re.sub(r"\s+[–—-]\s+|[–—]", ", ", out)
    out = re.sub(r"(?<![\w.])\+\s?(?=\d)", f"{words['+']} ", out)
    out = re.sub(r"(?<![\w.])[-−]\s?(?=\d)", f"{words['-']} ", out)
    out = re.sub(r"\s*%", f" {words['%']}", out)
    out = re.sub(r"\s*&\s*", f" {words['&']} ", out)
    out = re.sub(r"(?<=\d)\s*/\s*(?=[^\W\d])", f" {words['per']} ", out)
    out = re.sub(
        r"([$€£])\s?(\d[\d.,]*)\s?(bn|billion|million|thousand|m|k)?(?![\w])",
        lambda m: _currency(m, words),
        out,
    )
    out = re.sub(r"(?<![\d/])(\d+)\s*/\s*(\d+)(?![\d/])", lambda m: f"{m.group(1)} {words['over']} {m.group(2)}", out)
    out = re.sub(r"(?<=[A-Z])/(?=[A-Z])", " ", out)
    out = re.sub(r"(?<=\w)\s*/\s*(?=\w)", f" {words['or']} ", out)
    out = out.replace("/", " ")
    for pattern, spoken in _NUMBER_WORDS.get(language, []):
        out = re.sub(pattern, spoken, out)
    for pattern, spoken, ends in _ABBREVIATIONS.get(language, []):
        out = re.sub(
            rf"(?<!\w){pattern}(?!\w)(?=(\s+[A-ZÁČĎÉĚÍŇÓŘŠŤÚŮÝŽ])?)",
            _abbreviation(spoken, ends),
            out,
        )
    out = re.sub(r"[;:](?=\s)", ",", out)
    out = re.sub(r"\s*,(\s*,)+", ",", out)
    out = re.sub(r"\s+([,.;:!?])", r"\1", out)
    out = re.sub(r"([,;:])(?=[.!?])", "", out)
    out = re.sub(r"(^|[.!?]\s+),\s*", r"\1", out)
    out = re.sub(r"\.{2,}|…", ".", out)
    return _SPACES.sub(" ", out).strip(" ,")


def _sentences(block: str, limit: int) -> list[str]:
    if len(block) <= limit:
        return [block]
    pieces: list[str] = []
    for sentence in _SENTENCE_END.split(block):
        while len(sentence) > limit:
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            pieces.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            pieces.append(sentence)
    return pieces


def _chunked(blocks: list[str]) -> list[list[tuple[str, bool]]]:
    chunks: list[list[tuple[str, bool]]] = []
    current: list[tuple[str, bool]] = []
    size = 0
    for block in blocks:
        text = block if block[-1] in ".!?…:;" else f"{block}."
        limit = FIRST_CHUNK_CHARS if not chunks else CHUNK_CHARS
        for number, piece in enumerate(_sentences(text, limit)):
            limit = FIRST_CHUNK_CHARS if not chunks else CHUNK_CHARS
            if current and size + 1 + len(piece) > limit:
                chunks.append(current)
                current, size = [], 0
            size = size + 1 + len(piece) if current else len(piece)
            current.append((piece, number == 0))
    if current:
        chunks.append(current)
    return chunks


def chunk_text(blocks: list[str]) -> list[str]:
    return [" ".join(piece for piece, _ in chunk) for chunk in _chunked(blocks)]


_MARK_BREAK = re.compile(r"(?<=[.!?…])\s+")
_LAST_WORD = re.compile(r"(?:^|\s)\(?([^\s(]+)\.$")
_MARK_ABBREVIATIONS = frozenset(
    "mil mld tis např tj tzn tzv resp vč č vs hod napr np e.g i.e z.b bzw ca approx mr mrs ms dr st no vol prof ing mgr".split()
)


def _mark_sentences(piece: str) -> list[str]:
    sentences: list[str] = []
    for part in _MARK_BREAK.split(piece):
        word = _LAST_WORD.search(sentences[-1]) if sentences else None
        short = word is not None and (len(word.group(1)) == 1 or word.group(1).lower() in _MARK_ABBREVIATIONS)
        if sentences and (not part[:1].isupper() or short):
            sentences[-1] = f"{sentences[-1]} {part}"
        else:
            sentences.append(part)
    return sentences


def reading(blocks: list[str], language: str) -> tuple[list[str], list[dict[str, Any]]]:
    texts: list[str] = []
    marks: list[dict[str, Any]] = []
    for chunk in _chunked(blocks):
        spoken: list[str] = []
        starts: list[tuple[int, str, bool]] = []
        position = 0
        carried = False
        for piece, opens in chunk:
            words = speakable(piece, language)
            carried = carried or opens
            if not words:
                continue
            if spoken:
                position += 1
            sentences = _mark_sentences(piece)
            for number, sentence in enumerate(sentences):
                before = speakable(" ".join(sentences[:number]), language) if number else ""
                at = position + min(len(words), len(before) + 1 if before else 0)
                starts.append((at, sentence, carried and number == 0))
            spoken.append(words)
            position += len(words)
            carried = False
        text = " ".join(spoken)
        if not text:
            continue
        for offset, piece, opens in starts:
            marks.append({"part": len(texts), "at": round(offset / len(text), 4), "text": piece, "block": opens})
        texts.append(text)
    return texts, marks


def detect_language(text: str, available: list[str]) -> str:
    if not available:
        return "en"
    sample = unicodedata.normalize("NFC", text[:20_000].lower())
    words = re.findall(r"[^\W\d_]+", sample)
    scores: dict[str, float] = {}
    for lang in available:
        stop = _STOPWORDS.get(lang)
        score = float(sum(1 for w in words if w in stop)) if stop else 0.0
        hints = _LETTER_HINTS.get(lang, "")
        if hints:
            score += 0.5 * sum(sample.count(ch) for ch in hints)
        scores[lang] = score
    best = max(available, key=lambda lang: scores[lang])
    if scores[best] <= 0:
        return "en" if "en" in available else available[0]
    return best


def _root() -> Path:
    from app.utils import get_data_dir

    return get_data_dir() / "read_aloud"


def _safe(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", value)[:120]


def audio_root() -> Path:
    return _root() / "audio"


def version_dir(artifact_id: str, number: int) -> Path:
    return _root() / "audio" / _safe(artifact_id) / str(int(number))


def voice_dir(artifact_id: str, number: int, voice_id: str) -> Path:
    return version_dir(artifact_id, number) / _safe(voice_id)


def mark_waiting(artifact_id: str, number: int, voice_id: str) -> None:
    path = voice_dir(artifact_id, number, voice_id) / "waiting"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def last_progress(artifact_id: str, number: int, voice_id: str, manifest: dict) -> float:
    progress = float(manifest.get("updated_at") or 0)
    try:
        waiting = (voice_dir(artifact_id, number, voice_id) / "waiting").stat().st_mtime
    except OSError:
        return progress
    return max(progress, waiting)


def part_path(artifact_id: str, number: int, voice_id: str, index: int) -> Path:
    return voice_dir(artifact_id, number, voice_id) / f"part-{index:05d}.mp3"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
    os.replace(tmp, path)


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_manifest(artifact_id: str, number: int, voice_id: str) -> dict | None:
    return _read_json(voice_dir(artifact_id, number, voice_id) / "manifest.json")


def write_manifest(artifact_id: str, number: int, voice_id: str, manifest: dict) -> None:
    _write_json(voice_dir(artifact_id, number, voice_id) / "manifest.json", manifest)


def read_default(artifact_id: str, number: int) -> dict | None:
    return _read_json(version_dir(artifact_id, number) / "default.json")


def write_default(artifact_id: str, number: int, language: str, voice_id: str) -> None:
    _write_json(version_dir(artifact_id, number) / "default.json", {"language": language, "voice": voice_id})


def touch(artifact_id: str, number: int) -> None:
    folder = version_dir(artifact_id, number)
    try:
        os.utime(folder, None)
    except OSError:
        pass


def forget(artifact_id: str) -> None:
    shutil.rmtree(_root() / "audio" / _safe(artifact_id), ignore_errors=True)


def forget_version(artifact_id: str, number: int) -> None:
    shutil.rmtree(version_dir(artifact_id, number), ignore_errors=True)


def cache_limit_bytes() -> int:
    from app.instance_config import get_value

    try:
        megabytes = int(get_value("artifacts", "read_aloud", "cache_max_mb", default=5000))
    except (TypeError, ValueError):
        megabytes = 5000
    return max(megabytes, 100) * 1024 * 1024


def _size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def evict(keep: Path | None = None) -> int:
    root = _root() / "audio"
    if not root.is_dir():
        return 0
    versions = [v for a in root.iterdir() if a.is_dir() for v in a.iterdir() if v.is_dir()]
    sizes = {v: _size(v) for v in versions}
    total = sum(sizes.values())
    limit = cache_limit_bytes()
    removed = 0
    for folder in sorted(versions, key=lambda p: p.stat().st_mtime):
        if total <= limit:
            break
        if keep is not None and folder == keep:
            continue
        shutil.rmtree(folder, ignore_errors=True)
        total -= sizes[folder]
        removed += 1
    return removed


def text_current(manifest: dict | None) -> bool:
    return manifest is not None and manifest.get("text_revision") == TEXT_REVISION


def manifest_view(manifest: dict | None) -> dict[str, Any]:
    if not manifest:
        return {"status": "preparing", "texts": [], "ready": [], "truncated": False, "marks": []}
    return {
        "status": manifest.get("status", "preparing"),
        "texts": list(manifest.get("texts") or []),
        "ready": list(manifest.get("ready") or []),
        "truncated": bool(manifest.get("truncated")),
        "marks": list(manifest.get("marks") or []),
        "language": manifest.get("language"),
        "updated_at": manifest.get("updated_at", time.time()),
    }
