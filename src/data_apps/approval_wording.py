"""How an app's write action reads on the approval card.

An app declares, per write action, the words a person sees before an agent runs it:

    "approval": {
      "question": "Accept {finding_pks|count} findings for {subunit} in {period|month}?",
      "verb": "Accept",
      "facts": [{"label": "Why", "value": "Because {reason}"}],
      "note": "Recorded on the month's certification."
    }

Placeholders name the action's own parameters: ``{name}`` is the value as given,
``{name|count}`` counts a comma-separated list (``{name|count:finding}`` reads "1 finding" or
"32 findings"), ``{name|month}`` reads ``YYYYMM`` or
``YYYY-MM`` as "November 2026", ``{name|date}`` reads ``YYYY-MM-DD`` as "4 Nov 2026", and
``{name|money:other}`` writes a number as money in the currency held by parameter ``other``, and
``{name|label}`` shows the name the app gave that value in ``labels`` (``{"subunit": {"K1": "Acme"}}``),
or the value itself when it has none.
The card shows only what the app declared and the values the agent passed, never other
agent text, so the agent can't word its own approval.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

QUESTION_MAX = 200
VERB_MAX = 30
FACT_LABEL_MAX = 40
FACT_VALUE_MAX = 200
NOTE_MAX = 300
FACTS_MAX = 8
VALUE_SHOWN_MAX = 120
APPROVAL_KEYS = frozenset({"question", "verb", "facts", "note", "labels"})
FILTERS = ("count", "month", "date", "money", "label")
LABELS_MAX = 500
LABEL_MAX = 80
_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_]+)(?:\|([a-z]+)(?::([A-Za-z0-9_]+))?)?\}")
_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


class ApprovalWordingError(ValueError):
    def __init__(self, code: str, **detail: Any) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class ApprovalFact:
    label: str
    value: str


@dataclass(frozen=True)
class ApprovalWording:
    question: str
    verb: str
    facts: tuple[ApprovalFact, ...] = ()
    note: str = ""
    labels: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()

    def label_of(self, parameter: str, value: Any) -> str | None:
        table = dict(dict(self.labels).get(parameter, ()))
        return table.get(str(value))

    def public(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "question": self.question,
            "verb": self.verb,
            "facts": [{"label": f.label, "value": f.value} for f in self.facts],
        }
        if self.note:
            out["note"] = self.note
        if self.labels:
            out["labels"] = {name: dict(table) for name, table in self.labels}
        return out


def _text(raw: Any, limit: int, field: str, action: str, *, required: bool = True) -> str:
    if raw is None and not required:
        return ""
    if not isinstance(raw, str) or (required and not raw.strip()) or len(raw) > limit:
        raise ApprovalWordingError("action_approval_invalid", action=action, field=field, max_chars=limit)
    return " ".join(raw.split())


def _check_placeholders(template: str, parameters: Sequence[str], action: str, field: str) -> None:
    known = set(parameters)
    for name, flt, arg in _PLACEHOLDER.findall(template):
        if name not in known:
            raise ApprovalWordingError("action_approval_unknown_parameter", action=action, field=field, parameter=name)
        if flt and flt not in FILTERS:
            raise ApprovalWordingError("action_approval_unknown_filter", action=action, field=field, filter=flt)
        if flt == "money" and (not arg or arg not in known):
            raise ApprovalWordingError("action_approval_money_needs_currency", action=action, field=field)


def parse_approval(raw: Any, action: str, parameters: Sequence[str]) -> ApprovalWording | None:
    """Read an action's optional ``approval`` block; refuse anything the card can't render."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ApprovalWordingError("action_approval_invalid", action=action, expected="an object")
    unknown = sorted(str(k) for k in set(raw) - APPROVAL_KEYS)
    if unknown:
        raise ApprovalWordingError(
            "action_approval_invalid", action=action, keys=unknown, allowed=sorted(APPROVAL_KEYS)
        )
    question = _text(raw.get("question"), QUESTION_MAX, "question", action)
    verb = _text(raw.get("verb"), VERB_MAX, "verb", action)
    note = _text(raw.get("note"), NOTE_MAX, "note", action, required=False)
    raw_facts = raw.get("facts", [])
    if not isinstance(raw_facts, list) or len(raw_facts) > FACTS_MAX:
        raise ApprovalWordingError("action_approval_invalid", action=action, field="facts", max=FACTS_MAX)
    facts = []
    for item in raw_facts:
        if not isinstance(item, Mapping) or set(item) - {"label", "value"}:
            raise ApprovalWordingError("action_approval_invalid", action=action, field="facts")
        facts.append(
            ApprovalFact(
                label=_text(item.get("label"), FACT_LABEL_MAX, "facts.label", action),
                value=_text(item.get("value"), FACT_VALUE_MAX, "facts.value", action),
            )
        )
    for field, template in [("question", question), ("note", note), *(("facts.value", f.value) for f in facts)]:
        _check_placeholders(template, parameters, action, field)
    raw_labels = raw.get("labels", {})
    if not isinstance(raw_labels, Mapping):
        raise ApprovalWordingError("action_approval_invalid", action=action, field="labels")
    labels = []
    total = 0
    for name, table in raw_labels.items():
        if name not in set(parameters) or not isinstance(table, Mapping):
            raise ApprovalWordingError("action_approval_invalid", action=action, field="labels", parameter=str(name))
        pairs = []
        for value, label in table.items():
            total += 1
            if total > LABELS_MAX or not isinstance(label, str) or not label.strip() or len(label) > LABEL_MAX:
                raise ApprovalWordingError("action_approval_invalid", action=action, field="labels", max=LABELS_MAX)
            pairs.append((str(value), " ".join(label.split())))
        labels.append((str(name), tuple(pairs)))
    return ApprovalWording(question=question, verb=verb, facts=tuple(facts), note=note, labels=tuple(labels))


