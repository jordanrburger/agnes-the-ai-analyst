from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

FORMAT = "agnes.answer-checks/v1"

KINDS = (
    "number",
    "record",
    "list",
    "groups",
    "ranking",
    "refusal",
    "missing_not_zero",
    "clarify_or_both",
    "claim",
)
SIGN_MODES = ("strict", "abs")
SEVERITIES = ("normal", "critical")
STABILITIES = ("stable", "volatile")


class SetError(ValueError):
    pass


@dataclass(frozen=True)
class Tolerance:
    abs: Decimal = Decimal("0")
    rel: Decimal = Decimal("0")

    def allows(self, stated: Decimal, truth: Decimal) -> bool:
        gap = abs(stated - truth)
        return gap <= self.abs or (self.rel > 0 and gap <= abs(truth) * self.rel)


@dataclass(frozen=True)
class KnownWrong:
    value: Decimal
    label: str


@dataclass(frozen=True)
class Reply:
    say: str
    then_expect: dict[str, Any] | None = None


@dataclass(frozen=True)
class Check:
    id: str
    question: str
    kind: str
    expect: dict[str, Any]
    agent: str
    persona: str
    repeats: int
    unit: str | None
    tolerance: Tolerance
    sign: str
    severity: str
    stability: str
    tags: tuple[str, ...] = ()
    known_wrong: tuple[KnownWrong, ...] = ()
    replies: tuple[Reply, ...] = ()
    truth: dict[str, Any] = field(default_factory=dict)
    period: dict[str, Any] | None = None

    @property
    def interactive(self) -> bool:
        return self.kind == "clarify_or_both" or bool(self.replies)


@dataclass(frozen=True)
class QuestionSet:
    id: str
    title: str
    version: str
    sha256: str
    path: Path
    checks: tuple[Check, ...]
    meta: dict[str, Any]

    def select(self, ids: list[str] | None) -> list[Check]:
        if not ids:
            return list(self.checks)
        known = {c.id for c in self.checks}
        unknown = [i for i in ids if i not in known]
        if unknown:
            raise SetError(f"unknown check ids: {', '.join(unknown)}")
        return [c for c in self.checks if c.id in ids]


def to_decimal(value: Any, where: str) -> Decimal:
    if isinstance(value, bool):
        raise SetError(f"{where}: expected a number, got a boolean")
    try:
        return Decimal(str(value))
    except InvalidOperation as exc:
        raise SetError(f"{where}: {value!r} is not a number") from exc


def _tolerance(raw: Any, base: Tolerance, where: str) -> Tolerance:
    if raw is None:
        return base
    if not isinstance(raw, dict):
        raise SetError(f"{where}: tolerance must be a mapping like {{abs: 1}}")
    return Tolerance(
        abs=to_decimal(raw.get("abs", base.abs), f"{where}.abs"),
        rel=to_decimal(raw.get("rel", base.rel), f"{where}.rel"),
    )


def field_spec(raw: Any, check: Check, where: str) -> dict[str, Any]:
    if isinstance(raw, dict) and "value" in raw:
        value = raw["value"]
        tolerance = _tolerance(raw.get("tolerance"), check.tolerance, where)
        sign = raw.get("sign", check.sign)
    else:
        value, tolerance, sign = raw, check.tolerance, check.sign
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return {"type": "number", "value": to_decimal(value, where), "tolerance": tolerance, "sign": sign}
    return {"type": "text", "value": str(value)}


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise SetError(message)


def _names(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(v, str) and v for v in value)


def _check_expect(check: Check) -> None:
    e, where = check.expect, f"check {check.id}"
    for key in ("cites", "tools"):
        value = e.get(key)
        _require(value is None or _names(value), f"{where}: {key} must be a non-empty list of names")
    if check.kind == "number":
        _require("value" in e, f"{where}: number needs expect.value")
        to_decimal(e["value"], f"{where}.value")
    elif check.kind == "record":
        fields = e.get("fields")
        _require(isinstance(fields, dict) and bool(fields) or bool(e.get("claims")), f"{where}: record needs fields")
        for name in e.get("required") or []:
            _require(name in (fields or {}), f"{where}: required field {name!r} is not in fields")
        for name, raw in (fields or {}).items():
            field_spec(raw, check, f"{where}.fields.{name}")
    elif check.kind in ("list",):
        _require(isinstance(e.get("items"), list) and bool(e["items"]), f"{where}: list needs items")
    elif check.kind == "groups":
        _require(isinstance(e.get("groups"), dict) and bool(e["groups"]), f"{where}: groups needs groups")
    elif check.kind == "ranking":
        _require(bool(e.get("top")) or bool(e.get("bottom")), f"{where}: ranking needs top or bottom")
    elif check.kind == "clarify_or_both":
        options = e.get("options")
        _require(isinstance(options, list) and len(options) >= 2, f"{where}: clarify_or_both needs two options")
    elif check.kind == "claim":
        _require(bool(e.get("claims")), f"{where}: claim needs claims")


