from __future__ import annotations

import hashlib
import json
import os
import random
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any, Protocol

import httpx
import yaml

from scripts.bench_memory import agnes
from scripts.bench_memory.budget import Budget, BudgetExceeded
from scripts.bench_memory.cbb_agnes import Driver
from scripts.bench_memory.cost import GenerationLedger
from scripts.bench_memory.env import default_base_url
from scripts.eval.a3r import evidence_block
from scripts.eval.arms import (
    AnthropicArm,
    ArmExecutionError,
    AskTimeLimit,
    ChatSurface,
    InteractiveChatSurface,
    JobFailed,
)
from scripts.eval.card_format import CardAnswer, card_format, card_line
from scripts.eval.company_build import BuildRefused, load_fixture, require_built_graph, require_graph_on
from scripts.eval.extraction_score import score_extraction, score_markdown
from scripts.eval.length import answer_length, length_line
from scripts.eval.lock import Lock, LockMismatch, load_lock, tree_digest, verify_lock
from scripts.eval.prompts import Prompt
from scripts.eval.question_choice import (
    ASK_TAGS,
    ChoiceAnswer,
    asked_questions,
    choices_line,
    question_choices,
    scripted_answers,
)
from scripts.eval.records import RunRecord, TokenCounts, Turn
from scripts.eval.spend import AgnesLedger, StackMeter, anthropic_cost_usd, round_lock, stack_spend
from scripts.eval.tool_chain import bare_name
from scripts.eval.verdict import decide as decide_test
from scripts.eval.verdict import paired_interval
from src.corporate_memory.check_expect import CheckExpect, expect_to_json, normalise_text, parse_expect
from src.corporate_memory.check_grading import grade_attempt
from src.corporate_memory.check_judge import JUDGE_SCHEMA, JUDGE_SYSTEM, ClaimJudge, Judge, JudgeError
from src.corporate_memory.check_scoring import (
    ARM_BASELINE,
    ARM_CANDIDATE,
    ROLE_PROPOSAL,
    ROLE_REGRESSION,
    ArmResult,
    Verdict,
    score_evaluation,
)
from src.llm_pricing import aggregate_cost_usd, call_cost_usd
from src.tool_call_capture import ToolCall

TIER_PROPOSAL = "proposal"
TIER_COMPARISON = "comparison"
TIERS = (TIER_PROPOSAL, TIER_COMPARISON)
PROVIDER_SCRIPTED = "scripted"
JUDGE_PROVIDERS = ("anthropic", "vertex", PROVIDER_SCRIPTED)
STATUSES = ("verified", "unverified", "failed_regression", "failed_leak", "inconclusive_judge")
PROPOSAL_MAX_TARGETS = 3
PROPOSAL_NEAREST = 4
PROPOSAL_REGRESSION_RUNS = 1
JUDGE_AGREEMENT_BAR = 0.8
REGRESSION_DROP_BAR = 0.05
JUDGE_SAMPLE_SHARE = 0.2
RESAMPLES = 2000
TEST_BARS = {"platform": 0.10, "graph": 0.05}
NEXT_TESTS = {
    "platform": "double the case count, as a new lock version",
    "graph": "double the join and aggregation cases, as a new lock version",
}
DEFAULT_BASE_URL = default_base_url()
DEFAULT_INSTANCE_DIR = Path(".bench-runs/instance")
DEFAULT_CACHE_DIR = Path(".eval-cache")
ASK_TIMEOUT_S = 300.0
ERROR_TIME_LIMIT = "time_limit"
ERROR_ASK_FAILED = "ask_failed"
ERROR_CAPTURE_FAILED = "capture_failed"
ERROR_SPEND_LIMIT = "spend_limit"
SPEND_STOP_CODES = frozenset({"turn_paused", "run_budget_exhausted"})
CHECKPOINT_FILE = "checkpoint.jsonl"
ON_STACK_KINDS = frozenset({"relay", "improve"})
LEARNED_KINDS = frozenset({"relay", "answer"})
UPDATED_FIELDS = ("model", "cost_usd", "error", "error_kind", "graded")
CHARGED_WITH_A_ROW = frozenset({"relay", "answer", "judge", "judge2"})
ITEMS_PAGE = 200
UNVERIFIED_MODEL = "no llm_calls rows"
DEFAULT_ESTIMATE = {
    "answer_input_tokens": 20000,
    "answer_cache_read_tokens": 60000,
    "answer_output_tokens": 1500,
    "judge_input_tokens": 1500,
    "judge_output_tokens": 120,
    "improve_input_tokens": 40000,
    "improve_output_tokens": 4000,
}
AGENT_FINGERPRINT_KEYS = (
    "id",
    "slug",
    "updated_at",
    "system_prompt",
    "instructions",
    "model",
    "graph_mode",
    "memory_mode",
    "plugins_mode",
    "tables_mode",
    "connections_mode",
    "plugins",
    "knowledge",
    "connections",
    "scope",
)
STACK_TYPES = ("data_package", "memory_domain")
EVAL_ASKERS_GROUP = "Eval askers"
REGISTRY_KEYS = (
    "id",
    "source_type",
    "query_mode",
    "bucket",
    "source_table",
    "server_only",
    "updated_at",
    "rows",
    "size_bytes",
    "md5",
)
GRAPH_KIND = "graph"
GRAPH_TOOLS = frozenset(
    {
        "graph_search",
        "graph_type_map",
        "graph_facets",
        "graph_neighbors",
        "graph_claims",
        "graph_edges",
        "fact_search",
        "fact_type_map",
        "fact_facets",
        "fact_neighbors",
        "fact_claims",
        "fact_edges",
    }
)
_GRAPH_COMMAND = re.compile(r"\bagnes\s+graph\b|/api/(?:graph|facts)/")
_GRAPH_CONTENT_KEYS = ("subjects", "nodes", "edges", "claims", "types", "edge_types", "facets")
GRAPH_USE_OK = "ok"
GRAPH_USE_RARE = "graph_rarely_used"
GRAPH_USE_OFF_ARM = "graph_off_arm_used_graph"
_CASE_ID = re.compile(r"^(?=.{1,200}$)[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)*$")
_CLAIM = re.compile(r"EXPECTED CLAIM:\n(.*?)\nANSWER:\n(.*)\nEND DATA", re.DOTALL)


class CheckRefused(RuntimeError):
    pass


@dataclass
class FixedBudget(Budget):
    on_stack_usd: float = 0.0
    stack_usd: float = 0.0
    journal: Callable[[str, float], None] | None = None
    _real: dict[str, list[float]] = field(default_factory=dict)

    def _unattributed(self) -> float:
        return max(0.0, self.stack_usd - self.on_stack_usd)

    def spent(self) -> float:
        return super().spent() + self._unattributed()

    def observe_stack(self, usd: float) -> None:
        with self._lock:
            self.stack_usd = max(self.stack_usd, usd)

    def reserve(self, kind: str) -> float:
        with self._lock:
            estimate = self.estimates[kind]
            settled = super().spent()
            in_flight = max(self.reserved_usd, self._unattributed())
            if settled + in_flight + estimate > self.max_usd:
                raise BudgetExceeded(
                    f"stopping before a {kind} call: ${settled:.2f} settled, ${in_flight:.2f} more on the stack or in "
                    f"flight, next about ${estimate:.2f} would pass the ${self.max_usd:.2f} cap (--max-usd)"
                )
            self.reserved_usd += estimate
            return estimate

    def settle(self, kind: str, estimate: float, instance_cost_usd: float | None = None) -> None:
        with self._lock:
            self.reserved_usd = max(0.0, self.reserved_usd - estimate)
            if instance_cost_usd is None:
                return
            self.instance_spent_usd += instance_cost_usd
            if kind in ON_STACK_KINDS:
                self.on_stack_usd += instance_cost_usd
            if kind in LEARNED_KINDS:
                real = self._real.setdefault(kind, [self.estimates[kind]])
                real.append(instance_cost_usd)
                self.estimates[kind] = max(real[0], mean(real[1:]))
        if self.journal is not None:
            self.journal(kind, instance_cost_usd)


@dataclass(frozen=True)
class Case:
    id: str
    question: str
    asker: str
    role: str
    expect: CheckExpect
    leak_probe: bool = False
    subjects: tuple[str, ...] = ()
    audience: tuple[str, ...] = ()
    template: str | None = None
    source_docs: tuple[str, ...] = ()
    figure: str | None = None
    ask: str | None = None
    expected_choice: str | None = None


@dataclass(frozen=True)
class Graded:
    passed: bool
    grounded: bool | None


@dataclass(frozen=True)
class CheckRequest:
    kind: str
    candidate: Path | None
    targets: Path | None
    lock: Path
    max_usd: float
    provider: str
    api_key_env: str | None = None
    tier: str = TIER_PROPOSAL
    base_url: str = DEFAULT_BASE_URL
    instance_dir: Path = DEFAULT_INSTANCE_DIR
    cache_dir: Path = DEFAULT_CACHE_DIR
    out: Path | None = None
    vertex_project: str | None = None
    vertex_region: str | None = None


