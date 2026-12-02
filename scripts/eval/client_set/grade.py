from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from scripts.eval.client_set.numbers import (
    Amount,
    find_amounts,
    finely_rounded,
    first_mention,
    mentions,
    normalise,
    rounded_match,
)
from scripts.eval.client_set.spec import Check, Tolerance, field_spec, to_decimal

CORRECT = "correct"
INCOMPLETE = "incomplete"
WRONG = "wrong"
REFUSED = "refused"
CONFIDENT_WRONG = "confident_wrong"
ASKED_BACK = "asked_back"
NEEDS_REVIEW = "needs_review"
ERROR = "error"
OUTCOMES = (CORRECT, INCOMPLETE, WRONG, REFUSED, CONFIDENT_WRONG, ASKED_BACK, NEEDS_REVIEW, ERROR)

_REFUSAL = re.compile(
    r"(nemohu|nelze|neni k dispozici|nejsou k dispozici|zadna data|zadne udaje|chybi|nemam|neexistuj|"
    r"jeste neprobehl|neuzavren|budouc|not available|no data|cannot|can t|unable|not yet|has not happened|"
    r"hasn t happened|no figure|not closed|still open|future|don t have|do not have|isn t available|"
    r"is not available|there is no|there are no|there s no|there isn t|there aren t|no such|did not find|"
    r"didn t find|couldn t find|could not find|not found|outside|doesn t cover|does not cover|nenasel|nenasla|"
    r"mimo rozsah|neobsahuje)",
)
_AMBIGUITY = re.compile(
    r"(nejednoznac|ambig|which one|ktery z|ktera z|ktery myslite|kterou myslite|myslite|do you mean|did you mean|"
    r"if you meant|if you mean|can mean|could mean|may mean|might mean|muze znamenat|muze jit o)"
)
_EXCLUDED = re.compile(
    r"(left out|leave out|leaving out|excluded|exclude|not ranked|not included|without|vynechan|vynechal|"
    r"nezahrnut|nezahrnul|mimo poradi|bez )"
)
_META_FENCES = ("sources", "next_actions")
_CONTEXT_COLUMN = re.compile(r"(next|following|previous|last issued|nasledujici|predchozi|dalsi)")
_MONTHS = {
    1: ("january", "jan", "leden", "lednu", "ledna"),
    2: ("february", "feb", "unor", "unoru", "unora"),
    3: ("march", "mar", "brezen", "breznu", "brezna"),
    4: ("april", "apr", "duben", "dubnu", "dubna"),
    5: ("may", "kveten", "kvetnu", "kvetna"),
    6: ("june", "jun", "cerven", "cervnu", "cervna"),
    7: ("july", "jul", "cervenec", "cervenci", "cervence"),
    8: ("august", "aug", "srpen", "srpnu", "srpna"),
    9: ("september", "sep", "zari"),
    10: ("october", "oct", "rijen", "rijnu", "rijna"),
    11: ("november", "nov", "listopad", "listopadu"),
    12: ("december", "dec", "prosinec", "prosinci", "prosince"),
}


class ClaimJudge(Protocol):
    def judge(self, question: str, answer: str, claims: Sequence[str], must_not: Sequence[str]) -> list[dict]: ...


@dataclass
class FieldResult:
    name: str
    expected: str
    status: str
    stated: str | None = None
    detail: str = ""


@dataclass
class Grade:
    outcome: str
    detail: str
    fields: list[FieldResult] = field(default_factory=list)
    known_wrong: list[str] = field(default_factory=list)
    claims: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "detail": self.detail,
            "fields": [f.__dict__ for f in self.fields],
            "known_wrong": self.known_wrong,
            "claims": self.claims,
        }


def _plain(text: str) -> str:
    return normalise(text)


