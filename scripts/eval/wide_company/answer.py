from __future__ import annotations

import hashlib
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx


from scripts.bench_memory import agnes
from scripts.bench_memory.cbb_agnes import Driver
from scripts.bench_memory.cost import GenerationLedger
from scripts.eval.checks import (
    ARM_BASELINE,
    ARM_CANDIDATE,
    CHECKPOINT_FILE,
    GRAPH_KIND,
    ROLE_PROPOSAL,
    ArmRun,
    Case,
    Checkpoint,
    CheckRefused,
    FixedBudget,
    Settings,
    StackMeter,
    _canonical,
    _read_stack_start,
    agent_by_slug,
    answer_estimate,
    baseline_fingerprint,
    case_sha256,
    connect,
    ensure_askers_group,
    settings_from,
    stack_state,
)
from scripts.eval.company_build import PROVIDER_SCRIPTED, BuildRefused, require_built_graph, require_graph_on
from scripts.eval.lock import Lock, load_lock, verify_lock
from scripts.eval.spend import round_lock
from scripts.eval.wide_company.layer import lock_cases
from src.corporate_memory.check_expect import CheckExpect

TIERS = ("narrow", "medium", "wide", "layer")
STACK_SCRIPTED = "scripted"
STACK_PAID = "paid"
PROFILE_KEYS = ("sandbox_template", "egress_allow", "max_turns", "tool_timeout_s", "run_budget_usd", "max_run_minutes")
ARM_NAMES = {"A": ARM_BASELINE, "B": ARM_CANDIDATE, "C": ARM_CANDIDATE, "D": ARM_CANDIDATE}
ARM_LABELS = {
    "A": "graph off",
    "B": "graph, today's tools",
    "C": "graph with the aggregate tool",
    "D": "perfect graph with the aggregate tool",
}
GRAPH_ARMS = ("B", "C", "D")
EXACT_ANSWER_ARMS = ("C", "D")
AGGREGATE_PROBE = {"metric": "count", "type": "product", "limit": 1}
NO_EXPECTATION = CheckExpect(must_contain=(), must_not_contain=(), tables=(), metrics=(), expected_source=None)


@dataclass(frozen=True)
class AnswerRequest:
    lock: Path
    tiers: tuple[str, ...]
    max_usd: float
    out: Path
    stack: str
    base_url: str = "http://127.0.0.1:8765"
    instance_dir: Path = Path(".bench-runs/instance")
    runs: int = 1
    answer_budget_usd: float | None = None
    plan_only: bool = False
    command: str = ""
    arm: str = "A"
    case_ids: tuple[str, ...] = ()


def _stored_profile(driver: Driver, path: str, token: str) -> dict[str, Any]:
    stored = driver.admin.request("GET", path, token=token).json().get("profile") or {}
    return {key: stored.get(key) for key in PROFILE_KEYS if stored.get(key) not in (None, [])}


def _put_profile(driver: Driver, path: str, token: str, body: Mapping[str, Any]) -> dict[str, Any]:
    try:
        return dict(driver.admin.request("PUT", path, token=token, json=dict(body)).json())
    except httpx.HTTPStatusError as exc:
        raise CheckRefused(
            f"the stack refused the agent's execution profile ({exc.response.status_code}: {exc.response.text[:300]}); "
            "fix the profile by hand, then rerun"
        ) from exc


def set_answer_budget(driver: Driver, agent_id: str, budget_usd: float) -> float | None:
    from scripts.eval.kinds import session_token

    path = f"/api/v1/agents/{agent_id}/execution-profile"
    token = session_token(driver)
    stored = _stored_profile(driver, path, token)
    saved = _put_profile(driver, path, token, stored | {"run_budget_usd": budget_usd})
    kept = (saved.get("effective") or {}).get("run_budget_usd")
    if kept is None or abs(float(kept) - budget_usd) > 1e-9:
        raise CheckRefused(f"the stack kept a run budget of {kept} for agent {agent_id}, not {budget_usd}")
    return stored.get("run_budget_usd")


def restore_answer_budget(driver: Driver, agent_id: str, ours: float, before: float | None) -> str:
    from scripts.eval.kinds import session_token

    path = f"/api/v1/agents/{agent_id}/execution-profile"
    token = session_token(driver)
    stored = _stored_profile(driver, path, token)
    now = stored.get("run_budget_usd")
    if now is None or abs(float(now) - ours) > 1e-9:
        return f"left at {now}, since it changed during the run"
    stored.pop("run_budget_usd")
    _put_profile(driver, path, token, stored if before is None else stored | {"run_budget_usd": before})
    return f"restored to {before}"


