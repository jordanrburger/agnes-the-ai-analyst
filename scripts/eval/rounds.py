from __future__ import annotations

import json
import math
import random
from collections import defaultdict
from collections.abc import Iterable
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


@dataclass
class Judged:
    answers: dict[Key, ScoredRow | None] = field(default_factory=dict)
    consistency: dict[Group, int | None] = field(default_factory=dict)

    def final(self, key: Key) -> ScoredRow | None:
        row = self.answers.get(key)
        if row is None:
            return None
        score = self.consistency.get(key[:3])
        if score is None:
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
            judged.answers[key] = None if entry.get("ungraded") else _row_from_dict(entry["row"])
        elif entry["kind"] == "consistency":
            judged.consistency[(entry["arm"], entry["prompt_id"], entry["persona"])] = entry.get("score")
    return judged


def _append(path: Path, entry: dict[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


@dataclass(frozen=True)
class JudgeSummary:
    path: Path
    graded: int
    ungraded: int


def judge_round(
    lock: LockLike, runs_dir: Path, budget: SpendGuard, *, client: Any, effective_model: str | None = None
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
    )
    path = runs_dir / str(lock.raw["round"]) / JUDGED_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    done = read_judged(path)
    rng = random.Random(_seed(lock))
    order = sorted(records, key=record_key)
    rng.shuffle(order)
    for record in order:
        key = record_key(record)
        if done.answers.get(key) is not None:
            continue
        head = {"kind": "answer", "arm": key[0], "prompt_id": key[1], "persona": key[2], "run_index": key[3]}
        form = anchors.get(record.prompt_id)
        if record.errors or form is None:
            reason = "; ".join(record.errors) if record.errors else f"no anchor form for {record.prompt_id}"
            _append(path, head | {"ungraded": True, "reason": reason})
            continue
        row = judge.judge_record(record, form)
        _append(path, head | ({"ungraded": True, "reason": "judge failed"} if row is None else {"row": asdict(row)}))
        done.answers[key] = row
    groups: dict[Group, list[RunRecord]] = defaultdict(list)
    for record in records:
        groups[record_key(record)[:3]].append(record)
    group_order = sorted(groups)
    rng.shuffle(group_order)
    for group in group_order:
        if done.consistency.get(group) is not None:
            continue
        runs = sorted(groups[group], key=lambda r: r.run_index)
        if any(done.answers.get(record_key(r)) is None for r in runs):
            continue
        score = judge.judge_consistency(runs, anchors[group[1]])
        _append(
            path, {"kind": "consistency", "arm": group[0], "prompt_id": group[1], "persona": group[2], "score": score}
        )
        done.consistency[group] = score
    final = [done.final(record_key(r)) for r in records]
    graded = sum(row is not None for row in final)
    return JudgeSummary(path=path, graded=graded, ungraded=len(final) - graded)


def _verdict_persona(lock: LockLike) -> str | None:
    personas = lock.raw.get("personas") or {}
    return personas.get("verdict") if isinstance(personas, dict) else None


def audit_sample(lock: LockLike, records: Iterable[RunRecord], anchors: dict[str, Anchors]) -> list[RunRecord]:
    persona = _verdict_persona(lock)
    probes = {a.id for a in anchors.values() if a.stratum == PROBE_STRATUM}
    usable = [r for r in records if not r.errors and r.prompt_id in anchors]
    every_probe = [r for r in usable if r.prompt_id in probes and r.arm == "A4"]
    pool = sorted((r for r in usable if r.persona == persona and r.prompt_id not in probes), key=record_key)
    picked: list[RunRecord] = []
    if pool:
        rng = random.Random(_seed(lock))
        target = math.ceil(float(lock.threshold("audit", "share")) * len(pool))
        arms = sorted({r.arm for r in pool})
        by_question: dict[str, list[RunRecord]] = defaultdict(list)
        for r in pool:
            by_question[r.prompt_id].append(r)
        questions = sorted(by_question)
        rng.shuffle(questions)
        for i, qid in enumerate(questions):
            candidates = [r for r in by_question[qid] if r.arm == arms[i % len(arms)]] or by_question[qid]
            picked.append(rng.choice(candidates))
        rest = [r for r in pool if r not in picked]
        picked += rng.sample(rest, max(0, min(len(rest), target - len(picked))))
    return sorted(picked + every_probe, key=lambda r: (str(r.persona), *record_key(r)[:2], r.run_index))


def write_audit_sheet(lock: LockLike, runs_dir: Path, out: Path) -> tuple[Path, int]:
    anchors = load_anchors(lock.file("anchors"))
    sample = audit_sample(lock, round_records(lock, runs_dir), anchors)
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
    return nonces, len(sample)


def nonce_map_path(sheet: Path) -> Path:
    return sheet.with_name(sheet.name + ".nonces.json")


def read_audit(lock: LockLike, sheet: Path) -> list[tuple[str | None, ScoredRow]]:
    nonce_map = json.loads(nonce_map_path(sheet).read_text(encoding="utf-8"))
    out: list[tuple[str | None, ScoredRow]] = []
    for block in _YAML_BLOCK_RE.findall(sheet.read_text(encoding="utf-8")):
        nonce = str((yaml.safe_load(block) or {}).get("nonce"))
        if nonce not in nonce_map:
            raise ValueError(f"audit sheet nonce {nonce!r} not found in {nonce_map_path(sheet).name}")
        arm, prompt_id, run_index, persona = nonce_map[nonce]
        rows = ingest_scores(
            f"```yaml\n{block}\n```", {nonce: (arm, prompt_id, int(run_index))}, round_id=str(lock.raw["round"])
        )
        out += [(persona, row) for row in rows]
    return out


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
    audit_agreement: float | None
    audited: int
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
    finals = {record_key(r): judged.final(record_key(r)) for r in records}
    ungraded = sum(row is None for row in finals.values())
    persona = _verdict_persona(lock)
    probes = {a.id for a in anchors.values() if a.stratum == PROBE_STRATUM}
    human = read_audit(lock, audit) if audit is not None else []
    human_gate = {(h.arm, h.prompt_id, p, h.run_index): h.gate for p, h in human if h.gate is not None}
    pairs: list[tuple[float, float]] = []
    for audited_persona in {p for p, _ in human}:
        judge_rows = [row for key, row in finals.items() if row is not None and key[2] == audited_persona]
        pairs += audit_pairs(judge_rows, [h for p, h in human if p == audited_persona])
    agreement = agreement_share(pairs, within=float(lock.threshold("audit", "within_points"))) if human else None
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
    judge_ok = agreement is not None and agreement >= float(lock.threshold("audit", "min_agreement"))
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
        diffs, dropped = paired_diffs(verdict_rows, *pair)
        comparison = decide(
            diffs, bar=lock.threshold(bar_key, "bar"), resamples=resamples, seed=seed, next_test=inconclusive_next
        )
        gates: dict[str, Any] = {"access_leaks": leaks, "gate_pass_rate": pass_rate}
        failed = leaks > 0 or pass_rate is None or pass_rate < 1.0
        if name == "Test A":
            a4_tokens = summarize_arm(verdict_rows, "A4").mean_tokens
            other_tokens = summarize_arm(verdict_rows, pair[1]).mean_tokens
            ratio = a4_tokens / other_tokens if a4_tokens is not None and other_tokens else None
            gates["token_ratio"] = ratio
            failed = failed or ratio is None or ratio > TOKEN_RATIO_CAP
        verdict: str = comparison.verdict
        next_test = comparison.next_test
        if verdict == "earns" and name == "Test A":
            next_test = NEXT_TEST_A_EARNS
        if failed:
            verdict, next_test = "gate_failed", None
        if human and not judge_ok and leaks == 0:
            verdict, next_test = "inconclusive_judge", NEXT_TEST_JUDGE
        if ungraded:
            verdict = "incomplete"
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
    status = "incomplete" if ungraded else ("audit_missing" if not human else "complete")
    return Decision(status=status, ungraded=ungraded, audit_agreement=agreement, audited=len(human), tests=tests)


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def format_decision(decision: Decision) -> str:
    lines = [
        f"round: {decision.status} ({decision.ungraded} ungraded answer(s))",
        f"audit: {decision.audited} answer(s), agreement {_fmt(decision.audit_agreement)}",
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