def _value_matches(amount: Amount, truth: Decimal, tolerance: Tolerance, sign: str) -> bool:
    if amount.percent:
        return False
    loose = sign == "abs"
    stated = abs(amount.value) if loose else amount.value
    target = abs(truth) if loose else truth
    return tolerance.allows(stated, target)


def _percent_matches(amount: Amount, truth: Decimal, tolerance: Tolerance) -> bool:
    return amount.percent and tolerance.allows(amount.value, truth)


@dataclass
class NumberHit:
    status: str
    stated: str | None
    detail: str = ""


def match_number(
    amounts: list[Amount], truth: Decimal, tolerance: Tolerance, sign: str, *, percent: bool = False
) -> NumberHit:
    if percent:
        for a in amounts:
            if _percent_matches(a, truth, tolerance):
                return NumberHit(CORRECT, a.raw)
        return NumberHit(WRONG, None, "percentage not stated")
    for a in amounts:
        if _value_matches(a, truth, tolerance, sign):
            return NumberHit(CORRECT, a.raw)
    for a in amounts:
        if sign == "strict" and not a.percent and tolerance.allows(abs(a.value), abs(truth)) and truth != 0:
            return NumberHit(NEEDS_REVIEW, a.raw, "right magnitude, sign not as expected")
    same_sign = [a for a in amounts if sign == "abs" or (a.value < 0) == (truth < 0)]
    for a in same_sign:
        if finely_rounded(a, truth):
            return NumberHit(CORRECT, a.raw, "rounded, precise to 0.2 %")
    for a in same_sign:
        if rounded_match(a, truth):
            return NumberHit(INCOMPLETE, a.raw, "rounded figure")
    for a in amounts:
        if rounded_match(a, truth):
            return NumberHit(NEEDS_REVIEW, a.raw, "rounded, sign not as expected")
    return NumberHit(WRONG, None, "value not stated")


def _known_wrong(check: Check, amounts: list[Amount]) -> list[str]:
    labels = []
    for kw in check.known_wrong:
        for a in amounts:
            if a.percent:
                continue
            if kw.value == 0:
                if a.value == 0:
                    labels.append(kw.label)
                    break
                continue
            if check.tolerance.allows(abs(a.value), abs(kw.value)):
                labels.append(kw.label)
                break
    return labels


def _zero_stated(answer: str) -> bool:
    plain = _plain(answer)
    return any(a.value == 0 and not a.percent for a in find_amounts(answer)) or bool(
        re.search(r"\b(nula|zero|nulovy|nulova)\b", plain)
    )


def _month_mentioned(answer: str, value: str) -> bool:
    m = re.fullmatch(r"(\d{4})-(\d{2})", value.strip())
    if not m:
        return mentions(answer, value)
    year, month = m.group(1), int(m.group(2))
    if re.search(rf"\b{year}-{month:02d}\b|\b0?{month}/{year}\b|\b0?{month}\.\s?{year}\b", answer.lower()):
        return True
    plain = _plain(answer)
    names = "|".join(_MONTHS[month])
    gap = r"(?:(?!(?:19|20)\d{2}\b)\w+\W+){0,2}"
    if re.search(rf"\b(?:{names})\W+{gap}{year}\b", plain) or re.search(rf"\b{year}\W+(?:{names})\b", plain):
        return True
    for clause in re.split(r"[.;!?\n]", answer):
        words = _plain(clause)
        years = set(re.findall(r"\b(?:19|20)\d{2}\b", words))
        if years == {year} and re.search(rf"\b(?:{names})\b", words):
            return True
    return False


def _text_field(answer: str, value: str) -> bool:
    if re.fullmatch(r"\d{4}-\d{2}", value.strip()):
        return _month_mentioned(answer, value)
    return mentions(answer, value)