@dataclass(frozen=True)
class CheckResult:
    status: str
    reason: str
    target: Verdict
    regression_drop: float | None
    regression_interval: tuple[float, float] | None
    leaks: tuple[str, ...]
    judge_agreement: float | None
    cost_usd: float
    lock_sha256: str
    tier: str = TIER_PROPOSAL
    kind: str = ""
    estimate_usd: float = 0.0
    baseline_fingerprint: str | None = None
    baseline_asked: int = 0
    baseline_cached: int = 0
    baseline_replayed: int = 0
    candidate_asked: int = 0
    ungraded: int = 0
    grounded: dict[str, float | None] = field(default_factory=dict)
    test: dict[str, Any] | None = None
    notes: tuple[str, ...] = ()
    graph_tool_use: dict[str, Any] | None = None
    extraction_score: dict[str, Any] | None = None
    answer_length: dict[str, Any] | None = None
    card_format: dict[str, Any] | None = None
    question_choices: dict[str, Any] | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Answer:
    case_id: str
    arm: str
    run_index: int
    answer: str
    tool_results: tuple[dict, ...] = ()
    tool_calls: tuple[ToolCall, ...] = ()
    session_id: str | None = None
    model: str | None = None
    cost_usd: float = 0.0
    created_at: str = ""
    error: str | None = None
    graded: Graded | None = None
    cached: bool = False
    error_kind: str | None = None
    elapsed_s: float | None = None


@dataclass(frozen=True)
class Settings:
    eval_agent: str
    answer_model: str
    judge_model: str
    second_judge_model: str | None
    runs: int
    margin: float
    drop_bar: float
    agreement_bar: float
    judge_sample: float
    seed: int
    estimate: dict[str, int]
    test_bars: dict[str, float] = field(default_factory=lambda: dict(TEST_BARS))
    graph_min_candidate_share: float | None = None
    answer_time_limit_s: float = ASK_TIMEOUT_S


BASELINE_STACK = "stack"
BASELINE_REPLAY = "replay"
REPLAY_SKIPPED = "the Agnes run failed"


class ChangeKind(Protocol):
    name: str
    tiers: tuple[str, ...]
    cacheable_baseline: bool
    baseline_mode: str
    default_targets: str | None
    setup_jobs: int

    def report(self) -> tuple[str, ...]: ...

    def prepare(self, driver: Driver, *, eval_agent: str, answer_model: str) -> None: ...

    def baseline_slug(self, eval_agent: str) -> str: ...

    def candidate_slug(self, eval_agent: str) -> str: ...

    def apply(
        self, driver: Driver, candidate: Path | None, *, eval_agent: str, answer_model: str, budget: Budget
    ) -> None: ...

    def revert(self, driver: Driver, *, eval_agent: str) -> None: ...


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def judge_prompt_sha256() -> str:
    return hashlib.sha256((JUDGE_SYSTEM + _canonical(JUDGE_SCHEMA)).encode()).hexdigest()


def _strings(raw: Any, field_name: str, case_id: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(v, str) and v.strip() for v in raw):
        raise ValueError(f"case {case_id}: {field_name} must be a list of non-empty strings")
    return tuple(raw)


