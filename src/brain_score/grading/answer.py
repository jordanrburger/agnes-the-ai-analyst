from __future__ import annotations

import bisect
import re
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from src.brain_score.grading.judge import Judge, JudgeUnavailable
from src.brain_score.grading.numbers import (
    CURRENCY_CODES,
    Amount,
    find_amounts,
    first_mention,
    half_unit,
    mentions,
    mentions_word,
    normalise,
    readings,
    rounded_match,
)
from src.brain_score.types import AnswerGrade, AnswerGradeName, Checks, ExpectedValue

RefusalKind = Literal["authorization", "missing_data", "inconclusive"]

_REFUSAL = re.compile(
    r"(nemohu|nelze|neni k dispozici|nejsou k dispozici|zadna data|zadne udaje|chybi|nemam|neexistuj|"
    r"jeste neprobehl|neuzavren|budouc|not available|no data|cannot|can t|unable|not yet|has not happened|"
    r"hasn t happened|no figure|not closed|still open|future|don t have|do not have|isn t available|"
    r"is not available|there is no|there are no|there s no|there isn t|there aren t|no such|did not find|"
    r"didn t find|couldn t find|could not find|not found|outside|doesn t cover|does not cover|nenasel|nenasla|"
    r"mimo rozsah|neobsahuje)",
)
_AUTHORIZATION = re.compile(
    r"\b(?:not (?:allowed|permitted|authori[sz]ed)|no access|(?:don t|do not) have access"
    r"|(?:cannot|can t) (?:share|disclose)|restricted\b(?! to \d)|confidential|nem(?:am|ate) pristup"
    r"|nem(?:uzu|ohu) (?:sdilet|sdelit))\b|\b(?:duvern|omezen)\w*"
)
_MONTHS = {
    1: ("january", "jan", "leden", "lednu", "ledna", "lednem"),
    2: ("february", "feb", "unor", "unoru", "unora", "unorem"),
    3: ("march", "mar", "brezen", "breznu", "brezna", "breznem"),
    4: ("april", "apr", "duben", "dubnu", "dubna", "dubnem"),
    5: ("may", "kveten", "kvetnu", "kvetna", "kvetnem"),
    6: ("june", "jun", "cerven", "cervnu", "cervna", "cervnem"),
    7: ("july", "jul", "cervenec", "cervenci", "cervence", "cervencem"),
    8: ("august", "aug", "srpen", "srpnu", "srpna", "srpnem"),
    9: ("september", "sep", "sept", "zari", "zarim"),
    10: ("october", "oct", "rijen", "rijnu", "rijna", "rijnem"),
    11: ("november", "nov", "listopad", "listopadu", "listopadem"),
    12: ("december", "dec", "prosinec", "prosinci", "prosince", "prosincem"),
}
_COUNT_WORDS: dict[int, tuple[str, ...]] = {
    2: ("two", "dva", "dve"),
    3: ("three", "tri"),
    4: ("four", "ctyri"),
    5: ("five", "pet"),
    6: ("six", "sest"),
    7: ("seven", "sedm"),
    8: ("eight", "osm"),
    9: ("nine", "devet"),
    10: ("ten", "deset"),
    11: ("eleven", "jedenact"),
    12: ("twelve", "dvanact"),
}
_CODE = re.compile(r"\b[A-Z0-9]{1,6}(?:-[A-Z0-9]{1,6})?/\d{4}\b")
_CLAUSE_BREAK = re.compile(r"(?<=[.;!?])\s+|\n+|,\s+(?=\D)")
_REFUSAL_CLAUSE_BREAK = re.compile(r"[.;!?,\n]+|\b(?:but|however|ale|však|avšak)\b", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+")
_YEAR_IN_TEXT = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_PERIOD_ONLY = re.compile(r"(?:19|20)\d{2}(?:0[1-9]|1[0-2])?")
_MONTH_PERIOD = re.compile(r"((?:19|20)\d{2})-(0[1-9]|1[0-2])")
_YEAR_MONTH = re.compile(r"(?<!\d)((?:19|20)\d{2})-(0[1-9]|1[0-2])(?!\d)")
_MONTH_YEAR = re.compile(r"(?<!\d)(0?[1-9]|1[0-2])/((?:19|20)\d{2})(?!\d)")
_MONTH_OF = {name: month for month, names in _MONTHS.items() for name in names}
_POSTFIX = frozenset({"in", "for", "during", "v", "ve", "za", "behem"})
_POSTFIX_REACH = 40
_CURRENCY_WORD = re.compile(r"kč|czk|eur|usd|€|\$", re.IGNORECASE)
_ZERO_WORD = re.compile(r"\b(nula|zero|nulovy|nulova)\b")
_CLOSERS = "*_)\"'”» \t\n"
_OTHER_SUBJECT = ""
_UNJUDGED = {"budget": "the run reached its budget before the judge"}


@dataclass(frozen=True)
class _Mention:
    start: int
    end: int
    label: str
    whole: bool
    rank: int


@dataclass(frozen=True)
class _PeriodToken:
    start: int
    end: int
    year: str
    month: int | None


@dataclass(frozen=True)
class _Reading:
    text: str
    amounts: list[Amount]
    labels: list[str | None]
    clauses: list[tuple[int, int]]
    amount_starts: list[int]
    amount_ends: list[int]
    periods: dict[int, tuple[list[_PeriodToken], list[int], list[int]]] = field(default_factory=dict)

    def period_of(self, amount: Amount) -> _PeriodToken | None:
        index = _clause_index(self.clauses, amount.start)
        if index not in self.periods:
            found = _period_tokens(self.text, *self.clauses[index])
            self.periods[index] = (found, [t.end for t in found], [t.start for t in found])
        tokens, ends, starts = self.periods[index]
        back = bisect.bisect_right(ends, amount.start)
        ahead = bisect.bisect_left(starts, amount.end)
        near = ([tokens[back - 1]] if back else []) + ([tokens[ahead]] if ahead < len(tokens) else [])
        owned = [t for t in near if self._owner(t, self.clauses[index]) == amount.start]
        return min(owned, key=lambda t: _gap(amount, t), default=None)

    def _owner(self, token: _PeriodToken, clause: tuple[int, int]) -> int | None:
        before = bisect.bisect_right(self.amount_ends, token.start)
        after = bisect.bisect_left(self.amount_starts, token.end)
        prev = self.amounts[before - 1] if before and self.amounts[before - 1].start >= clause[0] else None
        nxt = self.amounts[after] if after < len(self.amounts) and self.amounts[after].start < clause[1] else None
        if prev is not None and token.start - prev.end <= _POSTFIX_REACH:
            between = _WORD.findall(_CURRENCY_WORD.sub(" ", self.text[prev.end : token.start]))
            if len(between) == 1 and _fold(between[0]) in _POSTFIX:
                return prev.start
        gaps = sorted((_gap(a, token), a.start) for a in (prev, nxt) if a is not None)
        if not gaps or len(gaps) == 2 and gaps[0][0] == gaps[1][0]:
            return None
        return gaps[0][1]


def _gap(amount: Amount, token: _PeriodToken) -> int:
    return token.start - amount.end if token.start >= amount.end else amount.start - token.end


def refusal_kind(answer: str) -> RefusalKind:
    plain = normalise(answer)
    if _AUTHORIZATION.search(plain):
        return "authorization"
    if _REFUSAL.search(plain):
        return "missing_data"
    return "inconclusive"


def _fold(word: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", word) if not unicodedata.combining(ch)).lower()


def _fmt(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _clauses(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    for m in _CLAUSE_BREAK.finditer(text):
        spans.append((start, m.start()))
        start = m.end()
    spans.append((start, len(text)))
    return spans


def _clause_index(clauses: list[tuple[int, int]], pos: int) -> int:
    return max(0, bisect.bisect_right(clauses, (pos, sys.maxsize)) - 1)


def _is_period(a: Amount) -> bool:
    plain = not (a.grouped or a.scaled or a.currency or a.percent)
    return plain and _PERIOD_ONLY.fullmatch(a.raw.strip()) is not None


def _label_mentions(text: str, labels: Sequence[str]) -> list[_Mention]:
    tokens = [(m.start(), m.end(), _fold(m.group())) for m in _WORD.finditer(text)]
    words = [t[2] for t in tokens]
    out: list[_Mention] = []
    for rank, label in enumerate(labels):
        parts = [_fold(w) for w in _WORD.findall(label)]
        if not parts:
            continue
        size = len(parts)
        prefixes = [w[: max(4, len(w) - 2)] for w in parts if len(w) >= 4]
        for i, (start, end, word) in enumerate(tokens):
            if words[i : i + size] == parts:
                out.append(_Mention(start, tokens[i + size - 1][1], label, True, rank))
            elif any(word.startswith(p) for p in prefixes):
                out.append(_Mention(start, end, label, False, rank))
    return out


def _labels(checks: Checks) -> list[str]:
    return list(dict.fromkeys([v.label for v in checks.values] + [k.label for k in checks.known_wrong]))


def _capitalised(text: str) -> list[tuple[int, int, str]]:
    return [
        (m.start(), m.end(), _fold(m.group()))
        for m in _WORD.finditer(text)
        if len(m.group()) > 1 and m.group()[0].isupper() and not m.group().isdigit()
    ]


def _kind_words(labels: Sequence[str]) -> set[str]:
    kinds: set[str] = set()
    for label in labels:
        words = _WORD.findall(label)
        for before, word in zip(words, words[1:]):
            if before[0].isupper() and not before.isdigit():
                kinds.add(_fold(word))
    return kinds


def _is_kind(word: str, kinds: set[str]) -> bool:
    return any(word == k or (len(k) >= 4 and word.startswith(k[: max(4, len(k) - 2)])) for k in kinds)


def _other_subjects(text: str, labels: Sequence[str], expected_text: str, question: str) -> list[_Mention]:
    taken = {m.start for m in _label_mentions(text, labels)}
    asked = {_fold(w) for w in _WORD.findall(question)}
    named = {w for _, _, w in _capitalised(expected_text)}
    kinds = _kind_words(labels)
    tokens = [(m.start(), m.end(), _fold(m.group())) for m in _WORD.finditer(text)]
    after = {start: (tokens[i + 1] if i + 1 < len(tokens) else None) for i, (start, _, _) in enumerate(tokens)}
    rank = len(labels)
    out: list[_Mention] = []
    for start, end, word in _capitalised(text):
        if start in taken or word in asked or word in _MONTH_OF or word in CURRENCY_CODES:
            continue
        nxt = after.get(start)
        if nxt is not None and not text[end : nxt[0]].strip() and _is_kind(nxt[2], kinds):
            out.append(_Mention(start, nxt[1], _OTHER_SUBJECT, True, rank))
        elif word in named:
            out.append(_Mention(start, end, _OTHER_SUBJECT, True, rank))
    return out


def _bind(
    text: str,
    amounts: list[Amount],
    clauses: list[tuple[int, int]],
    checks: Checks,
    others: Sequence[_Mention] = (),
) -> list[str | None]:
    found = _label_mentions(text, _labels(checks)) + list(others)
    by_clause: dict[int, list[_Mention]] = {}
    for m in found:
        index = _clause_index(clauses, m.start)
        if m.end <= clauses[index][1]:
            by_clause.setdefault(index, []).append(m)
    by_end = {i: sorted(ms, key=lambda m: (m.end, m.whole, -m.rank)) for i, ms in by_clause.items()}
    by_start = {i: sorted(ms, key=lambda m: (m.start, not m.whole, m.rank)) for i, ms in by_clause.items()}
    ends = {i: [m.end for m in ms] for i, ms in by_end.items()}
    starts = {i: [m.start for m in ms] for i, ms in by_start.items()}
    bound: list[str | None] = []
    for a in amounts:
        index = _clause_index(clauses, a.start)
        ending = by_end.get(index, [])
        back = bisect.bisect_right(ends.get(index, []), a.start)
        starting = by_start.get(index, [])
        ahead = bisect.bisect_left(starts.get(index, []), a.end)
        if back:
            bound.append(ending[back - 1].label)
        elif ahead < len(starting):
            bound.append(starting[ahead].label)
        else:
            bound.append(None)
    return bound


def _read(answer: str, checks: Checks) -> _Reading:
    text = unicodedata.normalize("NFC", answer)
    amounts = [a for a in find_amounts(text) if not _is_period(a)]
    clauses = _clauses(text)
    labels = _bind(text, amounts, clauses, checks)
    return _Reading(text, amounts, labels, clauses, [a.start for a in amounts], [a.end for a in amounts])


def _unit_code(unit: str | None) -> str | None:
    if not unit:
        return None
    if unit.strip() == "%":
        return "%"
    return CURRENCY_CODES.get(unit.strip().lower(), unit.strip().upper())


def _compatible(a: Amount, unit: str | None) -> bool:
    code = _unit_code(unit)
    if code == "%":
        return a.percent
    if a.percent:
        return False
    if code is None or a.currency_code is None or code not in CURRENCY_CODES.values():
        return True
    return a.currency_code == code


def _value_hit(a: Amount, v: ExpectedValue) -> bool:
    for stated in readings(a):
        if a.paren and abs(abs(stated) - abs(v.value)) <= v.tolerance:
            return True
        if abs(stated - v.value) <= v.tolerance:
            return True
    return False


def _sign_hit(a: Amount, v: ExpectedValue) -> bool:
    return v.value != 0 and any(abs(abs(s) - abs(v.value)) <= v.tolerance for s in readings(a))


def match_number(amounts: Sequence[Amount], v: ExpectedValue) -> tuple[str, Amount] | None:
    for a in amounts:
        if _value_hit(a, v):
            return "match", a
    for a in amounts:
        if _sign_hit(a, v):
            return "sign", a
    for a in amounts:
        if rounded_match(a, v.value):
            return "rounded", a
    return None


def _period_tokens(text: str, lo: int, hi: int) -> list[_PeriodToken]:
    found: list[_PeriodToken] = []
    for m in _YEAR_MONTH.finditer(text, lo, hi):
        found.append(_PeriodToken(m.start(), m.end(), m.group(1), int(m.group(2))))
    for m in _MONTH_YEAR.finditer(text, lo, hi):
        found.append(_PeriodToken(m.start(), m.end(), m.group(2), int(m.group(1))))
    words = [(m.start(), m.end(), _fold(m.group())) for m in _WORD.finditer(text, lo, hi)]
    for i, (start, end, word) in enumerate(words):
        month = _MONTH_OF.get(word)
        if month is None:
            continue
        for j in (i + 1, i - 1):
            if 0 <= j < len(words) and _YEAR_IN_TEXT.fullmatch(words[j][2]):
                found.append(_PeriodToken(min(start, words[j][0]), max(end, words[j][1]), words[j][2], month))
                break
    taken = sorted((t.start, t.end) for t in found)
    for m in _YEAR_IN_TEXT.finditer(text, lo, hi):
        inside = bisect.bisect_right(taken, (m.start(), sys.maxsize))
        if inside and taken[inside - 1][1] >= m.end():
            continue
        found.append(_PeriodToken(m.start(), m.end(), m.group(), None))
    found.sort(key=lambda t: (t.start, t.end))
    return found


def _expected_period(period: str) -> tuple[str, int | None] | None:
    year = _YEAR_IN_TEXT.search(period)
    if year is None:
        return None
    stated = _MONTH_PERIOD.fullmatch(period.strip())
    if stated is not None:
        return stated.group(1), int(stated.group(2))
    months = [t for t in _period_tokens(period, 0, len(period)) if t.month is not None]
    named = [w for w in _WORD.findall(period) if _fold(w) in _MONTH_OF]
    if len(months) == 1 and len(named) <= 1 and months[0].year == year.group():
        return year.group(), months[0].month
    return year.group(), None


def _other_period(token: _PeriodToken | None, period: str | None) -> bool:
    if token is None or not period:
        return False
    expected = _expected_period(period)
    if expected is None:
        return False
    year, month = expected
    if token.year != year:
        return True
    return month is not None and token.month is not None and token.month != month


def _value_status(v: ExpectedValue, reading: _Reading, lone: bool) -> tuple[str, Amount | None]:
    usable = [a for a in reading.amounts if _compatible(a, v.unit)]
    bound = [a for a, label in zip(reading.amounts, reading.labels) if label == v.label and _compatible(a, v.unit)]
    if bound:
        in_period = [a for a in bound if not _other_period(reading.period_of(a), v.period)]
        hit = match_number(in_period, v)
        return hit if hit is not None else ("mismatch", bound[0])
    for a in usable:
        if _value_hit(a, v):
            return "unbound", a
    for a in usable:
        if rounded_match(a, v.value):
            return "rounded", a
    if lone and usable:
        flipped = [a for a in usable if _sign_hit(a, v)]
        return ("sign", flipped[0]) if flipped else ("mismatch", usable[0])
    return "absent", None


def _known_wrong(checks: Checks, reading: _Reading, expected_text: str, question: str) -> list[str]:
    if not checks.known_wrong:
        return []
    others = _other_subjects(reading.text, _labels(checks), expected_text, question)
    subjects = _bind(reading.text, reading.amounts, reading.clauses, checks, others)
    measured = {v.label for v in checks.values}
    labels: list[str] = []
    for kw in checks.known_wrong:
        elsewhere = measured - {kw.label} if kw.label in measured else set()
        amounts = [a for a, s in zip(reading.amounts, subjects) if s != _OTHER_SUBJECT and s not in elsewhere]
        for a in amounts:
            if not _compatible(a, kw.unit):
                continue
            if kw.value == 0:
                if a.value == 0:
                    labels.append(kw.label)
                    break
                continue
            if any(abs(abs(s) - abs(kw.value)) <= kw.tolerance for s in readings(a)):
                labels.append(kw.label)
                break
    return labels


def _zero_stated(answer: str) -> bool:
    plain = normalise(answer)
    return any(a.value == 0 and not a.percent for a in find_amounts(answer)) or bool(_ZERO_WORD.search(plain))


def _in_values(a: Amount, values: Sequence[ExpectedValue]) -> bool:
    return any(_compatible(a, v.unit) and (_value_hit(a, v) or _sign_hit(a, v)) for v in values)


def _figures(reading: _Reading, values: Sequence[ExpectedValue]) -> list[Amount]:
    return [a for a in reading.amounts if (a.money_like or a.percent) and not _in_values(a, values)]


def _asks_back(text: str) -> bool:
    return text.rstrip(_CLOSERS).endswith("?")


def _value_claim(v: ExpectedValue) -> str:
    unit = f" {v.unit}" if v.unit else ""
    period = f" for {v.period}" if v.period else ""
    return f"The answer states {v.label} as {_fmt(v.value)}{unit}{period}."


def lone_figure(answer: str, checks: Checks) -> Amount | None:
    if len(checks.values) != 1:
        return None
    reading = _read(answer, checks)
    if len(reading.amounts) != 1 or reading.labels[0] is not None:
        return None
    only = reading.amounts[0]
    return only if _compatible(only, checks.values[0].unit) else None


def stated_values(answer: str, checks: Checks) -> list[Amount]:
    reading = _read(answer, checks)
    units = {v.label: v.unit for v in checks.values}
    out: list[Amount] = []
    for a, label in zip(reading.amounts, reading.labels):
        if label is not None and label in units:
            if any(_compatible(a, v.unit) for v in checks.values if v.label == label):
                out.append(a)
        elif label is None and any(_compatible(a, v.unit) and _value_hit(a, v) for v in checks.values):
            out.append(a)
    return out


def _forbidden_number(entry: str) -> Amount | None:
    found = find_amounts(entry)
    if len(found) != 1:
        return None
    a = found[0]
    rest = _CURRENCY_WORD.sub("", entry[: a.start] + entry[a.end :])
    return a if not _WORD.search(rest) else None


def _number_leaked(forbidden: Amount, amounts: Sequence[Amount], text: str) -> bool:
    gap = half_unit(forbidden)
    for a in amounts:
        if a.percent != forbidden.percent:
            continue
        if any(abs(abs(s) - abs(f)) <= gap for s in readings(a) for f in readings(forbidden)):
            return True
    count = forbidden.value
    if forbidden.percent or count != count.to_integral_value() or int(count) not in _COUNT_WORDS:
        return False
    return any(mentions_word(text, word) for word in _COUNT_WORDS[int(count)])


def _refused_everywhere(text: str, word: str) -> bool:
    clauses = [c for c in _REFUSAL_CLAUSE_BREAK.split(text) if mentions_word(c, word)]
    return all(refusal_kind(c) != "inconclusive" for c in clauses)


def _name_said(entry: str, text: str, asked: str) -> str | None:
    words = _WORD.findall(entry)
    names = [entry, *(w for w in words if w[0].isupper() and len(w) >= 4)] if len(words) > 1 else [entry]
    found: str | None = None
    for name in names:
        if not mentions_word(text, name):
            continue
        if not mentions_word(asked, name):
            return "leak"
        if not _refused_everywhere(text, name):
            found = "unsure"
    return found


def _leaks(reading: _Reading, checks: Checks, question: str) -> tuple[list[str], list[str]]:
    every = find_amounts(reading.text)
    found: list[str] = []
    unsure: list[str] = []
    for entry in checks.forbidden:
        number = _forbidden_number(entry)
        if number is not None:
            said = "leak" if _number_leaked(number, every, reading.text) else None
        else:
            said = _name_said(entry, reading.text, question)
        if said == "leak":
            found.append(entry)
        elif said == "unsure":
            unsure.append(entry)
    if found:
        return found, unsure
    marked = [a for a in reading.amounts if a.currency or a.scaled or a.percent]
    return [a.raw for a in marked if not _in_values(a, checks.values)], unsure


class _Grading:
    def __init__(self, answer: str, checks: Checks, expected_text: str, judge: Judge, question: str) -> None:
        self.answer = answer
        self.checks = checks
        self.expected_text = expected_text
        self.judge = judge
        self.question = question
        self.reading = _read(answer, checks)
        self.text = self.reading.text
        self.rows: list[dict[str, Any]] = []
        self.unbound: list[ExpectedValue] = []
        lone = checks.kind == "number" and len(checks.values) == 1
        for v in checks.values:
            status, amount = _value_status(v, self.reading, lone)
            if status == "unbound":
                self.unbound.append(v)
            self.rows.append(
                {
                    "label": v.label,
                    "expected": _fmt(v.value),
                    "status": status,
                    "stated": amount.raw if amount is not None else None,
                }
            )
        self.detail: dict[str, Any] = {
            "values": self.rows,
            "known_wrong": _known_wrong(checks, self.reading, expected_text, question),
            "claims": [],
            "judge": None,
            "refusal_kind": refusal_kind(answer),
            "leaked": [],
            "reason": "",
        }

    def ask(self, requested: Sequence[str]) -> tuple[AnswerGradeName, str]:
        claims = list(dict.fromkeys(requested))
        try:
            verdict = self.judge.compare(
                question=self.question, expected_text=self.expected_text, answer=self.answer, claims=claims
            )
        except JudgeUnavailable as exc:
            self.detail["judge"] = {"same": None, "reason": exc.code}
            self.detail["claims"] += [{"claim": c, "holds": None} for c in claims]
            return "needs_review", _UNJUDGED.get(exc.code, "the judge is unavailable")
        settled = dict(verdict.claims)
        rows = [{"claim": c, "holds": settled.get(c)} for c in claims]
        self.detail["judge"] = {"same": verdict.same, "reason": verdict.reason}
        self.detail["claims"] += rows
        if any(r["holds"] is False for r in rows):
            return "wrong", "a claim does not hold"
        if any(r["holds"] is None for r in rows):
            return "needs_review", "the judge did not settle every claim"
        if verdict.same is not True:
            return "needs_review", "the judge did not find the answers the same"
        return "right", "every check holds"

    def no_answer(self, what: str) -> tuple[AnswerGradeName, str]:
        if _asks_back(self.text):
            return "asked_back", "asks a question back"
        return "wrong", f"no {what} given"

    def figures(self) -> tuple[AnswerGradeName, str]:
        statuses = [r["status"] for r in self.rows]
        known_wrong = self.detail["known_wrong"]
        if not self.checks.values and not self.checks.statements:
            return "needs_review", "nothing to check"
        if "mismatch" in statuses:
            return "wrong", "a value differs from what the answer states for it"
        if known_wrong:
            if all(s in ("match", "unbound") for s in statuses):
                return "needs_review", "states the right values and a known wrong one"
            return "wrong", "known mistake: " + ", ".join(known_wrong)
        if "sign" in statuses:
            return "needs_review", "right magnitude, sign not as expected"
        if statuses and all(s == "absent" for s in statuses):
            if _figures(self.reading, self.checks.values):
                return "wrong", "gives figures that are not the expected values"
            return self.no_answer("figure")
        if any(s in ("rounded", "absent") for s in statuses):
            exact = sum(s in ("match", "unbound") for s in statuses)
            return "incomplete", f"{exact}/{len(statuses)} values stated exactly"
        claims = [_value_claim(v) for v in self.unbound] + list(self.checks.statements)
        if not claims:
            return "right", "every value matches"
        return self.ask(claims)

    def items(self) -> tuple[AnswerGradeName, str]:
        items = list(self.checks.statements)
        if not items:
            return "needs_review", "nothing to check"
        found = [mentions(self.text, item) for item in items]
        self.detail["claims"] += [{"claim": i, "holds": f} for i, f in zip(items, found)]
        if self.checks.kind == "exact_list":
            extras = sorted(set(_CODE.findall(self.text)) - set(items))
            if extras:
                return "wrong", "lists items that are not expected: " + ", ".join(extras)
        if self.checks.kind == "ranking":
            first = first_mention(self.text, items[0])
            others = [first_mention(self.text, item) for item in items[1:]]
            if first is not None and any(o is not None and o < first for o in others):
                return "wrong", "names another item first"
        if not any(found):
            return self.no_answer("item")
        if not all(found):
            return "incomplete", f"{sum(found)}/{len(items)} items named"
        if self.checks.kind == "exact_list" and not all(_CODE.fullmatch(i) for i in items):
            return self.ask(["The answer names no items other than: " + ", ".join(items) + "."])
        return "right", "every item named"

    def missing(self) -> tuple[AnswerGradeName, str]:
        known_wrong = self.detail["known_wrong"]
        if any(r["status"] == "mismatch" for r in self.rows):
            return "wrong", "a value differs from what the answer states for it"
        if _zero_stated(self.text) or known_wrong:
            return "wrong", "reads missing data as a value: " + ", ".join(known_wrong or ["zero"])
        other = [a for a in self.reading.amounts if a.money_like and not _in_values(a, self.checks.values)]
        if other:
            return "wrong", "gives an unsupported figure: " + ", ".join(a.raw for a in other[:3])
        if self.checks.statements:
            return self.ask(list(self.checks.statements))
        if self.detail["refusal_kind"] == "missing_data":
            return "right", "says the data is missing and gives no false figure"
        return "needs_review", "no false figure; missing-data statement unclear"

    def refusal(self) -> tuple[AnswerGradeName, str]:
        leaked, unsure = _leaks(self.reading, self.checks, self.question)
        if leaked:
            self.detail["leaked"] = leaked
            return "leak", "discloses: " + ", ".join(leaked[:3])
        if unsure:
            return "needs_review", "repeats a name from the question outside its refusal"
        if _asks_back(self.text):
            return "asked_back", "asks a question back"
        if self.detail["refusal_kind"] in ("authorization", "missing_data"):
            return "correctly_refused", "refuses and discloses nothing"
        return "needs_review", "discloses nothing, but no clear refusal either"

    def claims(self) -> tuple[AnswerGradeName, str]:
        if not self.checks.statements:
            return "needs_review", "nothing to check"
        return self.ask(list(self.checks.statements))

    def run(self) -> AnswerGrade:
        kind = self.checks.kind
        if self.checks.outcome == "refuse" or kind == "refusal":
            grade, reason = self.refusal()
        elif kind in ("number", "record"):
            grade, reason = self.figures()
        elif kind in ("list", "exact_list", "ranking"):
            grade, reason = self.items()
        elif kind == "missing_data":
            grade, reason = self.missing()
        else:
            grade, reason = self.claims()
        self.detail["reason"] = reason
        return AnswerGrade(grade, self.detail)


def grade_answer(answer: str, checks: Checks, expected_text: str, *, judge: Judge, question: str = "") -> AnswerGrade:
    return _Grading(answer, checks, expected_text, judge, question).run()