def set_exact_answers(driver: Driver, on: bool) -> None:
    driver.configure({"graph": {"exact_answers": on}})
    try:
        driver.admin.request("POST", "/api/graph/aggregate", json=AGGREGATE_PROBE)
        answers = True
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code != 404 or on:
            raise CheckRefused(
                f"the aggregate tool answered {exc.response.status_code} with graph.exact_answers {on}: "
                f"{exc.response.text[:300]}"
            ) from exc
        answers = False
    if answers != on:
        raise CheckRefused(
            f"graph.exact_answers is {on} but the aggregate tool {'answers' if answers else 'is hidden'}"
        )


def wide_cases(lock_path: Path, tiers: Sequence[str], case_ids: Sequence[str] = ()) -> list[Case]:
    unknown = sorted(set(tiers) - set(TIERS))
    if unknown or not tiers:
        raise CheckRefused(f"tiers must be some of {', '.join(TIERS)}, got {', '.join(tiers) or 'none'}")
    lock = load_lock(lock_path)
    rows = lock_cases(lock)
    if case_ids:
        missing = sorted(set(case_ids) - {str(r["id"]) for r in rows})
        if missing:
            raise CheckRefused(f"these cases aren't in the lock: {', '.join(missing)}")
        rows = [r for r in rows if str(r["id"]) in case_ids]
    return [
        Case(
            id=str(row["id"]),
            question=str(row["question"]),
            asker=str(row["asker"]),
            role=ROLE_PROPOSAL,
            expect=NO_EXPECTATION,
        )
        for row in rows
        if str(row["tier"]) in tiers
    ]