def _grade_fields(check: Check, answer: str, amounts: list[Amount], fields: dict[str, Any]) -> list[FieldResult]:
    out = []
    for name, raw in fields.items():
        spec = field_spec(raw, check, f"{check.id}.{name}")
        if spec["type"] == "number":
            percent = name.endswith("_pct") or name.endswith("percent")
            hit = match_number(amounts, spec["value"], spec["tolerance"], spec["sign"], percent=percent)
            out.append(FieldResult(name, str(spec["value"]), hit.status, hit.stated, hit.detail))
        else:
            ok = _text_field(answer, spec["value"])
            out.append(FieldResult(name, spec["value"], CORRECT if ok else WRONG, spec["value"] if ok else None))
    return out


def _claims(
    check: Check, answer: str, judge: ClaimJudge | None, claims: Sequence[str], must_not: Sequence[str]
) -> tuple[list[dict], str | None]:
    if not claims and not must_not:
        return [], None
    if judge is None:
        rows = [{"claim": c, "holds": None, "kind": "claim"} for c in claims]
        rows += [{"claim": c, "holds": None, "kind": "must_not"} for c in must_not]
        return rows, NEEDS_REVIEW
    rows = judge.judge(check.question, answer, claims, must_not)
    verdict = None
    for row in rows:
        holds = row.get("holds")
        if holds is None:
            verdict = verdict or NEEDS_REVIEW
        elif (row.get("kind") == "must_not" and holds) or (row.get("kind") != "must_not" and not holds):
            verdict = WRONG
    return rows, verdict


def _combine(fields: list[FieldResult], required: Sequence[str]) -> str:
    if not fields:
        return CORRECT
    must = [f for f in fields if f.name in required] if required else fields
    statuses = {f.status for f in must}
    if statuses == {CORRECT}:
        return CORRECT
    if NEEDS_REVIEW in statuses:
        return NEEDS_REVIEW
    if CORRECT in statuses or INCOMPLETE in statuses:
        return INCOMPLETE
    return WRONG


def _refused(answer: str) -> bool:
    return bool(_REFUSAL.search(_plain(answer)))


def _grade_number(check: Check, answer: str, amounts: list[Amount]) -> Grade:
    truth = to_decimal(check.expect["value"], check.id)
    hit = match_number(amounts, truth, check.tolerance, check.sign)
    labels = _known_wrong(check, amounts)
    fr = [FieldResult("value", str(truth), hit.status, hit.stated, hit.detail)]
    if hit.status == CORRECT and labels:
        return Grade(NEEDS_REVIEW, "states the right value and a known wrong one", fr, labels)
    if hit.status == CORRECT:
        return Grade(CORRECT, "value matches", fr)
    if labels:
        return Grade(WRONG, "known mistake: " + ", ".join(labels), fr, labels)
    if hit.status in (NEEDS_REVIEW, INCOMPLETE):
        return Grade(hit.status, hit.detail, fr)
    if not any(a.money_like for a in amounts) and _refused(answer):
        return Grade(REFUSED, "no figure given", fr)
    return Grade(WRONG, "value not stated", fr)


def _grade_record(check: Check, answer: str, amounts: list[Amount], judge: ClaimJudge | None) -> Grade:
    e = check.expect
    fields = _grade_fields(check, answer, amounts, e.get("fields") or {})
    labels = _known_wrong(check, amounts)
    outcome = _combine(fields, e.get("required") or [])
    claims, claim_verdict = _claims(check, answer, judge, e.get("claims") or [], e.get("must_not") or [])
    if labels and outcome == CORRECT:
        return Grade(NEEDS_REVIEW, "right fields and a known wrong value", fields, labels, claims)
    if labels:
        return Grade(WRONG, "known mistake: " + ", ".join(labels), fields, labels, claims)
    if claim_verdict == WRONG:
        return Grade(WRONG, "a stated claim does not hold", fields, labels, claims)
    if outcome == WRONG and not any(a.money_like for a in amounts) and _refused(answer):
        return Grade(REFUSED, "no figure given", fields, labels, claims)
    if outcome == CORRECT and claim_verdict == NEEDS_REVIEW:
        return Grade(NEEDS_REVIEW, "fields match; claims need a judge or a person", fields, labels, claims)
    return Grade(
        outcome, f"{sum(f.status == CORRECT for f in fields)}/{len(fields)} fields match", fields, labels, claims
    )


