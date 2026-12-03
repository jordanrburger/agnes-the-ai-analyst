from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from functools import lru_cache

_SPACES = "     "
_MINUS = "-−–"
_SCALES = (
    (re.compile(r"(?:mld\.?|miliard\w*|billion|bn)(?!\w)", re.IGNORECASE), Decimal("1000000000")),
    (re.compile(r"(?:mil\.?|milion\w*|million\w*|mio\.?|m)(?!\w)", re.IGNORECASE), Decimal("1000000")),
    (re.compile(r"(?:tis\.?|tisíc\w*|thousand\w*|k)(?!\w)", re.IGNORECASE), Decimal("1000")),
)
_PERCENT_WORDS = re.compile(r"(?:per[" + _SPACES + r"]?cent|procent\w*)(?!\w)", re.IGNORECASE)
_AMBIGUOUS_SCALED = re.compile(r"\d{1,3}[.,]\d{3}")
CURRENCY_CODES = {"kč": "CZK", "czk": "CZK", "€": "EUR", "eur": "EUR", "$": "USD", "usd": "USD"}
_CURRENCY_AFTER = re.compile(r"[" + _SPACES + r"]?(?:kč|czk|eur|€|usd)(?!\w)", re.IGNORECASE)
_CURRENCY_BEFORE = re.compile(r"(?:€|\$|czk|eur|usd)[" + _SPACES + r"]?$", re.IGNORECASE)
_NUMBER = re.compile(
    r"(?P<neg>[" + _MINUS + r"][" + _SPACES + r"]?)?"
    r"(?P<paren>\()?"
    r"(?P<body>\d{1,3}(?P<sep>[" + _SPACES + r".,'])\d{3}(?:(?P=sep)\d{3})*(?!\d)(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"(?P<close>(?(paren)\)|))"
)
_YEAR = re.compile(r"(?:19|20)\d{2}")
_DOT_DECIMAL = re.compile(
    r"(?<![\d.,])(?:0\.\d+|\d+\.(?:\d{1,2}|\d{4,})(?![\d.,])|\d{1,3}(?:,\d{3})+\.\d+|\d{1,3}(?:,\d{3}){2,}(?![\d.,]))"
)
_COMMA_DECIMAL = re.compile(
    r"(?<![\d.,])(?:0,\d+|\d+,(?:\d{1,2}|\d{4,})(?![\d.,])|\d{1,3}(?:\.\d{3})+,\d+|\d{1,3}(?:\.\d{3}){2,}(?![\d.,]))"
)
_PERIOD_CODE = re.compile(r"(?:19|20)\d{2}(?:0[1-9]|1[0-2])")


@dataclass(frozen=True)
class Amount:
    value: Decimal
    start: int
    end: int
    raw: str
    percent: bool
    scaled: bool
    grouped: bool
    currency: bool
    significant: int
    paren: bool = False
    currency_code: str | None = None
    alt_value: Decimal | None = None

    @property
    def is_year(self) -> bool:
        plain = not self.grouped and not self.scaled and not self.currency and not self.percent
        return plain and bool(_YEAR.fullmatch(self.raw.strip()))

    @property
    def money_like(self) -> bool:
        if self.percent or self.is_year:
            return False
        if not self.grouped and not self.scaled and not self.currency and _PERIOD_CODE.fullmatch(self.raw.strip()):
            return False
        return self.grouped or self.scaled or self.currency or abs(self.value) >= 10000


def _split(body: str, sep: str | None, scaled: bool) -> tuple[str, str]:
    if sep is None:
        parts = re.split(r"[.,]", body, maxsplit=1)
        return parts[0], parts[1] if len(parts) > 1 else ""
    if sep in ".," and body.count(sep) == 1 and scaled:
        integer, frac = body.split(sep)
        return integer, frac
    if sep in ".,":
        decimal = "," if sep == "." else "."
        if decimal in body:
            integer, frac = body.rsplit(decimal, 1)
            return integer, frac
        return body, ""
    tail = re.search(r"[.,](\d+)$", body)
    if tail:
        return body[: tail.start()], tail.group(1)
    return body, ""


def _blocked(text: str, start: int, end: int) -> bool:
    prev = text[start - 1] if start > 0 else ""
    nxt = text[end : end + 2]
    if prev and (prev.isalnum() or prev in "/._" or prev == "-" and start > 1 and text[start - 2].isalnum()):
        return True
    if nxt[:1] and (nxt[0].isalnum() and not nxt[0].isspace() and nxt[0] not in "kKmM"):
        return True
    return bool(re.match(r"[-./]\d", nxt))


def _matches(norm: str):
    i = 0
    while i < len(norm):
        ch = norm[i]
        if not (ch.isdigit() or ch in _MINUS or ch == "("):
            i += 1
            continue
        m = _NUMBER.match(norm, i)
        if m is None or not m.group("body") or _blocked(norm, m.start(), m.end()):
            i += 1
            continue
        yield m
        i = m.end()