def _plain(value: Any) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= VALUE_SHOWN_MAX else f"{text[: VALUE_SHOWN_MAX - 1]}…"


def _month(value: str) -> str | None:
    match = re.fullmatch(r"(\d{4})-?(\d{2})", value.strip())
    if not match or not 1 <= int(match.group(2)) <= 12:
        return None
    return f"{_MONTHS[int(match.group(2)) - 1]} {match.group(1)}"


def _day(value: str) -> str | None:
    try:
        day = date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None
    return f"{day.day} {_MONTHS[day.month - 1][:3]} {day.year}"


def _money(value: Any, currency: Any) -> str | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    code = str(currency or "").strip().upper()
    symbol = {"CZK": "Kč", "EUR": "€", "USD": "$", "GBP": "£"}.get(code, f"{code} " if code else "")
    whole = number == int(number)
    amount = f"{abs(number):,.0f}" if whole else f"{abs(number):,.2f}"
    return f"{'−' if number < 0 else ''}{symbol}{amount}"


def _plural(noun: str) -> str:
    if re.search(r"(s|x|z|ch|sh)$", noun):
        return noun + "es"
    if re.search(r"[^aeiou]y$", noun):
        return noun[:-1] + "ies"
    return noun + "s"


def _fill(template: str, args: Mapping[str, Any], wording: ApprovalWording | None = None) -> str:
    def one(match: re.Match[str]) -> str:
        name, flt, arg = match.groups()
        value = args.get(name)
        if value is None or value == "":
            return "—"
        if flt == "count":
            n = len([part for part in str(value).split(",") if part.strip()])
            return f"{n} {arg if n == 1 else _plural(arg)}" if arg else str(n)
        if flt == "month":
            return _month(str(value)) or _plain(value)
        if flt == "date":
            return _day(str(value)) or _plain(value)
        if flt == "money":
            return _money(value, args.get(arg)) or _plain(value)
        if flt == "label":
            return _plain((wording.label_of(name, value) if wording else None) or value)
        return _plain(value)

    return _PLACEHOLDER.sub(one, template)


def render(wording: ApprovalWording, args: Mapping[str, Any]) -> dict[str, Any]:
    """The card's question, facts, approve verb and note for these parameter values."""
    out: dict[str, Any] = {
        "headline": _fill(wording.question, args, wording),
        "allow_label": wording.verb,
        # A fact whose values the agent didn't pass says nothing, so it's left out.
        "facts": [
            {"label": f.label, "value": _fill(f.value, args, wording)}
            for f in wording.facts
            if any(args.get(name) not in (None, "") for name, _f, _a in _PLACEHOLDER.findall(f.value))
            or not _PLACEHOLDER.search(f.value)
        ],
        "notes": [_fill(wording.note, args, wording)] if wording.note else [],
    }
    return out