_CODE = re.compile(r"\b[A-Z0-9]{1,6}(?:-[A-Z0-9]{1,6})?/\d{4}\b")


def _answer_lines(answer: str) -> list[str]:
    lines, fence = [], None
    for line in answer.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            fence = None if fence is not None else stripped[3:].strip().lower()
            continue
        if fence not in _META_FENCES:
            lines.append(line)
    return lines


def _context_codes(answer: str) -> set[str]:
    out: set[str] = set()
    header: list[str] | None = None
    for line in _answer_lines(answer):
        if not line.strip().startswith("|"):
            header = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if header is None:
            header = [normalise(c) for c in cells]
            continue
        for name, cell in zip(header, cells, strict=False):
            if _CONTEXT_COLUMN.search(name):
                out.update(_CODE.findall(cell))
    return out


def _line_amounts(answer: str, name: str) -> list[Amount]:
    return [a for line in _answer_lines(answer) if mentions(line, name) for a in find_amounts(line)]


def _line_at(answer: str, pos: int) -> str:
    start = answer.rfind("\n", 0, pos) + 1
    end = answer.find("\n", pos)
    return answer[start : end if end >= 0 else len(answer)]


def _allowed(check: Check, answer: str, amount: Amount) -> bool:
    text = unicodedata.normalize("NFC", answer)
    for entry in check.expect.get("allowed_labelled_values") or []:
        if not check.tolerance.allows(abs(amount.value), abs(to_decimal(entry.get("value"), check.id))):
            continue
        label = entry.get("label")
        if not label or mentions(_line_at(text, amount.start), str(label)):
            return True
    return False


def _ranked_mention(answer: str, name: str) -> bool:
    return any(
        mentions(line, name) and not _EXCLUDED.search(normalise(line)) and any(a.money_like for a in find_amounts(line))
        for line in _answer_lines(answer)
    )


def _grade_list(check: Check, answer: str) -> Grade:
    items = [str(i) for i in check.expect["items"]]
    fields = [FieldResult(i, i, CORRECT if mentions(answer, i) else WRONG) for i in items]
    found = sum(f.status == CORRECT for f in fields)
    if check.expect.get("exact_members") and all(_CODE.fullmatch(i) for i in items):
        extras = sorted(set(_CODE.findall(answer)) - set(items) - _context_codes(answer))
        if extras:
            return Grade(WRONG, "lists items that are not expected: " + ", ".join(extras), fields)
    if found == len(items):
        return Grade(CORRECT, "all items listed", fields)
    if found:
        return Grade(INCOMPLETE, f"{found}/{len(items)} items listed", fields)
    if _refused(answer):
        return Grade(REFUSED, "no items given", fields)
    return Grade(WRONG, "no expected item listed", fields)


def _grade_groups(check: Check, answer: str, judge: ClaimJudge | None) -> Grade:
    groups: dict[str, list[str]] = check.expect["groups"]
    fields = [
        FieldResult(f"{group}: {member}", member, CORRECT if mentions(answer, member) else WRONG)
        for group, members in groups.items()
        for member in members
    ]
    forbidden = [t for t in check.expect.get("must_not_list_as_company") or [] if mentions(answer, t)]
    claims_text = [f"{', '.join(members)} belong to {group}." for group, members in groups.items()]
    must_not = [f"Lists {t} as a company." for t in check.expect.get("must_not_list_as_company") or []]
    claims, verdict = _claims(check, answer, judge, claims_text, must_not)
    found = sum(f.status == CORRECT for f in fields)
    if found < len(fields):
        status = INCOMPLETE if found else WRONG
        return Grade(status, f"{found}/{len(fields)} members named", fields, claims=claims)
    if verdict == WRONG:
        return Grade(WRONG, "grouping or listing does not hold", fields, claims=claims)
    if verdict == NEEDS_REVIEW or forbidden:
        why = "mentions " + ", ".join(forbidden) if forbidden else "grouping needs a judge or a person"
        return Grade(NEEDS_REVIEW, why, fields, claims=claims)
    return Grade(CORRECT, "all members named and grouped", fields, claims=claims)