def run_answers(
    request: AnswerRequest,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
    log: Callable[[str], None] = lambda line: print(line, file=sys.stderr),
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if request.arm not in ARM_NAMES:
        raise CheckRefused(f"arm {request.arm!r} is not one of {', '.join(ARM_NAMES)}")
    if request.stack not in (STACK_SCRIPTED, STACK_PAID):
        raise CheckRefused(f"stack {request.stack!r} is not {STACK_SCRIPTED} or {STACK_PAID}")
    if request.runs < 1:
        raise CheckRefused("runs must be at least 1")
    if request.answer_budget_usd is not None and request.answer_budget_usd <= 0:
        raise CheckRefused("--answer-budget-usd must be above zero")
    if request.stack == STACK_PAID and request.answer_budget_usd is None:
        raise CheckRefused("a paid run needs --answer-budget-usd, the most one answer may spend before it's stopped")
    lock = load_lock(request.lock)
    verify_lock(lock)
    settings = settings_from(lock)
    cases = wide_cases(request.lock, request.tiers, request.case_ids)
    if not cases:
        raise CheckRefused(f"{lock.path.name} has no case in the tiers {', '.join(request.tiers)}")
    slots = [(case, run) for case in cases for run in range(1, request.runs + 1)]
    scripted = request.stack == STACK_SCRIPTED
    per_answer = 0.0 if scripted else answer_estimate(settings)
    worst = None if scripted or request.answer_budget_usd is None else round(request.answer_budget_usd * len(slots), 2)
    log(
        f"answer: command=`{request.command}` arm={request.arm} ({ARM_LABELS[request.arm]}) tiers={','.join(request.tiers)} cases={len(cases)} "
        f"runs={request.runs} answers={len(slots)} model={settings.answer_model} stack={request.stack} "
        f"est=${per_answer * len(slots):.2f} per_answer_limit=${request.answer_budget_usd or 0:.2f} "
        f"all_at_limit=${worst or 0:.2f} cap=${request.max_usd:.2f}"
    )
    if request.plan_only:
        return {
            "plan_only": True,
            "answers": len(slots),
            "estimate_usd": round(per_answer * len(slots), 2),
            "all_answers_at_limit_usd": worst,
        }
    with round_lock(request.out.parent, request.out.name):
        return _answer(request, lock, settings, cases, slots, per_answer, transport, sleep, log, clock)


def _answer(
    request: AnswerRequest,
    lock: Lock,
    settings: Settings,
    cases: Sequence[Case],
    slots: Sequence[tuple[Case, int]],
    per_answer: float,
    transport: httpx.BaseTransport | None,
    sleep: Callable[[float], None],
    log: Callable[[str], None],
    clock: Callable[[], float],
) -> dict[str, Any]:
    from scripts.eval.kinds import KINDS

    scripted = request.stack == STACK_SCRIPTED
    driver, tokens = connect(request.base_url, request.instance_dir, transport=transport)
    missing = sorted({c.asker for c in cases} - set(tokens))
    if missing:
        raise CheckRefused(
            f"askers not provisioned on the stack: {', '.join(missing)}; run `run_eval load-build` first"
        )
    if request.arm in GRAPH_ARMS:
        try:
            require_graph_on(driver, lock)
            built = require_built_graph(
                driver, tokens, lock, {c.asker for c in cases}, scripted=scripted or request.arm == "D"
            )
        except BuildRefused as exc:
            raise CheckRefused(str(exc)) from exc
        perfect = built.manifest.get("provider") == PROVIDER_SCRIPTED
        if (request.arm == "D") != perfect:
            raise CheckRefused(
                f"arm {request.arm} needs {'the scripted build' if request.arm == 'D' else 'a real build'}, "
                f"and {lock.path.name} pins a build from {built.manifest.get('provider')}"
            )
        exact = request.arm in EXACT_ANSWER_ARMS
        set_exact_answers(driver, exact)
        log(f"answer: graph.exact_answers is {exact} for arm {request.arm}")
    kind = KINDS[GRAPH_KIND]
    ensure_askers_group(driver, (c.asker for c in cases))
    kind.prepare(driver, eval_agent=settings.eval_agent, answer_model=settings.answer_model)
    slug = kind.baseline_slug(settings.eval_agent) if request.arm == "A" else kind.candidate_slug(settings.eval_agent)
    agent = agent_by_slug(driver, slug)
    if agent is None:
        raise CheckRefused(f"the {ARM_LABELS[request.arm]} agent {slug!r} is not on the stack")
    if not scripted and not agnes.is_model(str(agent.get("model") or ""), settings.answer_model):
        raise CheckRefused(
            f"agent {slug!r} pins {agent.get('model')!r}, the lock's answer model is {settings.answer_model}"
        )
    if request.answer_budget_usd is None:
        return _ask(request, lock, settings, slots, per_answer, driver, tokens, slug, transport, sleep, log, clock)
    before = set_answer_budget(driver, str(agent["id"]), request.answer_budget_usd)
    try:
        return _ask(request, lock, settings, slots, per_answer, driver, tokens, slug, transport, sleep, log, clock)
    finally:
        try:
            outcome = restore_answer_budget(driver, str(agent["id"]), request.answer_budget_usd, before)
        except (httpx.HTTPError, CheckRefused) as exc:
            outcome = (
                f"could not be put back ({exc}); it may still be {request.answer_budget_usd}, "
                f"so set it back to {before} by hand"
            )
        log(f"answer: {slug}'s run budget {outcome}")


def _ask(
    request: AnswerRequest,
    lock: Lock,
    settings: Settings,
    slots: Sequence[tuple[Case, int]],
    per_answer: float,
    driver: Driver,
    tokens: Mapping[str, str],
    slug: str,
    transport: httpx.BaseTransport | None,
    sleep: Callable[[float], None],
    log: Callable[[str], None],
    clock: Callable[[], float],
) -> dict[str, Any]:
    scripted = request.stack == STACK_SCRIPTED
    arm = ARM_NAMES[request.arm]
    planned = [[case_sha256(case), run] for case, run in slots]
    identity = {
        "base_url": request.base_url,
        "kind": "wide_answers",
        "arm": arm,
        "lock": lock.sha256,
        "slots": hashlib.sha256(_canonical(planned).encode()).hexdigest(),
        "stack": request.stack,
        "answer_budget_usd": request.answer_budget_usd,
    }
    if request.arm in GRAPH_ARMS:
        identity["graph_exact_answers"] = request.arm in EXACT_ANSWER_ARMS
    stack_now = baseline_fingerprint(stack_state(driver, slug, settings.answer_model))
    checkpoint = Checkpoint.open(request.out / CHECKPOINT_FILE, identity, _read_stack_start(driver), stack_now)
    stack_changed = bool(checkpoint.answers) and checkpoint.stack_fingerprint != stack_now
    if stack_changed:
        log(
            "answer: the stack's agents, memory or access changed since the first answer; read this run with that in mind"
        )
    to_ask = [(case, run) for case, run in slots if (arm, case.id, run) not in checkpoint.answers]
    if per_answer * len(to_ask) > request.max_usd and not scripted:
        log(
            f"answer: the estimate for the rest passes ${request.max_usd:.2f}, so this run may stop early and keep its answers"
        )
    estimates: dict[str, float] = dict.fromkeys(("relay", "answer", "judge", "judge2", "improve"), 0.0)
    estimates |= {"relay": per_answer, "answer": per_answer}
    budget = FixedBudget(max_usd=request.max_usd, ledger=GenerationLedger(), estimates=estimates)
    for spent_kind, usd in checkpoint.spend:
        budget.settle(spent_kind, 0.0, usd)
    budget.journal = checkpoint.charge
    meter = StackMeter(driver.admin, budget.observe_stack, *checkpoint.stack_start, trust_zero=scripted)
    meter.read()
    if checkpoint.answers:
        log(f"answer: resuming from {checkpoint.path} with {len(checkpoint.answers)} answers kept")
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
    )
    arm_run.run(slots, arm=arm, slug=slug)
    kept = [a for a in checkpoint.answers.values() if a.arm == arm]
    return {
        "checkpoint": str(checkpoint.path),
        "answers": len(kept),
        "asked_now": len(to_ask),
        "stack_changed_since_first_answer": stack_changed,
        "errors": sum(1 for a in kept if a.error),
        "cost_usd": round(budget.spent(), 4),
    }