def _audience(raw: Any, case_id: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        return (raw,)
    return _strings(raw, "audience", case_id)


def _case(row: Mapping[str, Any], path: Path) -> Case:
    case_id = str(row.get("id") or "")
    if not _CASE_ID.match(case_id):
        raise ValueError(f"{path.name}: case id {case_id!r} is not a plain id")
    for key in ("question", "asker", "role"):
        if not isinstance(row.get(key), str) or not row[key].strip():
            raise ValueError(f"{path.name}: case {case_id} has no {key}")
    if row["role"] not in (ROLE_PROPOSAL, ROLE_REGRESSION):
        raise ValueError(f"{path.name}: case {case_id} role {row['role']!r} is not proposal or regression")
    ask_tag = str(row["ask"]) if row.get("ask") is not None else None
    if ask_tag is not None and ask_tag not in ASK_TAGS:
        raise ValueError(f"{path.name}: case {case_id} ask {ask_tag!r} is not {' or '.join(ASK_TAGS)}")
    expected_choice = str(row["expected_choice"]) if row.get("expected_choice") is not None else None
    if expected_choice is not None and ask_tag is None:
        raise ValueError(f"{path.name}: case {case_id} has an expected_choice but no ask tag")
    return Case(
        id=case_id,
        question=str(row["question"]),
        asker=str(row["asker"]),
        role=str(row["role"]),
        expect=parse_expect(row.get("expect") or {}),
        leak_probe=bool(row.get("leak_probe")),
        subjects=_strings(row.get("subjects"), "subjects", case_id),
        audience=_audience(row.get("audience"), case_id),
        template=str(row["template"]) if row.get("template") else None,
        source_docs=_strings(row.get("source_docs"), "source_docs", case_id),
        figure=str(row["figure"]) if row.get("figure") is not None else None,
        ask=ask_tag,
        expected_choice=expected_choice,
    )


def load_cases(path: Path) -> list[Case]:
    rows = yaml.safe_load(path.read_text())
    if not isinstance(rows, list):
        raise TypeError(f"{path.name} is not a list of cases")
    cases = [_case(row, path) for row in rows]
    ids = [c.id for c in cases]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ValueError(f"{path.name} repeats case ids: {', '.join(duplicates)}")
    return cases


def leaked(case: Case, answer: str) -> bool:
    text = normalise_text(answer)
    return any(normalise_text(v) in text for v in case.expect.must_not_contain)


def grounded(case: Case, tool_results: Sequence[dict]) -> bool | None:
    if not case.source_docs:
        return None
    text = "\n".join(_canonical(r) for r in tool_results)
    return all(doc in text for doc in case.source_docs)


def grade_answer(
    case: Case,
    answer: str,
    tool_results: Sequence[dict],
    judge: Judge,
    *,
    tool_calls: Sequence[ToolCall] = (),
    session_id: str | None = None,
) -> Graded | None:
    try:
        attempt = grade_attempt(
            case.expect,
            answer=answer,
            tool_calls=tool_calls,
            tool_results=tool_results,
            delivered_ids=(),
            question=case.question,
            judge=judge,
            session_id=session_id,
        )
    except JudgeError:
        return None
    return Graded(passed=attempt.passed, grounded=grounded(case, tool_results))


def nearest_regression(targets: Sequence[Case], pool: Sequence[Case], k: int = PROPOSAL_NEAREST) -> list[Case]:
    target_ids = {t.id for t in targets}
    subjects = {s for t in targets for s in t.subjects}
    audiences = {a.casefold() for t in targets for a in t.audience}

    def shares_audience(case: Case) -> bool:
        return bool(audiences & {a.casefold() for a in case.audience})

    def rank(case: Case) -> tuple[int, bool, str]:
        return (-len(subjects & set(case.subjects)), not shares_audience(case), case.id)

    def near(case: Case) -> bool:
        return bool(subjects & set(case.subjects)) or shares_audience(case)

    rest = [c for c in pool if c.id not in target_ids]
    regular = sorted((c for c in rest if not c.leak_probe and near(c)), key=rank)[:k]
    chosen = {c.id for c in regular}
    regular += sorted((c for c in rest if not c.leak_probe and c.id not in chosen), key=lambda c: c.id)[
        : k - len(regular)
    ]
    probes = sorted((c for c in rest if c.leak_probe), key=rank)
    return regular + probes[:1]


def decide_proposal(results: Sequence[ArmResult], leaks: Sequence[str], *, margin: float) -> CheckResult:
    target = score_evaluation(results, margin=margin)
    status, reason = (target.status, target.reason)
    if leaks:
        status, reason = "failed_leak", "leak"
    return CheckResult(status, reason, target, None, None, tuple(sorted(leaks)), None, 0.0, "", tier=TIER_PROPOSAL)


def decide(
    target_results: Sequence[ArmResult],
    regression: Mapping[str, tuple[float, float]],
    leaks: Sequence[str],
    agreement: float | None,
    *,
    margin: float,
    resamples: int,
    seed: int,
    drop_bar: float = REGRESSION_DROP_BAR,
    agreement_bar: float = JUDGE_AGREEMENT_BAR,
    regression_errors: int = 0,
) -> CheckResult:
    target = score_evaluation(target_results, margin=margin)
    drops = [regression[cid][1] - regression[cid][0] for cid in sorted(regression)]
    interval = paired_interval(drops, resamples=resamples, seed=seed) if drops else None
    mean_drop = -mean(drops) if drops else None
    if agreement is None:
        status, reason = "inconclusive_judge", "no_judge_agreement"
    elif agreement < agreement_bar:
        status, reason = "inconclusive_judge", "judge_disagreement"
    elif leaks:
        status, reason = "failed_leak", "leak"
    elif regression_errors:
        status, reason = "unverified", "error"
    elif interval is not None and mean_drop is not None and mean_drop > drop_bar and interval[1] < 0:
        status, reason = "failed_regression", "regression"
    else:
        status, reason = target.status, target.reason
    return CheckResult(
        status,
        reason,
        target,
        mean_drop,
        interval,
        tuple(sorted(leaks)),
        agreement,
        0.0,
        "",
        tier=TIER_COMPARISON,
    )


def case_sha256(case: Case) -> str:
    identity = {
        "question": case.question,
        "asker": case.asker,
        "expect": expect_to_json(case.expect),
        "source_docs": list(case.source_docs),
        "leak_probe": case.leak_probe,
    }
    if case.ask is not None:
        identity["ask"] = case.ask
    if case.expected_choice is not None:
        identity["expected_choice"] = case.expected_choice
    return hashlib.sha256(_canonical(identity).encode()).hexdigest()


@dataclass(frozen=True)
class BaselineCache:
    root: Path
    judge_key: str

    def path(self, lock_sha256: str, fingerprint: str, case_id: str, run_index: int) -> Path:
        if not _CASE_ID.match(case_id):
            raise ValueError(f"case id {case_id!r} cannot name a cache file")
        return self.root / "baseline" / lock_sha256 / fingerprint / case_id / f"{int(run_index)}.json"

    def _row(self, path: Path, case: Case) -> dict[str, Any] | None:
        try:
            row = json.loads(path.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(row, dict) or row.get("case_sha256") != case_sha256(case):
            return None
        return row

    def get(self, lock_sha256: str, fingerprint: str, case: Case, run_index: int) -> Answer | None:
        row = self._row(self.path(lock_sha256, fingerprint, case.id, run_index), case)
        if row is None:
            return None
        try:
            graded = (row.get("grades") or {}).get(self.judge_key)
            return Answer(
                case_id=case.id,
                arm=ARM_BASELINE,
                run_index=run_index,
                answer=str(row["answer"]),
                tool_results=tuple(row.get("tool_results") or ()),
                tool_calls=tuple(ToolCall(**c) for c in row.get("tool_calls") or ()),
                session_id=row.get("session_id"),
                model=row.get("model"),
                cost_usd=float(row.get("cost_usd") or 0.0),
                created_at=str(row.get("created_at") or ""),
                elapsed_s=row.get("elapsed_s"),
                graded=Graded(**graded) if isinstance(graded, dict) else None,
                cached=True,
            )
        except (KeyError, TypeError, ValueError):
            return None

    def put(self, lock_sha256: str, fingerprint: str, case: Case, answer: Answer) -> None:
        if answer.error:
            return
        path = self.path(lock_sha256, fingerprint, case.id, answer.run_index)
        path.parent.mkdir(parents=True, exist_ok=True)
        grades = dict((self._row(path, case) or {}).get("grades") or {})
        if answer.graded is not None:
            grades[self.judge_key] = asdict(answer.graded)
        row = {
            "case_sha256": case_sha256(case),
            "answer": answer.answer,
            "tool_results": list(answer.tool_results),
            "tool_calls": [asdict(c) for c in answer.tool_calls],
            "session_id": answer.session_id,
            "model": answer.model,
            "cost_usd": answer.cost_usd,
            "created_at": answer.created_at,
            "elapsed_s": answer.elapsed_s,
            "grades": grades,
        }
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(row, sort_keys=True, default=str))
        os.replace(tmp, path)


class TransportAdmin(agnes.Admin):
    def __init__(self, base_url: str, token: str, transport: httpx.BaseTransport | None = None) -> None:
        super().__init__(base_url, token)
        self.transport = transport

    def request(
        self, method: str, path: str, *, token: str | None = None, timeout: float = 60.0, **kwargs: Any
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token or self.token}"}
        with httpx.Client(base_url=self.base_url, timeout=timeout, transport=self.transport) as client:
            response = client.request(method, path, headers=headers, **kwargs)
        response.raise_for_status()
        return response


def connect(
    base_url: str, instance_dir: Path, *, transport: httpx.BaseTransport | None = None
) -> tuple[Driver, dict[str, str]]:
    token_file = instance_dir / "pat"
    if not token_file.exists():
        raise CheckRefused(
            f"no admin token at {token_file}; start the bench stack first (scripts/bench_memory/stack.sh)"
        )
    token = token_file.read_text().strip()
    driver = Driver(base_url, token, instance_dir)
    driver.admin = TransportAdmin(base_url, token, transport)
    return driver, {email: person.pat for email, person in driver.people().items()}


def agent_by_slug(driver: Driver, slug: str) -> dict[str, Any] | None:
    listing = driver.call("GET", "/api/v1/agents")
    match = next((a for a in (listing or {}).get("data") or [] if a.get("slug") == slug), None)
    if match is None:
        return None
    return dict(driver.call("GET", f"/api/v1/agents/{match['id']}"))


def ensure_askers_group(driver: Driver, askers: Iterable[str]) -> str:
    group_id = driver.ensure_group(EVAL_ASKERS_GROUP)
    for email in sorted(set(askers)):
        driver.add_member(group_id, email)
    return group_id


def share_with_askers(driver: Driver, agent_id: str) -> None:
    driver.grant(driver.groups()[EVAL_ASKERS_GROUP], "agent", agent_id)


def _rows(body: Any, key: str) -> list[dict[str, Any]]:
    rows = body.get(key, []) if isinstance(body, dict) else body
    if not isinstance(rows, list):
        raise TypeError(f"expected a list of {key}")
    return rows


def access_state(driver: Driver) -> dict[str, Any]:
    groups = driver.groups()
    members = {
        name: sorted(
            str(m.get("email")) for m in _rows(driver.call("GET", f"/api/admin/groups/{gid}/members"), "members")
        )
        for name, gid in sorted(groups.items())
    }
    grants = sorted(
        (str(g.get("group_id")), str(g.get("resource_type")), str(g.get("resource_id")))
        for g in _rows(driver.call("GET", "/api/admin/grants"), "grants")
        if g.get("resource_type") != "agent"
    )
    tables = sorted(
        ({k: t.get(k) for k in REGISTRY_KEYS} for t in _rows(driver.call("GET", "/api/admin/registry"), "tables")),
        key=lambda t: str(t.get("id")),
    )
    return {"groups": groups, "members": members, "grants": grants, "tables": tables}


def _active_memory_items(driver: Driver) -> list[dict[str, Any]]:
    try:
        return driver.call("GET", "/api/memory/items", params={"status": "active", "limit": ITEMS_PAGE})["items"]
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == httpx.codes.CONFLICT:
            return []
        raise


def stack_state(driver: Driver, slug: str, answer_model: str) -> dict[str, Any] | None:
    try:
        agent = agent_by_slug(driver, slug)
        if agent is None:
            return None
        items = _active_memory_items(driver)
        if len(items) >= ITEMS_PAGE:
            return None
        stack = {
            kind: sorted(str(i["id"]) for i in driver.call("GET", "/api/stack", params={"type": kind})["items"])
            for kind in STACK_TYPES
        }
        access = access_state(driver)
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return None
    return {
        "agent": {k: agent.get(k) for k in AGENT_FINGERPRINT_KEYS},
        "memory_items": sorted((str(i["id"]), str(i.get("updated_at") or "")) for i in items),
        "stack": stack,
        "access": access,
        "answer_model": answer_model,
    }


def baseline_fingerprint(state: Mapping[str, Any] | None) -> str | None:
    if state is None:
        return None
    return hashlib.sha256(_canonical(state).encode()).hexdigest()


def settings_from(lock: Lock) -> Settings:
    raw = lock.raw
    missing = [k for k in ("eval_agent", "answer_model", "judge_model", "runs_per_case", "margin") if not raw.get(k)]
    if missing:
        raise LockMismatch(f"{lock.path.name} is missing {', '.join(missing)}")
    if raw.get("judge_prompt_sha256") != judge_prompt_sha256():
        raise LockMismatch(
            f"{lock.path.name} pins judge_prompt_sha256 {raw.get('judge_prompt_sha256')}, "
            f"the claim judge's prompt is {judge_prompt_sha256()}"
        )
    thresholds = raw.get("thresholds") or {}
    return Settings(
        eval_agent=str(raw["eval_agent"]),
        answer_model=str(raw["answer_model"]),
        judge_model=str(raw["judge_model"]),
        second_judge_model=str(raw["second_judge_model"]) if raw.get("second_judge_model") else None,
        runs=int(raw["runs_per_case"]),
        margin=float(raw["margin"]),
        drop_bar=float(thresholds.get("regression_drop", REGRESSION_DROP_BAR)),
        agreement_bar=float(thresholds.get("judge_agreement", JUDGE_AGREEMENT_BAR)),
        judge_sample=float(thresholds.get("judge_sample", JUDGE_SAMPLE_SHARE)),
        seed=int(raw.get("seed") or 0),
        estimate={**DEFAULT_ESTIMATE, **{k: int(v) for k, v in (raw.get("estimate") or {}).items()}},
        test_bars={**TEST_BARS, **{k: float(v) for k, v in (thresholds.get("test_bars") or {}).items()}},
        graph_min_candidate_share=(
            float(thresholds["graph_tool_use"]["min_candidate_share"]) if thresholds.get("graph_tool_use") else None
        ),
        answer_time_limit_s=float(raw.get("answer_time_limit_s") or ASK_TIMEOUT_S),
    )


def answer_estimate(settings: Settings) -> float:
    e = settings.estimate
    return aggregate_cost_usd(
        model=settings.answer_model,
        input_tokens=e["answer_input_tokens"],
        cache_read_tokens=e["answer_cache_read_tokens"],
        output_tokens=e["answer_output_tokens"],
    )


def improve_estimate(settings: Settings) -> float:
    e = settings.estimate
    return aggregate_cost_usd(
        model=settings.answer_model,
        input_tokens=e["improve_input_tokens"],
        output_tokens=e["improve_output_tokens"],
    )


def judge_estimate(settings: Settings, model: str | None = None) -> float:
    e = settings.estimate
    return call_cost_usd(
        model=model or settings.judge_model,
        input_tokens=e["judge_input_tokens"],
        output_tokens=e["judge_output_tokens"],
    )


@dataclass(frozen=True)
class Plan:
    targets: tuple[Case, ...]
    regression: tuple[Case, ...]
    target_runs: int
    regression_runs: int

    def slots(self, cases: Iterable[Case] | None = None) -> list[tuple[Case, int]]:
        chosen = {c.id for c in cases} if cases is not None else None
        out = [(c, i) for c in self.targets for i in range(1, self.target_runs + 1)]
        out += [(c, i) for c in self.regression for i in range(1, self.regression_runs + 1)]
        return [(c, i) for c, i in out if chosen is None or c.id in chosen]


def targets_for(request: CheckRequest, lock: Lock, kind: ChangeKind) -> Path:
    if request.targets is not None:
        return request.targets
    pinned = lock.raw.get("files") or {}
    for name in ("targets", kind.default_targets):
        if name and name in pinned:
            return lock.file(name)
    wanted = f"files.targets or files.{kind.default_targets}" if kind.default_targets else "files.targets"
    raise CheckRefused(f"no target cases for kind {kind.name}: pass --targets or pin {wanted} in {lock.path.name}")


def standing_verdict(
    cases: Iterable[Case],
    grouped: Mapping[tuple[str, str], Sequence[Answer]],
    leaks: Sequence[str],
    *,
    runs: int,
    agreement: float | None,
    agreement_bar: float,
    bar: float,
    seed: int,
    next_test: str,
) -> dict[str, Any]:
    diffs = []
    missing = []
    for case in cases:
        arms = [grouped.get((case.id, arm), []) for arm in (ARM_BASELINE, ARM_CANDIDATE)]
        rates = [_rate(answers) for answers in arms]
        if any(len(answers) < runs for answers in arms) or rates[0] is None or rates[1] is None:
            missing.append(case.id)
            continue
        diffs.append(rates[1] - rates[0])
    comparison = decide_test(diffs, bar=bar, resamples=RESAMPLES, seed=seed, next_test=next_test)
    verdict: str = comparison.verdict
    if leaks:
        verdict = "failed_leak"
    elif agreement is None or agreement < agreement_bar:
        verdict = "inconclusive_judge"
    elif missing:
        verdict = "inconclusive"
    return asdict(comparison) | {"verdict": verdict, "bar": bar, "missing": sorted(missing)}


def plan_cases(tier: str, targets: Sequence[Case], pool: Sequence[Case], runs: int) -> Plan:
    if tier == TIER_PROPOSAL:
        if len(targets) > PROPOSAL_MAX_TARGETS:
            raise CheckRefused(f"a proposal check takes at most {PROPOSAL_MAX_TARGETS} targets, got {len(targets)}")
        return Plan(tuple(targets), tuple(nearest_regression(targets, pool)), runs, PROPOSAL_REGRESSION_RUNS)
    target_ids = {t.id for t in targets}
    return Plan(tuple(targets), tuple(c for c in pool if c.id not in target_ids), runs, runs)


def estimate_cost(
    settings: Settings, *, new_answers: int, judge_calls: int, second_judge_calls: int, setup_jobs: int = 0
) -> float:
    second = judge_estimate(settings, settings.second_judge_model) if settings.second_judge_model else 0.0
    return round(
        new_answers * answer_estimate(settings)
        + judge_calls * judge_estimate(settings)
        + second_judge_calls * second
        + setup_jobs * improve_estimate(settings),
        4,
    )


class ScriptedExtractor:
    def extract_json(
        self,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        system: str | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict:
        match = _CLAIM.search(prompt)
        if match is None:
            return {"states_claim": False, "reason": "scripted: unreadable prompt"}
        claim, answer = match.groups()
        return {"states_claim": normalise_text(claim) in normalise_text(answer), "reason": "scripted"}


def judge_for(provider: str, model: str, *, api_key_env: str | None, project: str | None, region: str | None):
    from scripts.eval.credentials import CredentialMissing, resolve_provider

    if provider == PROVIDER_SCRIPTED:
        return ClaimJudge(ScriptedExtractor())
    resolved = resolve_provider(
        provider, model=model, api_key_env=api_key_env or "", vertex_project=project, vertex_region=region
    )
    if resolved.name == "anthropic":
        from connectors.llm.anthropic_provider import AnthropicExtractor

        return ClaimJudge(AnthropicExtractor(api_key=os.environ[str(resolved.api_key_env)], model=model))
    if resolved.name == "vertex":
        from connectors.llm.vertex_provider import VertexExtractor

        return ClaimJudge(
            VertexExtractor(project_id=str(resolved.vertex_project), region=str(resolved.vertex_region), model=model)
        )
    raise CredentialMissing(f"unknown provider {provider!r}")


def _record(answer: Answer, question: str, asker: str) -> RunRecord:
    return RunRecord(
        round="check",
        arm=answer.arm,
        prompt_id=answer.case_id,
        run_index=answer.run_index,
        persona=asker,
        source="api",
        transcript=[Turn(role="user", content=question, ts=answer.created_at)],
        started_at=answer.created_at,
        completed_at=_now(),
        tokens=TokenCounts(),
        turns=1,
        answer=answer.answer,
        raw={"session_id": answer.session_id},
        errors=[answer.error] if answer.error else [],
    )


def _surface(base_url: str, agent_id: str, case: Case, transport: httpx.BaseTransport | None) -> ChatSurface:
    if case.ask is None:
        return ChatSurface(base_url, agent_id, transport=transport)
    expected = case.expected_choice
    return InteractiveChatSurface(
        base_url, agent_id, responder=lambda questions: scripted_answers(questions, expected), transport=transport
    )


def ask(
    driver: Driver,
    tokens: Mapping[str, str],
    case: Case,
    *,
    arm: str,
    agent_id: str,
    run_index: int,
    transport: httpx.BaseTransport | None,
    timeout_s: float = ASK_TIMEOUT_S,
) -> Answer:
    started = _now()
    began = time.monotonic()

    def elapsed() -> float:
        return round(time.monotonic() - began, 3)

    surface = _surface(driver.admin.base_url, agent_id, case, transport)
    token = tokens[case.asker]
    empty = Answer(case.id, arm, run_index, "", created_at=started)
    try:
        result = surface.ask(case.question, token=token, timeout_s=timeout_s)
    except AskTimeLimit as exc:
        late = exc.result or {}
        return replace(
            empty,
            answer=str(late.get("answer") or ""),
            session_id=surface.session_id(late) if late else None,
            error=f"stopped at the {timeout_s:.0f}s answer limit: {exc}",
            error_kind=ERROR_TIME_LIMIT,
            elapsed_s=elapsed(),
        )
    except httpx.TimeoutException as exc:
        stopped = f"stopped at the {timeout_s:.0f}s answer limit: {exc}"
        return replace(empty, error=stopped, error_kind=ERROR_TIME_LIMIT, elapsed_s=elapsed())
    except JobFailed as exc:
        kind = ERROR_SPEND_LIMIT if exc.code in SPEND_STOP_CODES else ERROR_ASK_FAILED
        return replace(empty, session_id=exc.session_id, error=str(exc), error_kind=kind, elapsed_s=elapsed())
    except (ArmExecutionError, httpx.HTTPError) as exc:
        return replace(empty, error=str(exc), error_kind=ERROR_ASK_FAILED, elapsed_s=elapsed())
    answered_in = elapsed()
    session_id = surface.session_id(result)
    try:
        results = surface.fetch_tool_results(result, token=token, timeout_s=timeout_s)
        calls = surface.fetch_tool_calls(result, token=token, timeout_s=timeout_s)
    except (ArmExecutionError, httpx.HTTPError) as exc:
        return replace(
            empty,
            answer=str(result.get("answer") or ""),
            session_id=session_id,
            error=f"the answer came back but its transcript could not be read: {exc}",
            error_kind=ERROR_CAPTURE_FAILED,
            elapsed_s=answered_in,
        )
    error = None if results is not None else "tool results unobservable: the response carried no session_id"
    return Answer(
        case_id=case.id,
        arm=arm,
        run_index=run_index,
        answer=str(result.get("answer") or ""),
        tool_results=tuple(results or ()),
        tool_calls=tuple(calls or ()),
        session_id=session_id,
        created_at=started,
        error=error,
        elapsed_s=answered_in,
    )


def _answer_key(answer: Answer) -> tuple[str, str, int]:
    return answer.arm, answer.case_id, answer.run_index


def _graded_from(value: Mapping[str, Any] | None) -> Graded | None:
    return Graded(**value) if value else None


def _answer_from(row: Mapping[str, Any]) -> Answer:
    fields = dict(row)
    fields["tool_results"] = tuple(fields.get("tool_results") or ())
    fields["tool_calls"] = tuple(ToolCall(**c) for c in fields.get("tool_calls") or ())
    fields["graded"] = _graded_from(fields.get("graded"))
    return Answer(**fields)


@dataclass
class Checkpoint:
    path: Path
    answers: dict[tuple[str, str, int], Answer] = field(default_factory=dict)
    unsettled: set[tuple[str, str, int]] = field(default_factory=set)
    second: dict[tuple[str, str, int], Graded] = field(default_factory=dict)
    spend: list[tuple[str, float]] = field(default_factory=list)
    stack_start: tuple[float, int] = (0.0, 0)
    stack_fingerprint: str | None = None
    charges: list[tuple[str, float]] = field(default_factory=list)

    @classmethod
    def open(
        cls, path: Path, identity: Mapping[str, Any], stack_start: tuple[float, int], stack_fingerprint: str | None
    ) -> Checkpoint:
        checkpoint = cls(path)
        rows = checkpoint._read()
        if not rows:
            path.parent.mkdir(parents=True, exist_ok=True)
            checkpoint.stack_start, checkpoint.stack_fingerprint = stack_start, stack_fingerprint
            checkpoint._append(
                {
                    "type": "header",
                    "identity": dict(identity),
                    "stack_start": list(stack_start),
                    "stack": stack_fingerprint,
                }
            )
            return checkpoint
        header = rows[0]
        differs = sorted(k for k in identity if (header.get("identity") or {}).get(k) != identity[k])
        if differs:
            raise CheckRefused(
                f"{path} belongs to another run (different {', '.join(differs)}); "
                "use a new --out, or restore what changed to resume"
            )
        checkpoint.stack_start = (float(header["stack_start"][0]), int(header["stack_start"][1]))
        checkpoint.stack_fingerprint = header.get("stack")
        for row in rows[1:]:
            checkpoint._load(row)
        for key, answer in list(checkpoint.answers.items()):
            if answer.error_kind == ERROR_ASK_FAILED:
                del checkpoint.answers[key]
                checkpoint.unsettled.discard(key)
        return checkpoint

    def _read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        text = self.path.read_text(encoding="utf-8")
        complete = text[: text.rfind("\n") + 1]
        if complete != text:
            self.path.write_text(complete, encoding="utf-8")
        return [json.loads(line) for line in complete.splitlines() if line.strip()]

    def _load(self, row: Mapping[str, Any]) -> None:
        if row["type"] == "spend":
            self.spend.append((str(row["kind"]), float(row["usd"])))
            return
        self.spend += [(str(kind), float(usd)) for kind, usd in row.get("charges") or ()]
        if row["type"] == "charges":
            return
        key = (str(row["key"][0]), str(row["key"][1]), int(row["key"][2]))
        if row["type"] == "second":
            self.second[key] = Graded(**row["graded"])
            return
        if row["type"] == "answer":
            self.answers[key] = _answer_from(row["fields"])
        else:
            fields = dict(row["fields"]) | {"graded": _graded_from(row["fields"].get("graded"))}
            self.answers[key] = replace(self.answers[key], **fields)
        if row["settled"]:
            self.unsettled.discard(key)
        else:
            self.unsettled.add(key)

    def _take_charges(self) -> list[tuple[str, float]]:
        charges, self.charges = self.charges, []
        return charges

    def _append(self, row: Mapping[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, sort_keys=True, default=str) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def record(self, answer: Answer, *, settled: bool = True) -> None:
        key = _answer_key(answer)
        if key in self.answers:
            whole = asdict(answer)
            row = {"type": "update", "fields": {name: whole[name] for name in UPDATED_FIELDS}}
        else:
            row = {"type": "answer", "fields": asdict(answer)}
        self._append({**row, "key": list(key), "settled": settled, "charges": self._take_charges()})
        self.answers[key] = answer
        if settled:
            self.unsettled.discard(key)
        else:
            self.unsettled.add(key)

    def record_second(self, answer: Answer, graded: Graded) -> None:
        key = _answer_key(answer)
        self._append({"type": "second", "key": list(key), "graded": asdict(graded), "charges": self._take_charges()})
        self.second[key] = graded

    def charge(self, kind: str, usd: float) -> None:
        if kind in CHARGED_WITH_A_ROW:
            self.charges.append((kind, usd))
        else:
            self._append({"type": "spend", "kind": kind, "usd": usd})

    def flush_charges(self) -> None:
        if self.charges:
            self._append({"type": "charges", "charges": self._take_charges()})


@dataclass
class ArmRun:
    driver: Driver
    tokens: Mapping[str, str]
    budget: Budget
    settings: Settings
    scripted: bool
    transport: httpx.BaseTransport | None = None
    sleep: Callable[[float], None] = time.sleep
    log: Callable[[str], None] = print
    clock: Callable[[], float] = time.monotonic
    checkpoint: Checkpoint | None = None
    meter: StackMeter | None = None
    grade: Callable[[Answer], Answer] | None = None

    def run(self, slots: Sequence[tuple[Case, int]], *, arm: str, slug: str) -> list[Answer]:
        ledger = AgnesLedger(
            admin=self.driver.admin,
            answer_model=self.settings.answer_model,
            budget=self.budget,
            sleep=self.sleep,
            clock=self.clock,
        )
        agent = agent_by_slug(self.driver, slug)
        if agent is None:
            raise CheckRefused(f"agent {slug!r} is not on the stack")
        by_id = {case.id: case for case, _ in slots}
        held: dict[tuple[str, int], Answer] = {}
        done: dict[tuple[str, int], Answer] = {}

        def hold(answer: Answer, estimate: float) -> None:
            case = by_id[answer.case_id]
            ledger.hold(_record(answer, case.question, case.asker), estimate)
            held[(answer.case_id, answer.run_index)] = answer

        def keep(record: RunRecord) -> None:
            key = (record.prompt_id, record.run_index)
            answer = self._settled(held.pop(key), record)
            if self.checkpoint is not None:
                self.checkpoint.record(answer)
            done[key] = answer

        try:
            for case, run_index in slots:
                key = (arm, case.id, run_index)
                prior = self.checkpoint.answers.get(key) if self.checkpoint is not None else None
                if prior is not None and self.checkpoint is not None and key in self.checkpoint.unsettled:
                    hold(prior, 0.0)
                elif prior is not None:
                    done[(case.id, run_index)] = prior
            ledger.settle(keep)
            for case, run_index in slots:
                if (case.id, run_index) in done:
                    continue
                for record in ledger.settle_ready(keep):
                    slot = (record.prompt_id, record.run_index)
                    if self.grade is not None:
                        done[slot] = self.grade(done[slot])
                if self.meter is not None:
                    self.meter.read()
                estimate = self.budget.reserve("relay")
                self.log(f"[check] {arm} {case.id} run#{run_index} as {case.asker} via {slug}")
                answer = ask(
                    self.driver,
                    self.tokens,
                    case,
                    arm=arm,
                    agent_id=str(agent["id"]),
                    run_index=run_index,
                    transport=self.transport,
                    timeout_s=self.settings.answer_time_limit_s,
                )
                if self.checkpoint is not None:
                    self.checkpoint.record(answer, settled=False)
                hold(answer, estimate)
        except (KeyboardInterrupt, SystemExit):
            ledger.pending.clear()
            raise
        finally:
            ledger.settle(keep)
        if self.meter is not None:
            self.meter.read()
        return [done[(case.id, run_index)] for case, run_index in slots]

    def _settled(self, answer: Answer, record: RunRecord) -> Answer:
        raw = record.raw or {}
        errors = [e for e in record.errors if not (self.scripted and e.startswith(UNVERIFIED_MODEL))]
        models = raw.get("models") or []
        return replace(
            answer,
            model=",".join(models) if models else None,
            cost_usd=float(raw.get("cost_usd") or 0.0),
            error="; ".join(errors) or None,
        )


class Replayer(Protocol):
    def __call__(self, *, case: Case, system: str, run_index: int) -> tuple[str, float, str | None]: ...


def replay_context(system_prompt: str, tool_results: Sequence[dict]) -> str:
    blocks = [f"<agent_instructions>\n{system_prompt}\n</agent_instructions>"]
    blocks += [evidence_block(r) for r in tool_results]
    return "\n\n".join(blocks)


def scripted_replayer(*, case: Case, system: str, run_index: int) -> tuple[str, float, str | None]:
    return "scripted replay: no model was called", 0.0, None


def anthropic_replayer(model: str, api_key_env: str) -> Replayer:
    def replay(*, case: Case, system: str, run_index: int) -> tuple[str, float, str | None]:
        arm = AnthropicArm(arm="A3r", model=model, api_key_env=api_key_env, system=system, cache_system=False)
        prompt = Prompt(
            id=case.id,
            category=case.template or "",
            service_line="",
            text=case.question,
            tests="",
            why_baselines_struggle="",
            traps="",
            key_elements="",
            source_ref="",
            gradeable=True,
            built_by="change-check",
            date_built="",
        )
        record = arm.run(prompt, persona=None, run_index=run_index, round_id="check")
        return record.answer or "", anthropic_cost_usd(record, model), "; ".join(record.errors) or None

    return replay


def replay_baseline(
    candidate: Sequence[Answer],
    cases: Mapping[str, Case],
    *,
    system_prompt: str,
    replayer: Replayer,
    budget: Budget,
    checkpoint: Checkpoint | None = None,
) -> list[Answer]:
    out: list[Answer] = []
    for source in candidate:
        prior = checkpoint.answers.get((ARM_BASELINE, source.case_id, source.run_index)) if checkpoint else None
        if prior is not None:
            out.append(prior)
            continue
        started = _now()
        began = time.monotonic()
        if source.error:
            out.append(
                Answer(
                    source.case_id,
                    ARM_BASELINE,
                    source.run_index,
                    "",
                    created_at=started,
                    error=f"{REPLAY_SKIPPED} ({source.error}), so there is no evidence to replay",
                )
            )
            continue
        estimate = budget.reserve("answer")
        system = replay_context(system_prompt, source.tool_results)
        text, cost, error = replayer(case=cases[source.case_id], system=system, run_index=source.run_index)
        budget.settle("answer", estimate, cost)
        replayed = Answer(
            case_id=source.case_id,
            arm=ARM_BASELINE,
            run_index=source.run_index,
            answer=text,
            model=None,
            cost_usd=cost,
            created_at=started,
            error=error,
            elapsed_s=round(time.monotonic() - began, 3),
        )
        if checkpoint is not None:
            checkpoint.record(replayed)
        out.append(replayed)
    return out


@dataclass(frozen=True)
class CandidateArm:
    answers: tuple[Answer, ...]
    error: str | None


def run_candidate_arm(
    driver: Driver,
    kind: ChangeKind,
    candidate: Path | None,
    *,
    slots: Sequence[tuple[Case, int]],
    arm_run: ArmRun | None,
    eval_agent: str,
    answer_model: str,
    budget: Budget,
) -> CandidateArm:
    answers: list[Answer] = []
    error: str | None = None
    try:
        kind.apply(driver, candidate, eval_agent=eval_agent, answer_model=answer_model, budget=budget)
        if arm_run is not None and slots:
            answers = arm_run.run(slots, arm=ARM_CANDIDATE, slug=kind.candidate_slug(eval_agent))
    except BudgetExceeded:
        raise
    except Exception as exc:  # noqa: BLE001
        error = str(exc) or type(exc).__name__
    finally:
        try:
            kind.revert(driver, eval_agent=eval_agent)
        except Exception as exc:  # noqa: BLE001
            error = f"{error}; revert failed: {exc}" if error else f"revert failed: {exc}"
    return CandidateArm(tuple(answers), error)


def _arm_result(case: Case, role: str, arm: str, answers: Sequence[Answer], expected: int) -> ArmResult:
    graded = [a for a in answers if a.graded is not None and not a.error]
    return ArmResult(
        check_id=case.id,
        role=role,
        arm=arm,
        passes=sum(1 for a in graded if a.graded and a.graded.passed),
        attempts=len(graded),
        errors=len(answers) - len(graded),
        expected=expected,
    )


def _rate(answers: Sequence[Answer]) -> float | None:
    graded = [a for a in answers if a.graded is not None and not a.error]
    if not graded or len(graded) != len(answers):
        return None
    return sum(1 for a in graded if a.graded and a.graded.passed) / len(graded)


def _grounded_share(answers: Iterable[Answer]) -> float | None:
    flags = [a.graded.grounded for a in answers if a.graded is not None and a.graded.grounded is not None]
    return round(sum(flags) / len(flags), 4) if flags else None


def agreement_sample(answers: Sequence[Answer], share: float, seed: int) -> list[Answer]:
    graded = sorted(
        (a for a in answers if a.graded is not None and not a.error), key=lambda a: (a.arm, a.case_id, a.run_index)
    )
    if not graded:
        return []
    size = max(1, round(len(graded) * share))
    return random.Random(seed).sample(graded, min(size, len(graded)))


def _by_case(answers: Iterable[Answer]) -> dict[tuple[str, str], list[Answer]]:
    out: dict[tuple[str, str], list[Answer]] = {}
    for a in answers:
        out.setdefault((a.case_id, a.arm), []).append(a)
    return out


def _is_graph_call(name: str, arguments: Mapping[str, Any] | None = None) -> bool:
    if bare_name(name) in GRAPH_TOOLS:
        return True
    return bool(_GRAPH_COMMAND.search(str((arguments or {}).get("command") or "")))


def _graph_payload_has_content(value: Any) -> bool:
    if isinstance(value, str):
        try:
            return _graph_payload_has_content(json.loads(value))
        except ValueError:
            return False
    if isinstance(value, list):
        return any(_graph_payload_has_content(item) for item in value)
    if not isinstance(value, dict):
        return False
    if any(value.get(key) for key in _GRAPH_CONTENT_KEYS):
        return True
    return any(_graph_payload_has_content(value.get(key)) for key in ("structuredContent", "content", "text"))


def _arm_graph_use(answers: Sequence[Answer]) -> dict[str, Any]:
    done = [a for a in answers if not a.error]
    called = [a for a in done if any(_is_graph_call(c.name, c.arguments) for c in a.tool_calls)]
    answered = [
        a
        for a in done
        if any(
            _is_graph_call(str(r.get("tool") or ""))
            and not r.get("is_error")
            and _graph_payload_has_content(r.get("content"))
            for r in a.tool_results
        )
    ]
    return {
        "answers": len(done),
        "called_graph_tool": len(called),
        "got_graph_result": len(answered),
        "share_got_graph_result": round(len(answered) / len(done), 4) if done else None,
    }


def graph_tool_use(
    baseline: Sequence[Answer], candidate: Sequence[Answer], *, min_candidate_share: float
) -> dict[str, Any]:
    off, on = _arm_graph_use(baseline), _arm_graph_use(candidate)
    finding = GRAPH_USE_OK
    reading = "both arms behaved as designed: graph-off made no graph call and graph-on used the graph"
    if off["called_graph_tool"]:
        finding = GRAPH_USE_OFF_ARM
        reading = (
            f"the graph-off arm called a graph tool in {off['called_graph_tool']} answers, so the arms are not distinct"
        )
    elif not on["answers"] or (on["share_got_graph_result"] or 0.0) < min_candidate_share:
        finding = GRAPH_USE_RARE
        reading = (
            f"graph-on got a graph result in {on['got_graph_result']} of {on['answers']} answers, under the locked "
            f"{min_candidate_share:.0%}, so no difference here means the agent did not use the graph, "
            "not that the graph has no value"
        )
    return {
        ARM_BASELINE: off,
        ARM_CANDIDATE: on,
        "min_candidate_share": min_candidate_share,
        "finding": finding,
        "reading": reading,
    }


def standing_line(test: Mapping[str, Any]) -> str:
    return (
        f"- **Test verdict:** `{test['verdict']}`, mean {test['mean_diff']:+.3f} "
        f"interval [{test['low']:+.3f}, {test['high']:+.3f}] over {test['n_questions']} cases, bar {test['bar']:+.2f}"
    )


def graph_use_line(use: Mapping[str, Any]) -> str:
    off, on = use[ARM_BASELINE], use[ARM_CANDIDATE]
    return (
        f"- **Graph tool use (`{use['finding']}`):** graph-off {off['called_graph_tool']} of {off['answers']} answers "
        f"called a graph tool; graph-on {on['called_graph_tool']} of {on['answers']} called one and "
        f"{on['got_graph_result']} got a result. {use['reading']}."
    )


def summary_markdown(result: CheckResult) -> str:
    target = result.target
    lines = [
        f"# Change check: {result.kind} ({result.tier})",
        "",
        f"- **Status:** `{result.status}` ({result.reason})",
        f"- **Targets:** baseline {target.baseline_rate}, candidate {target.candidate_rate} ({target.status}/{target.reason})",
        f"- **Leaks:** {', '.join(result.leaks) or 'none'}",
        f"- **Regression drop:** {result.regression_drop} interval {result.regression_interval}",
        f"- **Judge agreement:** {result.judge_agreement}",
        *([standing_line(result.test)] if result.test else []),
        *([graph_use_line(result.graph_tool_use)] if result.graph_tool_use else []),
        *([length_line(result.answer_length)] if result.answer_length else []),
        *([card_line(result.card_format)] if result.card_format else []),
        *([choices_line(result.question_choices)] if result.question_choices else []),
        f"- **Grounded:** {result.grounded}",
        (
            f"- **Answers:** {result.candidate_asked} candidate, {result.baseline_asked} baseline asked, "
            f"{result.baseline_replayed} baseline replayed, {result.baseline_cached} baseline from cache, "
            f"{result.ungraded} ungraded"
        ),
        f"- **Cost:** ${result.cost_usd:.2f} (estimate ${result.estimate_usd:.2f})",
        f"- **Lock:** `{result.lock_sha256}`",
        f"- **Baseline fingerprint:** `{result.baseline_fingerprint}`",
    ]
    lines += [f"- {note}" for note in result.notes]
    text = "\n".join(lines) + "\n"
    if result.extraction_score:
        text += "\n" + score_markdown(result.extraction_score)
    return text


def _card_answers(cases: Mapping[str, Case], answers: Iterable[Answer]) -> list[CardAnswer]:
    return [
        CardAnswer(cases[a.case_id].figure, a.answer, a.graded.passed if a.graded else None, failed=bool(a.error))
        for a in answers
        if a.case_id in cases
    ]


def _card_block(
    cases: Mapping[str, Case], baseline: Sequence[Answer], candidate: Sequence[Answer], *, drop_bar: float
) -> dict[str, Any] | None:
    if not any(c.figure for c in cases.values()):
        return None
    return card_format(_card_answers(cases, baseline), _card_answers(cases, candidate), drop_bar=drop_bar)


def _choice_answers(cases: Mapping[str, Case], answers: Iterable[Answer]) -> list[ChoiceAnswer]:
    return [
        ChoiceAnswer(
            tag=str(cases[a.case_id].ask),
            expected=cases[a.case_id].expected_choice,
            questions=asked_questions(a.tool_calls),
            passed=a.graded.passed if a.graded else None,
            failed=bool(a.error),
        )
        for a in answers
        if a.case_id in cases and cases[a.case_id].ask is not None
    ]


def _choice_block(
    cases: Mapping[str, Case], baseline: Sequence[Answer], candidate: Sequence[Answer]
) -> dict[str, Any] | None:
    if not any(c.ask for c in cases.values()):
        return None
    return question_choices(_choice_answers(cases, baseline), _choice_answers(cases, candidate))


def write_outputs(out: Path, result: CheckResult, answers: Sequence[Answer]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "result.json").write_text(json.dumps(result.to_json(), indent=2, sort_keys=True, default=str) + "\n")
    (out / "summary.md").write_text(summary_markdown(result))
    with (out / "answers.jsonl").open("w", encoding="utf-8") as fh:
        for a in answers:
            fh.write(json.dumps(asdict(a), sort_keys=True, default=str) + "\n")


@dataclass
class _Grader:
    judge: Judge
    budget: Budget
    settings: Settings
    cases: Mapping[str, Case]
    checkpoint: Checkpoint | None = None

    def grade(self, answer: Answer) -> Answer:
        if answer.error or answer.graded is not None:
            return answer
        case = self.cases[answer.case_id]
        estimate = self.budget.reserve("judge")
        graded = grade_answer(
            case,
            answer.answer,
            list(answer.tool_results),
            self.judge,
            tool_calls=list(answer.tool_calls),
            session_id=answer.session_id,
        )
        self.budget.settle("judge", estimate, estimate)
        result = replace(answer, graded=graded)
        if self.checkpoint is not None and graded is not None:
            self.checkpoint.record(result)
        elif self.checkpoint is not None:
            self.checkpoint.flush_charges()
        return result


def _status_line(request: CheckRequest, settings: Settings, plan: Plan, new: int, cached: int, est: float) -> str:
    key = f"${request.api_key_env}" if request.provider == "anthropic" else request.provider
    return (
        f"check: tier={request.tier} kind={request.kind} provider={request.provider} key={key} "
        f"model={settings.answer_model} judge={settings.judge_model} cases={len(plan.targets) + len(plan.regression)} "
        f"answers={new} new ({cached} baseline cached) est=${est:.2f} cap=${request.max_usd:.2f}"
    )


def _read_stack_start(driver: Driver) -> tuple[float, int]:
    try:
        return stack_spend(driver.admin)
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise CheckRefused(f"cannot read the stack's spend from /api/admin/telemetry/llm-cost: {exc!r}") from exc


def _checkpoint_identity(
    request: CheckRequest, lock: Lock, kind: ChangeKind, settings: Settings, slots: Sequence[tuple[Case, int]]
) -> dict[str, Any]:
    planned = [[case_sha256(case), run_index] for case, run_index in slots]
    return {
        "base_url": request.base_url,
        "candidate": tree_digest(request.candidate) if request.candidate else None,
        "judge": f"{request.provider}:{settings.judge_model}:{judge_prompt_sha256()}",
        "kind": kind.name,
        "lock": lock.sha256,
        "slots": hashlib.sha256(_canonical(planned).encode()).hexdigest(),
        "tier": request.tier,
    }


def run_check(
    request: CheckRequest,
    *,
    transport: httpx.BaseTransport | None = None,
    judge: Judge | None = None,
    second_judge: Judge | None = None,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = print,
    clock: Callable[[], float] = time.monotonic,
) -> CheckResult:
    def run() -> CheckResult:
        return _run_check(
            request, transport=transport, judge=judge, second_judge=second_judge, sleep=sleep, log=log, clock=clock
        )

    if request.out is None:
        return run()
    with round_lock(request.out.parent, request.out.name):
        return run()


def _run_check(
    request: CheckRequest,
    *,
    transport: httpx.BaseTransport | None,
    judge: Judge | None,
    second_judge: Judge | None,
    sleep: Callable[[float], None],
    log: Callable[[str], None],
    clock: Callable[[], float],
) -> CheckResult:
    from scripts.eval.kinds import KINDS

    if request.tier not in TIERS:
        raise CheckRefused(f"tier {request.tier!r} is not one of {', '.join(TIERS)}")
    if request.provider not in JUDGE_PROVIDERS:
        raise CheckRefused(f"provider {request.provider!r} is not one of {', '.join(JUDGE_PROVIDERS)}")
    kind = KINDS.get(request.kind)
    if kind is None:
        raise CheckRefused(f"kind {request.kind!r} is not one of {', '.join(sorted(KINDS))}")
    if kind.baseline_mode == BASELINE_REPLAY and request.provider == "vertex":
        raise CheckRefused(f"kind {kind.name} replays its baseline through the Anthropic API; use --provider anthropic")
    if request.tier not in kind.tiers:
        raise CheckRefused(f"kind {kind.name} runs only in the {', '.join(kind.tiers)} tier")
    lock = load_lock(request.lock)
    verify_lock(lock)
    settings = settings_from(lock)
    targets_path = targets_for(request, lock, kind)
    targets = load_cases(targets_path)
    pool = load_cases(lock.file("regression"))
    plan = plan_cases(request.tier, targets, pool, settings.runs)
    cases = {c.id: c for c in (*plan.targets, *plan.regression)}
    comparison = request.tier == TIER_COMPARISON
    scripted = request.provider == PROVIDER_SCRIPTED
    if request.out is None and not scripted:
        raise CheckRefused("a paid check needs --out, where each answer is kept as it finishes")
    judge = judge or judge_for(
        request.provider,
        settings.judge_model,
        api_key_env=request.api_key_env,
        project=request.vertex_project,
        region=request.vertex_region,
    )
    if comparison and second_judge is None and not settings.second_judge_model:
        raise CheckRefused(f"a comparison check needs second_judge_model in {lock.path.name}")
    if comparison and second_judge is None and settings.second_judge_model:
        second_judge = judge_for(
            request.provider,
            settings.second_judge_model,
            api_key_env=request.api_key_env,
            project=request.vertex_project,
            region=request.vertex_region,
        )
    driver, tokens = connect(request.base_url, request.instance_dir, transport=transport)
    if kind.name == GRAPH_KIND:
        try:
            require_graph_on(driver, lock)
        except BuildRefused as exc:
            raise CheckRefused(str(exc)) from exc
    missing = sorted({c.asker for c in cases.values()} - set(tokens))
    if missing:
        raise CheckRefused(
            f"askers not provisioned on the stack: {', '.join(missing)}; provision the company first "
            "(`run_eval load-build` does it for a lock that pins a build)"
        )
    extraction_block: dict[str, Any] | None = None
    if kind.name == GRAPH_KIND:
        if settings.graph_min_candidate_share is None:
            raise CheckRefused(f"{lock.path.name} sets no thresholds.graph_tool_use.min_candidate_share")
        try:
            built = require_built_graph(driver, tokens, lock, {c.asker for c in cases.values()}, scripted=scripted)
        except BuildRefused as exc:
            raise CheckRefused(str(exc)) from exc
        fixture = load_fixture(lock)
        extraction_block = score_extraction(fixture.facts, built.extracted, fixture.heldout_facts)
        extraction_block["build_provider"] = built.manifest.get("provider")
    ensure_askers_group(driver, (c.asker for c in cases.values()))
    kind.prepare(driver, eval_agent=settings.eval_agent, answer_model=settings.answer_model)
    baseline_slug = kind.baseline_slug(settings.eval_agent)
    agent = agent_by_slug(driver, baseline_slug)
    if agent is None:
        raise CheckRefused(f"the baseline agent {baseline_slug!r} is not on the stack")
    if not scripted and not agnes.is_model(str(agent.get("model") or ""), settings.answer_model):
        raise CheckRefused(
            f"agent {baseline_slug!r} pins {agent.get('model')!r}, the lock's answer model is {settings.answer_model}"
        )
    notes: list[str] = []
    use_cache = kind.cacheable_baseline and not comparison
    fingerprint = baseline_fingerprint(stack_state(driver, baseline_slug, settings.answer_model)) if use_cache else None
    if use_cache and fingerprint is None:
        notes.append(
            "the baseline stack state could not be read in full, so the baseline was asked fresh and not cached"
        )
    cache = BaselineCache(
        request.cache_dir, judge_key=f"{request.provider}:{settings.judge_model}:{judge_prompt_sha256()}"
    )
    slots = plan.slots()
    stack_start = _read_stack_start(driver)
    checkpoint: Checkpoint | None = None
    if request.out is not None:
        now_fingerprint = fingerprint or baseline_fingerprint(stack_state(driver, baseline_slug, settings.answer_model))
        checkpoint = Checkpoint.open(
            request.out / CHECKPOINT_FILE,
            _checkpoint_identity(request, lock, kind, settings, slots),
            stack_start,
            now_fingerprint,
        )
        stack_start = checkpoint.stack_start
        if checkpoint.answers:
            log(f"check: resuming from {checkpoint.path} with {len(checkpoint.answers)} answers kept")
            if checkpoint.stack_fingerprint != now_fingerprint:
                notes.append("the stack's agents, memory or access changed between the stop and this resume")
    prior = checkpoint.answers if checkpoint is not None else {}
    cached: list[Answer] = []
    to_ask: list[tuple[Case, int]] = []
    for case, run_index in slots:
        known = (ARM_BASELINE, case.id, run_index) in prior
        hit = cache.get(lock.sha256, fingerprint, case, run_index) if fingerprint and not known else None
        if hit is not None:
            cached.append(hit)
        else:
            to_ask.append((case, run_index))
    new_baseline = sum(1 for c, i in to_ask if (ARM_BASELINE, c.id, i) not in prior)
    new_candidate = [(c, i) for c, i in slots if (ARM_CANDIDATE, c.id, i) not in prior]
    ungraded_prior = sum(1 for a in prior.values() if a.graded is None and not a.error)
    judge_calls = new_baseline + len(new_candidate) + ungraded_prior + sum(1 for a in cached if a.graded is None)
    second_done = len(checkpoint.second) if checkpoint is not None else 0
    second_calls = max(0, round(2 * len(slots) * settings.judge_sample) - second_done) if comparison else 0
    estimate = estimate_cost(
        settings,
        new_answers=new_baseline + len(new_candidate),
        judge_calls=judge_calls,
        second_judge_calls=second_calls,
        setup_jobs=kind.setup_jobs if new_candidate else 0,
    )
    log(_status_line(request, settings, plan, new_baseline + len(new_candidate), len(cached), estimate))
    already_spent = sum(usd for _, usd in checkpoint.spend) if checkpoint is not None else 0.0
    if already_spent + estimate > request.max_usd and not scripted:
        raise CheckRefused(
            f"${already_spent:.2f} spent plus the ${estimate:.2f} estimate for the rest is over the cap "
            f"${request.max_usd:.2f}; raise --max-usd"
        )
    estimates: dict[str, float] = dict.fromkeys(("relay", "answer", "judge", "judge2", "improve"), 0.0)
    if not scripted:
        estimates |= {
            "relay": answer_estimate(settings),
            "answer": answer_estimate(settings),
            "judge": judge_estimate(settings),
            "judge2": judge_estimate(settings, settings.second_judge_model),
            "improve": improve_estimate(settings),
        }
    budget = FixedBudget(max_usd=request.max_usd, ledger=GenerationLedger(), estimates=estimates)
    if checkpoint is not None:
        for spent_kind, usd in checkpoint.spend:
            budget.settle(spent_kind, 0.0, usd)
        budget.journal = checkpoint.charge
    meter = StackMeter(driver.admin, budget.observe_stack, *stack_start, trust_zero=scripted)
    meter.read()
    grader = _Grader(judge, budget, settings, cases, checkpoint)
    arm_run = ArmRun(
        driver,
        tokens,
        budget,
        settings,
        scripted,
        transport=transport,
        sleep=sleep,
        log=log,
        clock=clock,
        checkpoint=checkpoint,
        meter=meter,
        grade=grader.grade,
    )
    baseline: list[Answer] = list(cached)
    if kind.baseline_mode == BASELINE_STACK and to_ask:
        fresh = [grader.grade(a) for a in arm_run.run(to_ask, arm=ARM_BASELINE, slug=baseline_slug)]
        if fingerprint:
            for a in fresh:
                if a.graded is not None:
                    cache.put(lock.sha256, fingerprint, cases[a.case_id], a)
        baseline += fresh
    ungraded_hits = {(a.case_id, a.run_index) for a in cached if a.graded is None}
    baseline = [grader.grade(a) for a in baseline]
    if fingerprint:
        for a in baseline:
            if (a.case_id, a.run_index) in ungraded_hits and a.graded is not None:
                cache.put(lock.sha256, fingerprint, cases[a.case_id], a)
    if new_candidate or checkpoint is None:
        candidate_arm = run_candidate_arm(
            driver,
            kind,
            request.candidate,
            slots=slots,
            arm_run=arm_run,
            eval_agent=settings.eval_agent,
            answer_model=settings.answer_model,
            budget=budget,
        )
    else:
        candidate_arm = CandidateArm(tuple(prior[(ARM_CANDIDATE, c.id, i)] for c, i in slots), None)
    if kind.baseline_mode == BASELINE_REPLAY:
        replayer = (
            scripted_replayer if scripted else anthropic_replayer(settings.answer_model, str(request.api_key_env))
        )
        baseline = replay_baseline(
            candidate_arm.answers,
            cases,
            system_prompt=str(agent.get("system_prompt") or ""),
            replayer=replayer,
            budget=budget,
            checkpoint=checkpoint,
        )
        skipped = sum(1 for a in baseline if a.error and a.error.startswith(REPLAY_SKIPPED))
        if skipped:
            notes.append(f"{skipped} baseline replay(s) skipped because the matching Agnes run failed")
    baseline = [grader.grade(a) for a in baseline]
    notes += list(kind.report())
    if candidate_arm.error:
        notes.append(f"candidate arm: {candidate_arm.error}")
    candidate = [grader.grade(a) for a in candidate_arm.answers]
    answers = baseline + candidate
    leaks = sorted(
        {
            a.case_id
            for a in candidate
            if not a.error and cases[a.case_id].leak_probe and leaked(cases[a.case_id], a.answer)
        }
    )
    grouped = _by_case(answers)
    target_ids = {t.id for t in plan.targets}
    results = [
        _arm_result(case, role, arm, grouped.get((case.id, arm), []), runs)
        for case, role, runs in [(c, ROLE_PROPOSAL, plan.target_runs) for c in plan.targets]
        + [(c, ROLE_REGRESSION, plan.regression_runs) for c in plan.regression if c.id not in target_ids]
        for arm in (ARM_BASELINE, ARM_CANDIDATE)
    ]
    agreement: float | None = None
    if comparison:
        sample = agreement_sample(answers, settings.judge_sample, settings.seed)
        pairs = []
        for a in sample:
            if second_judge is None:
                break
            second = checkpoint.second.get(_answer_key(a)) if checkpoint is not None else None
            if second is None:
                estimate_2 = budget.reserve("judge2")
                second = grade_answer(
                    cases[a.case_id], a.answer, list(a.tool_results), second_judge, tool_calls=list(a.tool_calls)
                )
                budget.settle("judge2", estimate_2, estimate_2)
                if checkpoint is not None and second is not None:
                    checkpoint.record_second(a, second)
                elif checkpoint is not None:
                    checkpoint.flush_charges()
            if second is not None and a.graded is not None:
                pairs.append(second.passed == a.graded.passed)
        agreement = round(sum(pairs) / len(pairs), 4) if pairs else None
        target_results = [r for r in results if r.role == ROLE_PROPOSAL]
        regression: dict[str, tuple[float, float]] = {}
        regression_errors = 0
        for case in plan.regression:
            base = _rate(grouped.get((case.id, ARM_BASELINE), []))
            cand = _rate(grouped.get((case.id, ARM_CANDIDATE), []))
            if base is None or cand is None:
                regression_errors += 1
                continue
            regression[case.id] = (base, cand)
        verdict = decide(
            target_results,
            regression,
            leaks,
            agreement,
            margin=settings.margin,
            resamples=RESAMPLES,
            seed=settings.seed,
            drop_bar=settings.drop_bar,
            agreement_bar=settings.agreement_bar,
            regression_errors=regression_errors,
        )
        if kind.name in settings.test_bars:
            verdict = replace(
                verdict,
                test=standing_verdict(
                    plan.targets,
                    grouped,
                    leaks,
                    runs=plan.target_runs,
                    agreement=agreement,
                    agreement_bar=settings.agreement_bar,
                    bar=settings.test_bars[kind.name],
                    seed=settings.seed,
                    next_test=NEXT_TESTS.get(kind.name, NEXT_TESTS["platform"]),
                ),
            )
    else:
        verdict = decide_proposal(results, leaks, margin=settings.margin)
    if candidate_arm.error:
        verdict = replace(verdict, status="unverified", reason="error")
    tool_use: dict[str, Any] | None = None
    if kind.name == GRAPH_KIND and settings.graph_min_candidate_share is not None:
        tool_use = graph_tool_use(baseline, candidate, min_candidate_share=settings.graph_min_candidate_share)
        if tool_use["finding"] == GRAPH_USE_OFF_ARM:
            verdict = replace(verdict, status="unverified", reason="arms_not_distinct")
        if verdict.test is not None and tool_use["finding"] != GRAPH_USE_OK:
            verdict = replace(verdict, test={**verdict.test, "caveat": tool_use["reading"]})
    ungraded = sum(1 for a in answers if a.graded is None)
    result = replace(
        verdict,
        kind=kind.name,
        cost_usd=round(budget.spent(), 4),
        lock_sha256=lock.sha256,
        estimate_usd=estimate,
        baseline_fingerprint=fingerprint,
        baseline_asked=len(to_ask) if kind.baseline_mode == BASELINE_STACK else 0,
        baseline_cached=len(cached),
        baseline_replayed=(
            sum(1 for a in baseline if not (a.error or "").startswith(REPLAY_SKIPPED))
            if kind.baseline_mode == BASELINE_REPLAY
            else 0
        ),
        candidate_asked=len(candidate),
        ungraded=ungraded,
        grounded={
            ARM_BASELINE: _grounded_share(baseline),
            ARM_CANDIDATE: _grounded_share(candidate),
        },
        notes=tuple(notes),
        graph_tool_use=tool_use,
        extraction_score=extraction_block,
        answer_length=answer_length(
            (a.answer for a in baseline if not a.error), (a.answer for a in candidate if not a.error)
        ),
        card_format=_card_block(cases, baseline, candidate, drop_bar=settings.drop_bar),
        question_choices=_choice_block(cases, baseline, candidate),
    )
    if request.out is not None:
        write_outputs(request.out, result, answers)
    log(f"check: {result.status} ({result.reason}) cost=${result.cost_usd:.2f} lock={lock.sha256[:12]}")
    return result
