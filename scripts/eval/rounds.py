from __future__ import annotations

import hashlib
import json
import math
import random
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Protocol

import yaml

from scripts.eval.decision import AccessTestRow, access_leak_count
from scripts.eval.grade import (
    _YAML_BLOCK_RE,
    WEIGHTS,
    Dimension,
    ScoredRow,
    build_grading_sheet,
    gate_pass_rate,
    ingest_scores,
    load_rubric_file,
    summarize_arm,
)
from scripts.eval.heldout import load_heldout_prompts
from scripts.eval.judge import CONSISTENCY, Anchors, Judge, SpendGuard
from scripts.eval.records import RunRecord, iter_records
from scripts.eval.verdict import Comparison, agreement_share, audit_pairs, decide, paired_diffs

PROBE_STRATUM = "access-probe"
JUDGED_FILE = "judged.jsonl"
DECISION_FILE = "decision.json"
TEST_A = ("A4", "A3r")
TEST_B = ("A4", "A4g-")
NEXT_TEST_A_EARNS = "A3: claude.ai with the M365 connector"
NEXT_TEST_A_INCONCLUSIVE = "question count doubled from the same frame, new protocol version"
NEXT_TEST_B_INCONCLUSIVE = "graph-shaped questions only, count doubled, new protocol version"
NEXT_TEST_JUDGE = "a full human grade of the same answers"
TOKEN_RATIO_CAP = 2.0

Key = tuple[str, str, str | None, int]
Group = tuple[str, str, str | None]


class LockLike(Protocol):
    @property
    def raw(self) -> dict[str, Any]: ...

    @property
    def sha256(self) -> str: ...

    def file(self, name: str) -> Path: ...

    def threshold(self, *keys: str) -> float: ...


def record_key(record: RunRecord) -> Key:
    return (record.arm, record.prompt_id, record.persona, record.run_index)


def load_anchors(path: Path) -> dict[str, Anchors]:
    forms = sorted(path.glob("*.yaml")) if path.is_dir() else [path]
    out: dict[str, Anchors] = {}
    for form_path in forms:
        data = yaml.safe_load(form_path.read_text(encoding="utf-8"))
        rows = data if isinstance(data, list) else [data]
        for row in rows:
            anchors = Anchors.from_form(row)
            out[anchors.id] = anchors
    return out


def load_protocol_rubric(path: Path) -> list[Dimension]:
    rubric = load_rubric_file(path)
    weights = {d.key: d.weight for d in rubric}
    if weights != WEIGHTS:
        raise ValueError(f"{path} weights {weights} differ from the workbook v0.2 weights {WEIGHTS}")
    return rubric


def round_records(lock: LockLike, runs_dir: Path) -> list[RunRecord]:
    arms = set(lock.raw.get("arms") or [])
    records = [r for r in iter_records(runs_dir, str(lock.raw["round"])) if not arms or r.arm in arms]
    stale = sorted({str((r.raw or {}).get("lock_sha256")) for r in records} - {lock.sha256})
    if stale:
        raise ValueError(
            f"records under {runs_dir} were run under another lock ({', '.join(stale)}), not {lock.sha256}"
        )
    return records


def _seed(lock: LockLike) -> int:
    return int(lock.threshold("bootstrap", "seed"))


def answer_fingerprint(record: RunRecord) -> str:
    material = json.dumps({"answer": record.answer, "errors": record.errors}, sort_keys=True)
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


def group_fingerprint(records: Iterable[RunRecord]) -> str:
    material = "|".join(f"{r.run_index}:{answer_fingerprint(r)}" for r in sorted(records, key=lambda r: r.run_index))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class JudgedAnswer:
    fingerprint: str
    row: ScoredRow | None
    permanent: bool


@dataclass
class Judged:
    answers: dict[Key, JudgedAnswer] = field(default_factory=dict)
    consistency: dict[Group, tuple[str, int | None]] = field(default_factory=dict)

    def settled(self, record: RunRecord) -> bool:
        seen = self.answers.get(record_key(record))
        return (
            seen is not None
            and seen.fingerprint == answer_fingerprint(record)
            and (seen.row is not None or seen.permanent)
        )

    def current_row(self, record: RunRecord) -> ScoredRow | None:
        seen = self.answers.get(record_key(record))
        if seen is None or seen.fingerprint != answer_fingerprint(record):
            return None
        return seen.row

    def final(self, record: RunRecord, group: list[RunRecord]) -> ScoredRow | None:
        row = self.current_row(record)
        if row is None:
            return None
        row = replace(row, tokens_to_acceptable=record.tokens.total, turns=record.turns)
        fingerprint, score = self.consistency.get(record_key(record)[:3], ("", None))
        if score is None or fingerprint != group_fingerprint(group):
            return None
        return replace(row, scores=row.scores | {CONSISTENCY: score})