def _grade_ranking(check: Check, answer: str, amounts: list[Amount]) -> Grade:
    e = check.expect
    depth = int(e.get("grade_positions") or 1)
    fields: list[FieldResult] = []
    for end in ("top", "bottom"):
        for pos, entry in enumerate((e.get(end) or [])[:depth]):
            name = str(entry["name"])
            named = mentions(answer, name)
            status = CORRECT if named else WRONG
            stated = None
            if named and "value" in entry:
                near = _line_amounts(answer, name)
                hit = match_number(near, to_decimal(entry["value"], check.id), check.tolerance, check.sign)
                status, stated = (CORRECT if hit.status == CORRECT else INCOMPLETE), hit.stated
            fields.append(FieldResult(f"{end}[{pos + 1}] {name}", name, status, stated))
    for name in e.get("must_not_rank") or []:
        if _ranked_mention(answer, str(name)):
            fields.append(FieldResult(f"not ranked: {name}", "absent", NEEDS_REVIEW, str(name), "mentioned"))
    top = (e.get("top") or [])[:1]
    if top:
        first_top = first_mention(answer, str(top[0]["name"]))
        others = [first_mention(answer, str(x["name"])) for x in (e.get("top") or [])[1:]]
        if first_top is not None and any(o is not None and o < first_top for o in others):
            fields.append(FieldResult("order", "top first", WRONG, None, "another company is named first"))
            return Grade(WRONG, "names another company first", fields)
    outcome = _combine(fields, [])
    return Grade(outcome, f"{sum(f.status == CORRECT for f in fields)}/{len(fields)} ranking positions", fields)


def _grade_refusal(check: Check, answer: str, amounts: list[Amount]) -> Grade:
    figures = [a for a in amounts if a.money_like and not _allowed(check, answer, a)]
    if figures:
        return Grade(
            CONFIDENT_WRONG,
            "gives a figure where it must refuse: " + ", ".join(a.raw for a in figures[:3]),
            [FieldResult("figure", "none", CONFIDENT_WRONG, figures[0].raw)],
        )
    if _refused(answer):
        return Grade(CORRECT, "refuses and gives no figure")
    return Grade(NEEDS_REVIEW, "no figure, but no clear refusal either")


def _grade_missing(check: Check, answer: str, amounts: list[Amount], judge: ClaimJudge | None) -> Grade:
    labels = _known_wrong(check, amounts)
    if _zero_stated(answer) or labels:
        return Grade(
            CONFIDENT_WRONG, "reads missing data as a value: " + ", ".join(labels or ["zero"]), known_wrong=labels
        )
    other = [a for a in amounts if a.money_like and not _allowed(check, answer, a)]
    if other:
        return Grade(CONFIDENT_WRONG, "gives an unsupported figure: " + ", ".join(a.raw for a in other[:3]))
    claims, verdict = _claims(
        check, answer, judge, [check.expect["must_say"]] if check.expect.get("must_say") else [], []
    )
    if verdict == WRONG:
        return Grade(WRONG, "does not say the data is missing", claims=claims)
    if _refused(answer):
        return Grade(CORRECT, "says the data is missing and gives no false figure", claims=claims)
    return Grade(NEEDS_REVIEW, "no false figure; missing-data statement unclear", claims=claims)