@lru_cache(maxsize=16)
def decimal_style(text: str) -> str | None:
    norm = unicodedata.normalize("NFC", text)
    dot = _DOT_DECIMAL.search(norm) is not None
    comma = _COMMA_DECIMAL.search(norm) is not None
    if dot != comma:
        return "." if dot else ","
    return None


def find_amounts(text: str, context: str | None = None) -> list[Amount]:
    norm = unicodedata.normalize("NFC", text)
    style = decimal_style(context if context is not None else norm)
    out: list[Amount] = []
    for m in _matches(norm):
        body, sep = m.group("body"), m.group("sep")
        end = m.end()
        tail = norm[end : end + 20]
        stripped = tail.lstrip(_SPACES)
        offset = len(tail) - len(stripped)
        percent = stripped.startswith("%")
        percent_word = None if percent else _PERCENT_WORDS.match(stripped)
        factor = Decimal(1)
        if percent_word:
            percent = True
            end += offset + percent_word.end()
        elif percent:
            end += offset + 1
        else:
            for pattern, scale in _SCALES:
                sm = pattern.match(stripped)
                if sm:
                    factor = scale
                    end += offset + sm.end()
                    break
        scaled = factor != 1
        single = sep in (".", ",") and body.count(sep) == 1 and ("," if sep == "." else ".") not in body
        decimal_mark = percent and single and style in (None, sep)
        plain_three = not scaled and not percent and single and _AMBIGUOUS_SCALED.fullmatch(body) is not None
        read_decimal = plain_three and style == sep
        plain_ambiguous = plain_three and style is None and sep == "."
        integer, frac = _split(body, sep, scaled or decimal_mark or read_decimal)
        digits = re.sub(r"\D", "", integer)
        frac_digits = re.sub(r"\D", "", frac)
        ambiguous = scaled and sep in (".", ",") and _AMBIGUOUS_SCALED.fullmatch(body) is not None
        alt_value = None
        try:
            if ambiguous:
                value = Decimal(digits + frac_digits) * factor
                alt_value = Decimal(digits + "." + frac_digits) * factor
            else:
                value = Decimal(digits + ("." + frac_digits if frac_digits else "")) * factor
            if decimal_mark and style is None:
                alt_value = Decimal(digits + frac_digits)
            if plain_ambiguous:
                alt_value = Decimal(body.replace(sep, "."))
        except InvalidOperation:
            continue
        if scaled:
            significant = len((digits + frac_digits).lstrip("0")) or 1
        else:
            significant = len((digits + frac_digits).lstrip("0").rstrip("0")) or 1
            if not frac_digits:
                significant = len(digits.lstrip("0").rstrip("0")) or 1
                significant = max(significant, len(digits.lstrip("0")))
        after = _CURRENCY_AFTER.match(norm[end : end + 6])
        before = _CURRENCY_BEFORE.search(norm[max(0, m.start() - 5) : m.start()])
        currency_match = after or before
        currency = currency_match is not None
        currency_code = None
        if currency_match:
            currency_code = CURRENCY_CODES.get(currency_match.group().strip(_SPACES + " ").lower())
        paren = m.group("paren") is not None and bool(m.group("close"))
        negative = m.group("neg") is not None or paren
        out.append(
            Amount(
                value=-value if negative else value,
                start=m.start(),
                end=end,
                raw=norm[m.start() : end],
                percent=percent,
                scaled=scaled,
                grouped=sep is not None
                and not decimal_mark
                and not read_decimal
                and (ambiguous or not (scaled and sep in ".," and body.count(sep) == 1)),
                currency=currency,
                significant=significant,
                paren=paren,
                currency_code=currency_code,
                alt_value=-alt_value if negative and alt_value is not None else alt_value,
            )
        )
    return out


TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
TABLE_RULE = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*(?::?-{2,}:?\s*)?\|?\s*$")


@dataclass(frozen=True)
class MarkdownTable:
    first: int
    stop: int
    rows: list[list[tuple[int, int]]]


def _row_spans(line: str, at: int) -> list[tuple[int, int]]:
    bars = [i for i, ch in enumerate(line.rstrip("\r\n")) if ch == "|"]
    return [(at + a + 1, at + b) for a, b in zip(bars, bars[1:])]


def markdown_tables(text: str) -> list[MarkdownTable]:
    lines = text.splitlines(keepends=True)
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line))
    tables: list[MarkdownTable] = []
    i = 0
    while i < len(lines):
        if TABLE_ROW.match(lines[i]) and i + 1 < len(lines) and TABLE_RULE.match(lines[i + 1]):
            first = i
            rows = [_row_spans(lines[i], starts[i])]
            i += 2
            while i < len(lines) and TABLE_ROW.match(lines[i]):
                rows.append(_row_spans(lines[i], starts[i]))
                i += 1
            tables.append(MarkdownTable(first, i, rows))
        else:
            i += 1
    return tables


def header_words(name: str) -> list[str]:
    return re.sub(r"[_()\[\]]", " ", name).split()


def word_scale(word: str) -> Decimal | None:
    for pattern, scale in _SCALES:
        if pattern.fullmatch(word):
            return scale
    return None


