from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

_SPACES = "     "
_MINUS = "-−–"
_SCALES = (
    (re.compile(r"(?:mld\.?|miliard\w*|billion|bn)(?!\w)", re.IGNORECASE), Decimal("1000000000")),
    (re.compile(r"(?:mil\.?|milion\w*|million\w*|mio\.?|m)(?!\w)", re.IGNORECASE), Decimal("1000000")),
    (re.compile(r"(?:tis\.?|tisíc\w*|thousand\w*|k)(?!\w)", re.IGNORECASE), Decimal("1000")),
)
_CURRENCY_AFTER = re.compile(r"[" + _SPACES + r"]?(?:kč|czk|eur|€|usd)(?!\w)", re.IGNORECASE)
_CURRENCY_BEFORE = re.compile(r"(?:€|\$|czk|eur|usd)[" + _SPACES + r"]?$", re.IGNORECASE)
_NUMBER = re.compile(
    r"(?P<neg>[" + _MINUS + r"][" + _SPACES + r"]?)?"
    r"(?P<paren>\()?"
    r"(?P<body>\d{1,3}(?P<sep>[" + _SPACES + r".,'])\d{3}(?:(?P=sep)\d{3})*(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
    r"(?P<close>(?(paren)\)|))"
)
_YEAR = re.compile(r"(?:19|20)\d{2}")
_THOUSAND = Decimal("1000")
FINE_ROUNDING = Decimal("0.002")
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


def _thousands_grouped(body: str, sep: str | None, factor: Decimal) -> bool:
    return factor == _THOUSAND and sep == "," and body.count(sep) == 1 and len(body.split(sep)[1]) == 3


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


def find_amounts(text: str) -> list[Amount]:
    norm = unicodedata.normalize("NFC", text)
    out: list[Amount] = []
    for m in _matches(norm):
        body, sep = m.group("body"), m.group("sep")
        end = m.end()
        tail = norm[end : end + 20]
        stripped = tail.lstrip(_SPACES)
        offset = len(tail) - len(stripped)
        percent = stripped.startswith("%")
        factor = Decimal(1)
        if percent:
            end += offset + 1
        else:
            for pattern, scale in _SCALES:
                sm = pattern.match(stripped)
                if sm:
                    factor = scale
                    end += offset + sm.end()
                    break
        scaled = factor != 1
        thousands = _thousands_grouped(body, sep, factor)
        integer, frac = (body, "") if thousands else _split(body, sep, scaled)
        digits = re.sub(r"\D", "", integer)
        frac_digits = re.sub(r"\D", "", frac)
        try:
            value = Decimal(digits + ("." + frac_digits if frac_digits else "")) * factor
        except InvalidOperation:
            continue
        significant = len((digits + frac_digits).lstrip("0")) or 1
        if not scaled and not frac_digits:
            significant = len(digits.lstrip("0").rstrip("0")) or 1
            significant = max(significant, len(digits.lstrip("0")))
        currency = bool(_CURRENCY_AFTER.match(norm[end : end + 6])) or bool(
            _CURRENCY_BEFORE.search(norm[max(0, m.start() - 5) : m.start()])
        )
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
                grouped=sep is not None and (thousands or not (scaled and sep in ".," and body.count(sep) == 1)),
                currency=currency,
                significant=significant,
                paren=paren,
            )
        )
    return out


def _rounding_unit(amount: Amount) -> Decimal:
    stated = abs(amount.value)
    return Decimal(10) ** (stated.adjusted() - amount.significant + 1)


def rounded_match(amount: Amount, truth: Decimal) -> bool:
    if truth == 0 or not amount.scaled:
        return False
    gap = abs(abs(amount.value) - abs(truth))
    return 0 < gap <= _rounding_unit(amount) / 2


def finely_rounded(amount: Amount, truth: Decimal) -> bool:
    return rounded_match(amount, truth) and _rounding_unit(amount) <= abs(truth) * FINE_ROUNDING


def normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text)
    plain = "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()
    return " ".join(re.sub(r"[^\w/%-]+", " ", plain).split())


def mentions(text: str, needle: str) -> bool:
    return first_mention(text, needle) is not None


def first_mention(text: str, needle: str) -> int | None:
    pin = normalise(needle)
    if not pin:
        return None
    head = r"(?<!\d)" if pin[0].isdigit() else ""
    tail = r"(?!\d)" if pin[-1].isdigit() else ""
    found = re.search(head + re.escape(pin) + tail, normalise(text))
    return found.start() if found else None