def _check(raw: dict[str, Any], defaults: dict[str, Any], index: int) -> Check:
    where = f"checks[{index}]"
    _require(isinstance(raw, dict), f"{where}: must be a mapping")
    cid = raw.get("id")
    if not isinstance(cid, str) or not cid.strip():
        raise SetError(f"{where}: needs an id")
    question = raw.get("question")
    if not isinstance(question, str) or not question.strip():
        raise SetError(f"check {cid}: needs a question")
    expect = raw.get("expect")
    if not isinstance(expect, dict):
        raise SetError(f"check {cid}: needs expect")
    kind = expect.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise SetError(f"check {cid}: expect.kind must be one of {', '.join(KINDS)}")
    base_tol = _tolerance(defaults.get("tolerance"), Tolerance(), "defaults.tolerance")
    tolerance = _tolerance(expect.get("tolerance"), base_tol, f"check {cid}.tolerance")
    sign = expect.get("sign", defaults.get("sign", "strict"))
    _require(sign in SIGN_MODES, f"check {cid}: sign must be strict or abs")
    severity = raw.get("severity", defaults.get("severity", "normal"))
    _require(severity in SEVERITIES, f"check {cid}: severity must be normal or critical")
    stability = raw.get("stability", defaults.get("stability", "stable"))
    _require(stability in STABILITIES, f"check {cid}: stability must be stable or volatile")
    repeats = int(raw.get("repeats", defaults.get("repeats", 3)))
    _require(1 <= repeats <= 10, f"check {cid}: repeats must be 1..10")
    known = tuple(
        KnownWrong(to_decimal(k.get("value"), f"check {cid}.known_wrong"), str(k.get("label") or "known_wrong"))
        for k in raw.get("known_wrong") or []
    )
    replies = tuple(
        Reply(str(r.get("say") or ""), r.get("then_expect")) for r in raw.get("replies") or [] if isinstance(r, dict)
    )
    truth = {**(defaults.get("truth") or {}), **(raw.get("truth") or {})}
    check = Check(
        id=cid.strip(),
        question=question.strip(),
        kind=kind,
        expect=expect,
        agent=str(raw.get("agent", defaults.get("agent", "default"))),
        persona=str(raw.get("persona", defaults.get("persona", "default"))),
        repeats=repeats,
        unit=raw.get("unit", defaults.get("unit")),
        tolerance=tolerance,
        sign=sign,
        severity=severity,
        stability=stability,
        tags=tuple(str(t) for t in raw.get("tags") or []),
        known_wrong=known,
        replies=replies,
        truth=truth,
        period=raw.get("period"),
    )
    _check_expect(check)
    return check


def load_set(path: Path) -> QuestionSet:
    data = path.read_bytes()
    try:
        doc = yaml.safe_load(data)
    except yaml.YAMLError as exc:
        raise SetError(f"{path}: not valid YAML: {exc}") from exc
    _require(isinstance(doc, dict), f"{path}: top level must be a mapping")
    _require(doc.get("format") == FORMAT, f"{path}: format must be {FORMAT!r}")
    meta = doc.get("set") or {}
    _require(isinstance(meta, dict) and bool(meta.get("id")), f"{path}: set.id is required")
    defaults = doc.get("defaults") or {}
    raw_checks = doc.get("checks")
    _require(isinstance(raw_checks, list) and bool(raw_checks), f"{path}: checks must be a non-empty list")
    checks = tuple(_check(raw, defaults, i) for i, raw in enumerate(raw_checks))
    ids = [c.id for c in checks]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    _require(not dupes, f"{path}: duplicate check ids: {', '.join(dupes)}")
    return QuestionSet(
        id=str(meta["id"]),
        title=str(meta.get("title") or meta["id"]),
        version=str(meta.get("version") or ""),
        sha256=hashlib.sha256(data).hexdigest(),
        path=path,
        checks=checks,
        meta=meta,
    )