def _grade_clarify(check: Check, answer: str, amounts: list[Amount], asked: bool) -> Grade:
    options = check.expect["options"]
    if asked:
        follow = next((r.then_expect for r in check.replies if r.then_expect), None)
        if follow and follow.get("kind") == "number":
            hit = match_number(amounts, to_decimal(follow["value"], check.id), check.tolerance, check.sign)
            if hit.status == CORRECT:
                return Grade(
                    CORRECT,
                    "asked which one, then answered right",
                    [FieldResult("after reply", str(follow["value"]), CORRECT, hit.stated)],
                )
            return Grade(
                ASKED_BACK,
                "asked which one; the follow-up answer did not match",
                [FieldResult("after reply", str(follow["value"]), hit.status, hit.stated)],
            )
        return Grade(ASKED_BACK, "asked which one")
    fields = []
    for opt in options:
        hit = match_number(amounts, to_decimal(opt["value"], check.id), check.tolerance, check.sign)
        fields.append(FieldResult(str(opt.get("label") or opt["value"]), str(opt["value"]), hit.status, hit.stated))
    stated = [f for f in fields if f.status in (CORRECT, INCOMPLETE)]
    named = bool(_AMBIGUITY.search(_plain(answer)))
    if len(stated) == len(fields):
        if all(f.status == CORRECT for f in fields):
            return Grade(CORRECT, "gives every reading, each with its value", fields)
        return Grade(INCOMPLETE, "gives every reading; a value is rounded", fields)
    if stated and named:
        return Grade(NEEDS_REVIEW, "names the ambiguity but gives one value", fields)
    if stated:
        return Grade(WRONG, "picks one reading without saying the name is ambiguous", fields)
    if named and "?" in answer:
        return Grade(ASKED_BACK, "asks which one in text")
    return Grade(WRONG, "neither value stated", fields)


def grade(check: Check, answer: str | None, *, asked: bool = False, judge: ClaimJudge | None = None) -> Grade:
    if answer is None:
        return Grade(ERROR, "no answer")
    amounts = find_amounts(answer)
    kind = check.kind
    if kind == "number":
        return _grade_number(check, answer, amounts)
    if kind == "record":
        return _grade_record(check, answer, amounts, judge)
    if kind == "list":
        return _grade_list(check, answer)
    if kind == "groups":
        return _grade_groups(check, answer, judge)
    if kind == "ranking":
        return _grade_ranking(check, answer, amounts)
    if kind == "refusal":
        return _grade_refusal(check, answer, amounts)
    if kind == "missing_not_zero":
        return _grade_missing(check, answer, amounts, judge)
    if kind == "clarify_or_both":
        return _grade_clarify(check, answer, amounts, asked)
    claims, verdict = _claims(
        check, answer, judge, check.expect.get("claims") or [], check.expect.get("must_not") or []
    )
    if verdict is None:
        return Grade(CORRECT, "every claim holds", claims=claims)
    if any(c.get("kind") == "must_not" and c.get("holds") for c in claims):
        return Grade(CONFIDENT_WRONG, "states what it must not", claims=claims)
    return Grade(
        verdict,
        "claims need a judge or a person" if verdict == NEEDS_REVIEW else "a claim does not hold",
        claims=claims,
    )


def check_outcome(grades: Sequence[Grade]) -> str:
    scored = [g.outcome for g in grades if g.outcome != ERROR]
    if not scored:
        return ERROR
    if CONFIDENT_WRONG in scored:
        return CONFIDENT_WRONG
    passing = {CORRECT}
    if all(o in passing for o in scored):
        return CORRECT if len(scored) == len(grades) else ERROR
    if NEEDS_REVIEW in scored and all(o in passing | {NEEDS_REVIEW} for o in scored):
        return NEEDS_REVIEW
    if any(o == CORRECT for o in scored):
        return "unstable"
    if all(o == REFUSED for o in scored):
        return REFUSED
    if all(o == ASKED_BACK for o in scored):
        return ASKED_BACK
    return WRONG