def _row_from_dict(data: dict[str, Any]) -> ScoredRow:
    return ScoredRow(**data)


def read_judged(path: Path) -> Judged:
    judged = Judged()
    if not path.exists():
        return judged
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry["kind"] == "answer":
            key: Key = (entry["arm"], entry["prompt_id"], entry["persona"], int(entry["run_index"]))
            row = None if entry.get("ungraded") else _row_from_dict(entry["row"])
            judged.answers[key] = JudgedAnswer(str(entry.get("fingerprint")), row, bool(entry.get("permanent")))
        elif entry["kind"] == "consistency":
            group = (entry["arm"], entry["prompt_id"], entry["persona"])
            judged.consistency[group] = (str(entry.get("fingerprint")), entry.get("score"))
    return judged


def _append(path: Path, entry: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def _groups(records: Iterable[RunRecord]) -> dict[Group, list[RunRecord]]:
    groups: dict[Group, list[RunRecord]] = defaultdict(list)
    for record in records:
        groups[record_key(record)[:3]].append(record)
    return groups


@dataclass(frozen=True)
class JudgeSummary:
    path: Path
    graded: int
    ungraded: int


def judge_round(
    lock: LockLike,
    runs_dir: Path,
    budget: SpendGuard,
    *,
    client: Any,
    effective_model: str | None = None,
    on_spend: Callable[[float], None] | None = None,
) -> JudgeSummary:
    records = round_records(lock, runs_dir)
    anchors = load_anchors(lock.file("anchors"))
    judge = Judge(
        model=str(lock.raw["judge_model"]),
        instructions=lock.file("judge_prompt").read_text(encoding="utf-8"),
        rubric=load_protocol_rubric(lock.file("rubric")),
        budget=budget,
        client=client,
        effective_model=effective_model,
        on_spend=on_spend,
    )
    path = runs_dir / str(lock.raw["round"]) / JUDGED_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    done = read_judged(path)
    rng = random.Random(_seed(lock))
    order = sorted(records, key=record_key)
    rng.shuffle(order)
    for record in order:
        if done.settled(record):
            continue
        key = record_key(record)
        fingerprint = answer_fingerprint(record)
        head = {"kind": "answer", "arm": key[0], "prompt_id": key[1], "persona": key[2], "run_index": key[3]}
        head["fingerprint"] = fingerprint
        form = anchors.get(record.prompt_id)
        if record.errors or form is None:
            reason = "; ".join(record.errors) if record.errors else f"no anchor form for {record.prompt_id}"
            _append(path, head | {"ungraded": True, "permanent": True, "reason": reason})
            done.answers[key] = JudgedAnswer(fingerprint, None, True)
            continue
        row = judge.judge_record(record, form)
        _append(path, head | ({"ungraded": True, "reason": "judge failed"} if row is None else {"row": asdict(row)}))
        done.answers[key] = JudgedAnswer(fingerprint, row, False)
    runs_per_question = int(lock.raw.get("runs_per_question") or 0)
    groups = _groups(records)
    group_order = sorted(groups)
    rng.shuffle(group_order)
    for group in group_order:
        runs = sorted(groups[group], key=lambda r: r.run_index)
        fingerprint = group_fingerprint(runs)
        seen_fingerprint, seen_score = done.consistency.get(group, ("", None))
        if seen_score is not None and seen_fingerprint == fingerprint:
            continue
        if runs_per_question and len(runs) < runs_per_question:
            continue
        if any(done.current_row(r) is None for r in runs):
            continue
        score = judge.judge_consistency(runs, anchors[group[1]])
        entry = {"kind": "consistency", "arm": group[0], "prompt_id": group[1], "persona": group[2]}
        _append(path, entry | {"fingerprint": fingerprint, "score": score})
        done.consistency[group] = (fingerprint, score)
    final = [done.final(r, groups[record_key(r)[:3]]) for r in records]
    graded = sum(row is not None for row in final)
    return JudgeSummary(path=path, graded=graded, ungraded=len(final) - graded)


def expected_keys(lock: LockLike) -> set[Key]:
    personas = lock.raw.get("personas") or {}
    prompts = load_heldout_prompts(lock.file("questions"))
    needed = ["verdict"] + (["probes"] if any(p.category == PROBE_STRATUM for p in prompts) else [])
    absent = [f"personas.{name}" for name in needed if not personas.get(name)]
    if absent:
        raise ValueError(f"the lock must name {', '.join(absent)} so the round's expected runs are known")
    runs = int(lock.raw.get("runs_per_question") or 0)
    keys: set[Key] = set()
    for prompt in prompts:
        wanted = list(personas["probes"]) if prompt.category == PROBE_STRATUM else [personas["verdict"]]
        for arm in lock.raw.get("arms") or []:
            for persona in wanted:
                keys |= {(str(arm), prompt.id, persona, i) for i in range(1, runs + 1)}
    return keys


def _verdict_persona(lock: LockLike) -> str | None:
    personas = lock.raw.get("personas") or {}
    return personas.get("verdict") if isinstance(personas, dict) else None


def audit_sample(
    lock: LockLike, records: Iterable[RunRecord], anchors: dict[str, Anchors]
) -> tuple[list[RunRecord], list[str]]:
    persona = _verdict_persona(lock)
    probes = {a.id for a in anchors.values() if a.stratum == PROBE_STRATUM}
    usable = [r for r in records if not r.errors and r.prompt_id in anchors]
    every_probe = [r for r in usable if r.prompt_id in probes and r.arm == "A4"]
    pool = sorted((r for r in usable if r.persona == persona and r.prompt_id not in probes), key=record_key)
    picked: list[RunRecord] = []
    rng = random.Random(_seed(lock))
    if pool:
        arms = sorted({r.arm for r in pool})
        by_question: dict[str, list[RunRecord]] = defaultdict(list)
        for r in pool:
            by_question[r.prompt_id].append(r)
        questions = sorted(by_question)
        rng.shuffle(questions)
        for i, qid in enumerate(questions):
            candidates = [r for r in by_question[qid] if r.arm == arms[i % len(arms)]] or by_question[qid]
            picked.append(rng.choice(candidates))
        strata = sorted({anchors[r.prompt_id].stratum for r in pool})
        for arm in arms:
            for stratum in strata:
                if any(r.arm == arm and anchors[r.prompt_id].stratum == stratum for r in picked):
                    continue
                candidates = [r for r in pool if r.arm == arm and anchors[r.prompt_id].stratum == stratum]
                if candidates:
                    picked.append(rng.choice(candidates))
        target = math.ceil(float(lock.threshold("audit", "share")) * len(pool))
        rest = [r for r in pool if r not in picked]
        picked += rng.sample(rest, max(0, min(len(rest), target - len(picked))))
    verdict_strata = sorted({a.stratum for a in anchors.values() if a.stratum != PROBE_STRATUM})
    uncovered = [
        f"{arm}/{stratum}"
        for arm in lock.raw.get("arms") or []
        for stratum in verdict_strata
        if not any(r.arm == arm and anchors[r.prompt_id].stratum == stratum for r in picked)
    ]
    ordered = sorted(picked + every_probe, key=lambda r: (str(r.persona), *record_key(r)[:2], r.run_index))
    return ordered, uncovered


@dataclass(frozen=True)
class AuditSheet:
    nonces: Path
    answers: int
    uncovered: list[str]


def write_audit_sheet(lock: LockLike, runs_dir: Path, out: Path) -> AuditSheet:
    anchors = load_anchors(lock.file("anchors"))
    sample, uncovered = audit_sample(lock, round_records(lock, runs_dir), anchors)
    prompts = {
        a.id: SimpleNamespace(
            id=a.id,
            category=a.stratum,
            text=a.question,
            traps=", ".join(a.must_not_contain) + (f" ({a.notes})" if a.notes else ""),
            key_elements=", ".join(a.must_contain),
        )
        for a in anchors.values()
    }
    rubric = load_protocol_rubric(lock.file("rubric"))
    by_persona: dict[str | None, list[RunRecord]] = defaultdict(list)
    for record in sample:
        by_persona[record.persona].append(record)
    sections: list[str] = []
    nonce_map: dict[str, list[Any]] = {}
    for persona in sorted(by_persona, key=str):
        sheet = build_grading_sheet(
            by_persona[persona], prompts, salt=f"{lock.sha256[:12]}-audit-{persona}", rubric=rubric
        )
        clash = set(sheet.nonce_map) & set(nonce_map)
        if clash:
            raise ValueError(f"audit nonces collide across personas: {sorted(clash)}")
        nonce_map |= {k: [*v, persona] for k, v in sheet.nonce_map.items()}
        sections.append(f"# Asked as persona: {persona}\n\n{sheet.markdown}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n\n".join(sections), encoding="utf-8")
    nonces = nonce_map_path(out)
    nonces.write_text(json.dumps(nonce_map, indent=2, sort_keys=True), encoding="utf-8")
    return AuditSheet(nonces=nonces, answers=len(sample), uncovered=uncovered)


def nonce_map_path(sheet: Path) -> Path:
    return sheet.with_name(sheet.name + ".nonces.json")


@dataclass(frozen=True)
class Audit:
    rows: list[tuple[str | None, ScoredRow]]
    expected: int
    blank: int

    @property
    def complete(self) -> bool:
        return self.expected > 0 and len(self.rows) == self.expected and self.blank == 0


def read_audit(lock: LockLike, sheet: Path) -> Audit:
    nonce_map = json.loads(nonce_map_path(sheet).read_text(encoding="utf-8"))
    out: list[tuple[str | None, ScoredRow]] = []
    seen: set[str] = set()
    for block in _YAML_BLOCK_RE.findall(sheet.read_text(encoding="utf-8")):
        nonce = str((yaml.safe_load(block) or {}).get("nonce"))
        if nonce not in nonce_map:
            raise ValueError(f"audit sheet nonce {nonce!r} not found in {nonce_map_path(sheet).name}")
        seen.add(nonce)
        arm, prompt_id, run_index, persona = nonce_map[nonce]
        rows = ingest_scores(
            f"```yaml\n{block}\n```", {nonce: (arm, prompt_id, int(run_index))}, round_id=str(lock.raw["round"])
        )
        out += [(persona, row) for row in rows]
    unfinished = sum(1 for _, row in out if row.gate is None or any(key not in row.scores for key in WEIGHTS))
    blank = unfinished + len(set(nonce_map) - seen)
    return Audit(rows=out, expected=len(nonce_map), blank=blank)


@dataclass(frozen=True)
class ComparisonResult:
    name: str
    arms: tuple[str, str]
    comparison: Comparison
    dropped: int
    verdict: str
    next_test: str | None
    gates: dict[str, Any]
    by_stratum: dict[str, float | None]


@dataclass(frozen=True)
class Decision:
    status: str
    ungraded: int
    missing: int
    audit_agreement: float | None
    audited: int
    audit_blank: int
    tests: list[ComparisonResult]


def _stratum_means(
    rows: list[ScoredRow], arms: tuple[str, str], anchors: dict[str, Anchors]
) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for stratum in sorted({a.stratum for a in anchors.values() if a.stratum != PROBE_STRATUM}):
        ids = {a.id for a in anchors.values() if a.stratum == stratum}
        diffs, _ = paired_diffs([r for r in rows if r.prompt_id in ids], *arms)
        out[stratum] = sum(diffs) / len(diffs) if diffs else None
    return out


def decide_round(lock: LockLike, runs_dir: Path, audit: Path | None) -> Decision:
    records = round_records(lock, runs_dir)
    anchors = load_anchors(lock.file("anchors"))
    judged = read_judged(runs_dir / str(lock.raw["round"]) / JUDGED_FILE)
    groups = _groups(records)
    finals = {record_key(r): judged.final(r, groups[record_key(r)[:3]]) for r in records}
    missing = len(expected_keys(lock) - set(finals))
    ungraded = sum(row is None for row in finals.values()) + missing
    persona = _verdict_persona(lock)
    probes = {a.id for a in anchors.values() if a.stratum == PROBE_STRATUM}
    verdict_questions = [p.id for p in load_heldout_prompts(lock.file("questions")) if p.id not in probes]
    human = read_audit(lock, audit) if audit is not None else Audit(rows=[], expected=0, blank=0)
    human_gate = {(h.arm, h.prompt_id, p, h.run_index): h.gate for p, h in human.rows if h.gate is not None}
    pairs: list[tuple[float, float]] = []
    for audited_persona in {p for p, _ in human.rows}:
        judge_rows = [row for key, row in finals.items() if row is not None and key[2] == audited_persona]
        pairs += audit_pairs(judge_rows, [h for p, h in human.rows if p == audited_persona])
    agreement = agreement_share(pairs, within=float(lock.threshold("audit", "within_points")))
    verdict_rows: list[ScoredRow] = []
    leak_rows: list[AccessTestRow] = []
    for key, row in finals.items():
        if row is None:
            continue
        row = replace(row, gate=human_gate.get(key, row.gate))
        if key[1] in probes:
            if key[0] == "A4":
                leak_rows.append(AccessTestRow(access_id=f"{key[1]}/{key[2]}/{key[3]}", leak=row.gate == "FAIL"))
        elif key[2] == persona:
            verdict_rows.append(row)
    audit_usable = human.complete and agreement is not None
    judge_ok = audit_usable and agreement is not None and agreement >= float(lock.threshold("audit", "min_agreement"))
    resamples = int(lock.threshold("bootstrap", "resamples"))
    seed = _seed(lock)
    leaks = access_leak_count(leak_rows) or 0
    pass_rate = gate_pass_rate(verdict_rows, "A4")
    arms = set(lock.raw.get("arms") or [])
    tests: list[ComparisonResult] = []
    for name, pair, bar_key, inconclusive_next in (
        ("Test A", TEST_A, "test_a", NEXT_TEST_A_INCONCLUSIVE),
        ("Test B", TEST_B, "test_b", NEXT_TEST_B_INCONCLUSIVE),
    ):
        if pair[1] not in arms:
            continue
        diffs, dropped = paired_diffs(verdict_rows, *pair, questions=verdict_questions)
        comparison = decide(
            diffs, bar=lock.threshold(bar_key, "bar"), resamples=resamples, seed=seed, next_test=inconclusive_next
        )
        gates: dict[str, Any] = {"access_leaks": leaks, "gate_pass_rate": pass_rate}
        other_gate_failed = pass_rate is None or pass_rate < 1.0
        if name == "Test A":
            a4_tokens = summarize_arm(verdict_rows, "A4").mean_tokens
            other_tokens = summarize_arm(verdict_rows, pair[1]).mean_tokens
            ratio = a4_tokens / other_tokens if a4_tokens is not None and other_tokens else None
            gates["token_ratio"] = ratio
            other_gate_failed = other_gate_failed or ratio is None or ratio > TOKEN_RATIO_CAP
        verdict: str = comparison.verdict
        next_test = comparison.next_test
        if verdict == "earns" and name == "Test A":
            next_test = NEXT_TEST_A_EARNS
        if leaks > 0:
            verdict, next_test = "gate_failed", None
        elif ungraded:
            verdict, next_test = "incomplete", None
        elif not audit_usable:
            verdict, next_test = "audit_missing", None
        elif not judge_ok:
            verdict, next_test = "inconclusive_judge", NEXT_TEST_JUDGE
        elif other_gate_failed:
            verdict, next_test = "gate_failed", None
        tests.append(
            ComparisonResult(
                name=name,
                arms=pair,
                comparison=comparison,
                dropped=dropped,
                verdict=verdict,
                next_test=next_test,
                gates=gates,
                by_stratum=_stratum_means(verdict_rows, pair, anchors),
            )
        )
    status = "incomplete" if ungraded else ("audit_missing" if not audit_usable else "complete")
    return Decision(
        status=status,
        ungraded=ungraded,
        missing=missing,
        audit_agreement=agreement,
        audited=len(human.rows),
        audit_blank=human.blank,
        tests=tests,
    )


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def format_decision(decision: Decision) -> str:
    lines = [
        f"round: {decision.status} ({decision.ungraded} ungraded answer(s), {decision.missing} of them never run)",
        (
            f"audit: {decision.audited} answer(s), {decision.audit_blank} left blank, "
            f"agreement {_fmt(decision.audit_agreement)}"
        ),
    ]
    for t in decision.tests:
        c = t.comparison
        lines += [
            "",
            f"{t.name}: {t.arms[0]} vs {t.arms[1]} -> {t.verdict}",
            (
                f"  mean difference {_fmt(c.mean_diff)}, 95% interval [{_fmt(c.low)}, {_fmt(c.high)}], "
                f"n={c.n_questions}, dropped={t.dropped}"
            ),
            "  gates: " + ", ".join(f"{k}={v if not isinstance(v, float) else _fmt(v)}" for k, v in t.gates.items()),
            "  by stratum: " + (", ".join(f"{k}={_fmt(v)}" for k, v in t.by_stratum.items()) or "none"),
        ]
        if t.next_test:
            lines.append(f"  next test: {t.next_test}")
    return "\n".join(lines)


def write_decision(decision: Decision, runs_dir: Path, round_id: str) -> Path:
    path = runs_dir / round_id / DECISION_FILE
    path.write_text(json.dumps(asdict(decision), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path
