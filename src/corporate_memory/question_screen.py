from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from src.corporate_memory.personal_signal_pass import SENSITIVE_SCREENS

REUSED_SCREENS = (
    "health",
    "beliefs",
    "sexual_orientation_or_gender_identity",
    "politics",
    "union_membership",
    "ethnic_origin",
    "criminal_record",
    "plans_to_leave_a_job",
    "secrets",
)
MIN_SURNAME_CHARS = 4


def _terms(*alternatives: str) -> re.Pattern[str]:
    return re.compile(r"\b(" + "|".join(alternatives) + r")\b", re.IGNORECASE)


QUESTION_SCREENS: dict[str, tuple[re.Pattern[str], ...]] = {
    "compensation": (
        _terms(
            r"compensation|salar\w*|payroll|wages?|bonus\w*|commissions?|equity grants?|stock options?",
            r"pay (?:band|grade|scale|rise|raise)s?|pay review|remuneration|benefits package",
        ),
    ),
    "hr": (
        _terms(
            r"hr|human resources|recruit\w*|disciplinar\w*|grievances?|harass\w*|misconduct|offboard\w*",
            r"leave of absence|parental leave|maternity|paternity|sick leave|sick days|time off|vacations?",
            r"leave (?:balance|entitlement|allowance)s?|holiday (?:balance|entitlement|allowance)s?|hiring|hires?",
            r"lay-?offs?|laid off|redundan\w*|dismissal|termination of employment|employment contract",
        ),
    ),
    "performance": (
        _terms(
            r"performance (?:review|rating|appraisal|improvement plan|evaluation|feedback)s?|pip|appraisals?",
            r"underperform\w*|1:1s?|one-on-ones?",
        ),
    ),
    "legal": (
        _terms(
            r"lawsuits?|litigat\w*|legal (?:dispute|advice|action|claim|case|risk)s?|attorneys?|lawyers?",
            r"counsel|subpoenas?|court|sue[ds]?|suing|settlement agreements?|liabilit\w*|ndas?|dpas?",
            r"non-disclosure|data processing agreements?|confidentiality (?:clause|agreement)s?",
        ),
    ),
    "one_engagement": (
        _terms(r"(?:this|that) (?:client|customer|deal|account|engagement|prospect|project|contract|opportunity)"),
        re.compile(
            r"\b[A-Z][\w&.-]*(?: [A-Z][\w&.-]*)?['’]s (?:deal|account|contract|project|engagement|renewal|invoice|"
            r"budget|order|pipeline|rollout|migration|launch)\b"
        ),
        re.compile(r"\bfor (?:the )?(?:client|customer|prospect|account) [A-Z]\w+"),
        _terms(r"the (?:client|customer|prospect)['’]s", r"a client['’]s", r"(?:a|one) specific (?:client|customer|account|deal|dedicated client)"),
        re.compile(r"\b(?:within|for|in|on) the [A-Z][\w.-]*(?: (?:&|[A-Z][\w.-]*))* (?:account|POC|pilot|deal|project|engagement|rollout|tenant)\b"),
    ),
    "individual": (
        _terms(r"he|she|him|his|her|hers|himself|herself"),
        re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
        re.compile(r"(?<!\w)@[A-Za-z][\w.-]+"),
        re.compile(r"\b[A-Z][a-z]+ [A-Z][a-z]+['’]s\b"),
    ),
}


@dataclass(frozen=True)
class People:
    full_names: frozenset[str]
    name_parts: frozenset[str]

    @classmethod
    def from_names(cls, names: Iterable[str]) -> People:
        full: set[str] = set()
        parts: set[str] = set()
        for name in names:
            words = [w for w in re.findall(r"[^\W\d_]+", name or "") if w]
            if len(words) >= 2:
                full.add(" ".join(words).lower())
                parts.update(w for w in words[1:] if len(w) >= MIN_SURNAME_CHARS)
            parts.update(w for w in words[:1] if len(w) >= MIN_SURNAME_CHARS)
        return cls(full_names=frozenset(full), name_parts=frozenset(p[:1].upper() + p[1:].lower() for p in parts))

    def named_in(self, text: str) -> bool:
        flat = " ".join(re.findall(r"[^\W\d_]+", text)).lower()
        if any(f" {name} " in f" {flat} " for name in self.full_names):
            return True
        words = re.findall(r"[^\W\d_]+", text)
        return any(word in self.name_parts for word in words[1:])


def load_people() -> People:
    from src.repositories import users_repo

    return People.from_names(str(row.get("name") or "") for row in users_repo().list_all())


def block_reason(text: str, people: People | None = None) -> str | None:
    for category in REUSED_SCREENS:
        if any(pattern.search(text) for pattern in SENSITIVE_SCREENS[category]):
            return category
    for category, patterns in QUESTION_SCREENS.items():
        if any(pattern.search(text) for pattern in patterns):
            return category
    if people is not None and people.named_in(text):
        return "individual"
    return None


def blocked_by(subjects: Iterable[str], people: People | None = None) -> str | None:
    for subject in subjects:
        reason = block_reason(subject, people)
        if reason is not None:
            return reason
    return None