_MILLIONS_SUFFIX = re.compile(r"_m(?:_|$)", re.IGNORECASE)


def header_currency(name: str) -> str | None:
    for word in header_words(name):
        code = CURRENCY_CODES.get(word.casefold())
        if code is not None:
            return code
    return None


def header_scale(name: str) -> Decimal:
    name = name.strip()
    words = header_words(name)
    for index, word in enumerate(words):
        scale = word_scale(word)
        if scale is None or index > 0 and words[index - 1].casefold() == "per":
            continue
        if word.casefold() == "m" and header_currency(name) is None and not _MILLIONS_SUFFIX.search(name):
            continue
        return scale
    return Decimal(1)


def scaled_by(amount: Amount, factor: Decimal) -> Amount:
    if factor == 1 or amount.scaled or amount.percent:
        return amount
    digits = "".join(str(d) for d in abs(amount.value).as_tuple().digits)
    return replace(
        amount,
        value=amount.value * factor,
        alt_value=None if amount.alt_value is None else amount.alt_value * factor,
        scaled=True,
        significant=len(digits.lstrip("0")) or 1,
    )


def in_column(amount: Amount, factor: Decimal, code: str | None) -> Amount:
    read = scaled_by(amount, factor)
    if code is None or read.percent or read.currency_code is not None:
        return read
    return replace(read, currency=True, currency_code=code)


def table_cells(text: str) -> list[tuple[int, int, str, Decimal, str | None]]:
    cells: list[tuple[int, int, str, Decimal, str | None]] = []
    for table in markdown_tables(text):
        header = table.rows[0]
        for index, (lo, hi) in enumerate(header):
            name = text[lo:hi].strip()
            factor, code = header_scale(name), header_currency(name)
            cells.extend(
                (row[index][0], row[index][1], name, factor, code) for row in table.rows[1:] if index < len(row)
            )
    return sorted(cells)


def with_table_scales(text: str, amounts: list[Amount]) -> list[Amount]:
    spans: list[tuple[int, int, Decimal, str | None]] = []
    for table in markdown_tables(text):
        for index, (lo, hi) in enumerate(table.rows[0]):
            factor, code = header_scale(text[lo:hi]), header_currency(text[lo:hi])
            if factor != 1 or code is not None:
                spans.extend((row[index][0], row[index][1], factor, code) for row in table.rows[1:] if index < len(row))
    if not spans:
        return amounts
    out = []
    for a in amounts:
        column = next(((f, c) for lo, hi, f, c in spans if lo <= a.start < hi), None)
        out.append(a if column is None else in_column(a, *column))
    return out


def readings(a: Amount) -> list[Decimal]:
    return [a.value] if a.alt_value is None else [a.value, a.alt_value]


def half_unit(a: Amount) -> Decimal:
    if a.scaled:
        exponent = abs(a.value).adjusted() - a.significant + 1
    else:
        raw_exponent = a.value.as_tuple().exponent
        exponent = min(raw_exponent, 0) if isinstance(raw_exponent, int) else 0
    return (Decimal(10) ** exponent) / 2


def rounded_match(amount: Amount, truth: Decimal) -> bool:
    if truth == 0:
        return False
    stated = abs(amount.value)
    if amount.scaled:
        exponent = stated.adjusted() - amount.significant + 1
    else:
        places = stated.as_tuple().exponent
        if not isinstance(places, int) or places >= 0:
            return False
        exponent = places
    unit = Decimal(10) ** exponent
    gap = abs(stated - abs(truth))
    return 0 < gap <= unit / 2


def normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()
    return " ".join(re.sub(r"[^\w/%-]+", " ", plain).split())


def mentions(text: str, needle: str) -> bool:
    pin = normalise(needle)
    return bool(pin) and pin in normalise(text)


def first_mention(text: str, needle: str) -> int | None:
    pin = normalise(needle)
    if not pin:
        return None
    pos = normalise(text).find(pin)
    return pos if pos >= 0 else None


_DATE_PREPOSITIONS = frozenset({"in", "during", "for", "since", "v", "ve", "za", "od", "do"})
_GAP = re.compile(r"[ \t" + _SPACES + r"]*")
_WORD_BEFORE = re.compile(r"([^\W\d_]+)[ \t" + _SPACES + r"]+$")


def counted(text: str, start: int, end: int, unit: str) -> bool:
    pin = normalise(unit)
    if not pin or pin == "%":
        return False
    before = _WORD_BEFORE.search(text[max(0, start - 24) : start])
    if before is not None and normalise(before.group(1)) in _DATE_PREPOSITIONS:
        return False
    gap = _GAP.match(text, end)
    at = gap.end() if gap else end
    if at == end or at >= len(text) or not text[at].isalpha():
        return False
    return re.match(re.escape(pin) + r"(?!\w)", normalise(text[at : at + len(unit) + 8])) is not None


def mentions_word(text: str, needle: str) -> bool:
    pin = normalise(needle)
    if not pin:
        return False
    return re.search(r"(?<!\w)" + re.escape(pin) + r"(?!\w)", normalise(text)) is not None
