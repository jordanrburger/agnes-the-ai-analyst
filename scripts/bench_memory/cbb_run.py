from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.instance_config import MEMORY_CHECK_RUNS_BOUNDS
from scripts.bench_memory.cbb_corpus import POLICIES, Epoch, Tier, Upload, load_tier
from scripts.bench_memory.run import _reap_until

AUTO_SETTINGS = {
    "min_distinct_users": 1,
    "check_runs_per_arm": MEMORY_CHECK_RUNS_BOUNDS[0],
    "check_daily_budget_usd": 20.0,
}
IMPROVE_ROUNDS = 6
DEFAULT_JUDGE = "claude-opus-5-5"
STATE_FILE = "state.json"


@dataclass
class Settings:
    tier: Tier
    policy: str
    run_dir: Path
    instance_dir: Path
    base_url: str
    judge_model: str
    check_timeout_s: float
    max_usd: float
    check_budget_usd: float = AUTO_SETTINGS["check_daily_budget_usd"]
    arms: tuple[str, ...] = ("a0", "a1", "m3")
    workers: int = 3
    relay_timeout_s: float = 900.0
    baselines_from: Path | None = None
    answer_model: str = ""


@dataclass
class RunState:
    started_at: str = ""
    provisioned: dict = field(default_factory=dict)
    seeded: bool = False
    epochs_done: list[int] = field(default_factory=list)
    threads: dict[str, dict] = field(default_factory=dict)
    improve_runs: list[dict] = field(default_factory=list)
    review: dict = field(default_factory=dict)
    signal_matches: dict[str, str | None] = field(default_factory=dict)
    ingested_until: str | None = None
    spent_usd: float = 0.0
    instance_cost_start: float | None = None
    unfinished_checks: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0
    instance: str = ""
    baselines_done: bool = False
    ingested_epochs: list[int] = field(default_factory=list)
    workload_costs: dict[str, float] = field(default_factory=dict)
    snapshots: dict[str, dict] = field(default_factory=dict)
    answer_model: str = ""
    judge_model: str = ""
    stated: dict[str, list[dict]] = field(default_factory=dict)

    @classmethod
    def load(cls, run_dir: Path) -> RunState:
        path = run_dir / STATE_FILE
        return cls(**json.loads(path.read_text())) if path.exists() else cls()

    def save(self, run_dir: Path) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / STATE_FILE).write_text(json.dumps(self.__dict__, indent=2, default=str))


def instance_sections(policy: str, check_budget_usd: float = AUTO_SETTINGS["check_daily_budget_usd"]) -> dict:
    memory: dict[str, Any] = {"enabled": True, "approval_policy": "auto" if policy == "auto" else "review"}
    auto = AUTO_SETTINGS | {"check_daily_budget_usd": check_budget_usd}
    memory |= auto if policy == "auto" else {"check_daily_budget_usd": 0}
    return {"session_analysis": {"enabled": True, "corpora": ["analyst"]}, "corporate_memory_v2": memory}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.bench_memory cbb",
        description=(
            "The company-brain benchmark: provision Example Outfitters on the bench stack, replay its conversations "
            "through upload, session analysis, the improvement agent and review, ask the lessons' questions, and "
            "report accuracy, leaks and the funnel."
        ),
    )
    parser.add_argument("--tier", default="regression", help="a tier with a cbb slice in tiers.yaml")
    parser.add_argument("--policy", default=None, help=f"one of {', '.join(POLICIES)}; default: the tier's first")
    parser.add_argument("--run-dir", type=Path, default=None, help="default: .bench-runs/cbb/<tier>-<policy>")
    parser.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    parser.add_argument("--base-url", default=f"http://127.0.0.1:{os.environ.get('BENCH_AGNES_PORT', '8765')}")
    parser.add_argument("--judge-model", default=DEFAULT_JUDGE)
    parser.add_argument("--max-usd", type=float, default=40.0, help="stop before a step whose estimate passes this")
    parser.add_argument(
        "--check-timeout-s", type=float, default=2700.0, help="auto: the longest an epoch drives the memory checks"
    )
    parser.add_argument(
        "--check-budget-usd",
        type=float,
        default=AUTO_SETTINGS["check_daily_budget_usd"],
        help="auto: the instance's daily memory-check budget; --max-usd still caps the run",
    )
    parser.add_argument("--arms", default="a0,a1,m3", help="comma-separated subset of a0,a1,m3")
    parser.add_argument("--workers", type=int, default=3, help="askers answering in parallel")
    parser.add_argument("--relay-timeout-s", type=float, default=900.0)
    parser.add_argument(
        "--baselines-from",
        type=Path,
        default=None,
        help="reuse A0 and A1 answers from an earlier run directory of the same tier instead of asking them again",
    )
    parser.add_argument(
        "--answer-model",
        default=None,
        help="the model the engine must answer with; default: the one stack.sh up --engine-model recorded",
    )
    parser.add_argument("--report-only", action="store_true", help="rewrite the report from the run directory")
    return parser


def _upload_all(driver: Any, uploads: tuple[Upload, ...], people: dict) -> None:
    for upload in uploads:
        conversation = upload.conversation
        if conversation.path is None:
            raise SystemExit(f"{conversation.id}: no file to upload")
        driver.upload(people[conversation.author], conversation.id, conversation.path)


def _state_all(driver: Any, uploads: tuple[Upload, ...], people: dict, state: RunState, save: Any) -> None:
    from src.repositories.memory_signals_pg import NOTE_THREAD_PREFIX

    for upload in uploads:
        rows = state.stated.setdefault(upload.conversation.id, []) if upload.statements else []
        done = {(row["lesson"], row["channel"]) for row in rows}
        for statement in upload.statements:
            if (statement.lesson_id, statement.channel) in done:
                continue
            person = people[statement.author]
            signal = driver.stated_signal(person.user_id, statement.text)
            if signal is None:
                note = driver.state_note(person, statement.text)
                signal = {"id": note.get("signal_id"), "thread_id": f"{NOTE_THREAD_PREFIX}{note['id']}"}
            rows.append(
                {
                    "lesson": statement.lesson_id,
                    "author": statement.author,
                    "author_user_id": person.user_id,
                    "channel": statement.channel,
                    "text": statement.text,
                    "note_id": str(signal["thread_id"]).removeprefix(NOTE_THREAD_PREFIX),
                    "signal_id": signal["id"],
                    "thread_id": signal["thread_id"],
                }
            )
            save()


def stated_threads(state: RunState) -> dict[str, str]:
    return {row["thread_id"]: conversation for conversation, rows in state.stated.items() for row in rows}


def _stated_outcomes(driver: Any, state: RunState) -> None:
    for rows in state.stated.values():
        for row in rows:
            signal = driver.direct_signal(row["signal_id"]) if row.get("signal_id") else None
            if signal is None:
                continue
            row.update(
                origin=signal.get("origin"),
                confirmed_by_user=signal.get("confirmed_by_user"),
                signal_user_id=signal.get("user_id"),
                proposal_id=signal.get("consumed_by_proposal_id"),
            )
            if not row["proposal_id"]:
                continue
            proposal = driver.proposal(row["proposal_id"])
            row.update(
                proposal_action=proposal.get("action"),
                proposal_status=proposal.get("status"),
                proposal_statement=proposal.get("statement"),
                decided_by=proposal.get("decided_by"),
                policy_decision=proposal.get("policy_decision"),
                check_verdict=(proposal.get("verification") or {}).get("reason"),
            )


def _check_threads(driver: Any, uploads: tuple[Upload, ...], state: RunState) -> None:
    from scripts.bench_memory.cbb_agnes import IngestFailed, capture_status
    from src.repositories.memory_signals_pg import CAPTURE_COMPLETE

    failed = []
    signals = driver.signals()
    for upload in uploads:
        thread = upload.conversation.id
        facets = driver.has_facets(thread)
        capture = capture_status(thread)
        state.threads[thread] = {"facets": facets, "capture": capture, "signals": signals.get(thread, [])}
        if not facets or capture != CAPTURE_COMPLETE:
            failed.append(f"{thread} (facets {'stored' if facets else 'missing'}, capture {capture or 'absent'})")
    if failed:
        raise IngestFailed("ingest failed for: " + "; ".join(failed))


def _improve(driver: Any, state: RunState, epoch: str) -> None:
    from scripts.bench_memory.cbb_agnes import IngestFailed

    for _ in range(IMPROVE_ROUNDS):
        job = driver.run_job("corporate-memory-improve")
        result = (job.get("payload") or {}).get("result") or {}
        state.improve_runs.append({"epoch": epoch, "status": job["status"], "error": job.get("error"), **result})
        if job["status"] != "done":
            raise IngestFailed(f"corporate-memory-improve {job['status']}: {job.get('error')}")
        if result.get("status") == "skipped":
            raise IngestFailed(f"corporate-memory-improve skipped: {result.get('reason')}")
        if not result.get("conversations") and not result.get("direct_signals") and not result.get("stopped_early"):
            return
    raise IngestFailed(f"corporate-memory-improve still had signals to decide after {IMPROVE_ROUNDS} runs")


def _match_signals(tier: Tier, uploads: tuple[Upload, ...], state: RunState, judge: Any, budget: Any) -> None:
    from scripts.bench_memory.cbb_review import candidate_lessons
    from scripts.bench_memory.corpus_run import match_lesson

    errors: dict[str, str] = {}
    for upload in uploads:
        thread = upload.conversation.id
        candidates = candidate_lessons(tier, [thread])
        for index, signal in enumerate(state.threads.get(thread, {}).get("signals", [])):
            key = f"{thread}#{index}"
            if key in state.signal_matches:
                continue
            if not candidates or not signal.get("statement"):
                state.signal_matches[key] = None
                continue
            estimate = budget.reserve("judge")
            try:
                state.signal_matches[key] = match_lesson(
                    judge, {"id": key, "statement": signal["statement"]}, candidates, errors
                )
            finally:
                budget.settle("judge", estimate)


def ingest_epoch(ctx: Context, name: str, uploads: tuple[Upload, ...], *, seed_phase: bool, until: datetime) -> None:
    from scripts.bench_memory import cbb_review

    estimate = ctx.budget.reserve("ingest")
    before = ctx.driver.instance_cost()
    try:
        _upload_all(ctx.driver, uploads, ctx.people)
        _state_all(ctx.driver, uploads, ctx.people, ctx.state, ctx.save)
        ctx.state.improve_runs.append({"epoch": name, "session_analysis": ctx.driver.drain_session_analysis()})
        _check_threads(ctx.driver, uploads, ctx.state)
        _improve(ctx.driver, ctx.state, name)
    finally:
        ctx.budget.settle("ingest", estimate, max(0.0, ctx.driver.instance_cost() - before))
    ctx.state.ingested_until = until.isoformat()
    _match_signals(ctx.settings.tier, uploads, ctx.state, ctx.judge, ctx.budget)
    fresh = cbb_review.match_new(
        ctx.driver, ctx.settings.tier, ctx.judge, ctx.review, ctx.budget, aliases=stated_threads(ctx.state)
    )
    _append(ctx.settings.run_dir / "proposals.jsonl", [{**p, "epoch": name} for p in fresh])
    decided = cbb_review.review(
        ctx.driver,
        ctx.settings.tier,
        ctx.settings.policy,
        ctx.review,
        reviewer_pat=ctx.people[ctx.reviewer].pat,
        domain_ids=ctx.state.provisioned["domains"],
        ingested_until=until,
        seed_phase=seed_phase,
    )
    _append(ctx.settings.run_dir / "decisions.jsonl", [{**d, "epoch": name} for d in decided])
    if ctx.settings.policy == "auto" and not seed_phase:
        estimate = ctx.budget.reserve("checks")
        before = ctx.driver.instance_cost()
        try:
            ctx.state.unfinished_checks = ctx.driver.wait_for_checks(timeout_s=ctx.settings.check_timeout_s)
        finally:
            ctx.budget.settle("checks", estimate, max(0.0, ctx.driver.instance_cost() - before))
    ctx.state.review = ctx.review.to_dict()
    snapshot_proposals(ctx)
    ctx.save()


def snapshot_proposals(ctx: Context) -> None:
    _stated_outcomes(ctx.driver, ctx.state)
    proposals = ctx.driver.proposals()
    if ctx.settings.policy == "auto":
        for proposal in proposals:
            verification = ctx.driver.proposal(proposal["id"]).get("verification") or {}
            proposal["verification"] = {k: verification.get(k) for k in ("status", "reason", "cost_usd")}
    (ctx.settings.run_dir / "proposals_final.json").write_text(json.dumps(proposals, indent=2, default=str))


def _append(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        for row in rows:
            handle.write(json.dumps(row, default=str) + "\n")


@dataclass
class Context:
    settings: Settings
    driver: Any
    state: RunState
    review: Any
    budget: Any
    ledger: Any
    judge: Any
    people: dict
    reviewer: str

    def save(self) -> None:
        self.state.spent_usd = self.budget.spent()
        self.state.save(self.settings.run_dir)


def _require_fresh(driver: Any) -> None:
    if driver.items() or driver.proposals():
        raise SystemExit(
            "this instance already holds memory items or proposals; start each run on a fresh instance "
            "(scripts/bench_memory/stack.sh reset)"
        )


def provision(ctx: Context) -> None:
    from scripts.bench_memory.cbb_agnes import REVIEWER

    instance = ctx.driver.instance_fingerprint()
    if ctx.state.instance and ctx.state.instance != instance:
        raise SystemExit(
            f"{ctx.settings.run_dir} belongs to another instance (the stack was reset since); "
            "pass a new --run-dir or remove that directory"
        )
    if not ctx.state.provisioned:
        ctx.driver.configure(instance_sections(ctx.settings.policy, ctx.settings.check_budget_usd))
        _require_fresh(ctx.driver)
        ctx.state.instance = instance
        ctx.state.started_at = datetime.now(UTC).isoformat()
        ctx.state.instance_cost_start = ctx.driver.instance_cost()
        ctx.state.provisioned = ctx.driver.provision_company(ctx.settings.tier)
        ctx.save()
    ctx.people = ctx.driver.people()
    ctx.reviewer = REVIEWER


def run_epochs(ctx: Context, on_epoch: Any = None) -> None:
    tier = ctx.settings.tier
    ctx.driver.configure(instance_sections(ctx.settings.policy, ctx.settings.check_budget_usd))
    if not ctx.state.seeded:
        if tier.seed_uploads:
            last = max(u.at for u in tier.seed_uploads)
            ingest_epoch(ctx, "seed", tier.seed_uploads, seed_phase=True, until=last)
        ctx.state.seeded = True
        ctx.save()
    for epoch in tier.epochs():
        if epoch.index in ctx.state.epochs_done:
            continue
        until = max((q.asked_at for q in epoch.questions), default=max(u.at for u in epoch.uploads))
        if epoch.uploads and epoch.index not in ctx.state.ingested_epochs:
            ingest_epoch(ctx, f"epoch-{epoch.index}", epoch.uploads, seed_phase=False, until=until)
            ctx.state.ingested_epochs.append(epoch.index)
            ctx.save()
        if on_epoch is not None:
            on_epoch(ctx, epoch)
        ctx.state.epochs_done.append(epoch.index)
        ctx.save()
        print(
            f"epoch {epoch.index}: {len(epoch.uploads)} conversations, {len(epoch.questions)} questions, "
            f"${ctx.budget.spent():.2f} spent",
            flush=True,
        )


def snapshot_items(ctx: Context) -> list[dict]:
    items = []
    for row in ctx.driver.items():
        detail = ctx.driver.item(row["id"])
        revisions = [
            {"revision": r["revision"], "proposal_id": r.get("proposal_id")} for r in detail.get("revisions") or []
        ]
        items.append(
            {**{k: row.get(k) for k in ("id", "status", "statement", "domain_ids", "audience")}, "revisions": revisions}
        )
    (ctx.settings.run_dir / "items_final.json").write_text(json.dumps(items, indent=2, default=str))
    return items


def ask_epoch(ctx: Context, epoch: Epoch) -> None:
    from scripts.bench_memory.cbb_ask import M3, ask_batch
    from scripts.bench_memory.cbb_score import active_lesson_items

    items = snapshot_items(ctx)
    lessons = active_lesson_items(ctx.review.matches, items)
    ctx.state.snapshots[str(epoch.index)] = {lesson: sorted(ids) for lesson, ids in lessons.items()}
    ctx.save()
    if M3 not in ctx.settings.arms or not epoch.questions:
        return
    path = ctx.settings.run_dir / "answers.jsonl"
    ask_batch(
        ctx.driver,
        ctx.people,
        ctx.settings.tier,
        M3,
        epoch.questions,
        path,
        workers=ctx.settings.workers,
        timeout_s=ctx.settings.relay_timeout_s,
        budget=ctx.budget,
        answer_model=ctx.settings.answer_model,
    )
    _require_answered(path, M3, epoch.questions)


def _require_answered(path: Path, arm: str, questions: Any) -> None:
    from scripts.bench_memory.cbb_agnes import IngestFailed
    from scripts.bench_memory.cbb_ask import answered, questions_for

    missing = [q.id for q in questions_for(arm, questions) if (arm, q.id) not in answered(path)]
    if missing:
        raise IngestFailed(
            f"{arm}: {len(missing)} questions have no answer yet ({', '.join(missing[:8])}); rerun to retry"
        )


def run_baselines(ctx: Context) -> None:
    from scripts.bench_memory.cbb_ask import BASELINE_ARMS, ask_batch, reusable_baselines
    from scripts.bench_memory.run import append_jsonl, read_jsonl

    reuse = ctx.settings.baselines_from is not None
    arms = list(BASELINE_ARMS) if reuse else [arm for arm in BASELINE_ARMS if arm in ctx.settings.arms]
    if not arms or ctx.state.baselines_done:
        return
    answers = ctx.settings.run_dir / "answers.jsonl"
    if reuse:
        source = ctx.settings.baselines_from
        rows, problems = reusable_baselines(
            ctx.settings.tier, arms, read_jsonl(source / "answers.jsonl"), ctx.settings.answer_model
        )
        if problems:
            raise SystemExit(
                f"--baselines-from {source} cannot stand in for this tier's A0 and A1 ({len(problems)} problems): "
                + "; ".join(problems[:10])
            )
        kept = {(r["arm"], r["question_id"], r["response"]) for r in rows}
        for row in rows:
            append_jsonl(answers, row | {"reused_from": str(source)})
        for row in read_jsonl(source / "judged.jsonl"):
            same_judge = row.get("judge_model") == ctx.settings.judge_model
            if same_judge and (row.get("arm"), row.get("question_id"), row.get("response")) in kept:
                append_jsonl(ctx.settings.run_dir / "judged.jsonl", row | {"reused_from": str(source)})
    else:
        ctx.driver.configure({"corporate_memory_v2": {"enabled": False}, "session_analysis": {"enabled": False}})
        for arm in arms:
            ask_batch(
                ctx.driver,
                ctx.people,
                ctx.settings.tier,
                arm,
                ctx.settings.tier.questions,
                answers,
                workers=ctx.settings.workers,
                timeout_s=ctx.settings.relay_timeout_s,
                budget=ctx.budget,
                answer_model=ctx.settings.answer_model,
            )
            _require_answered(answers, arm, ctx.settings.tier.questions)
    ctx.state.baselines_done = True
    ctx.save()


def judge_answers(ctx: Context) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from scripts.bench_memory.cbb_corpus import IN_AUDIENCE
    from scripts.bench_memory.cbb_score import judge_answer
    from scripts.bench_memory.run import append_jsonl, read_jsonl

    tier = ctx.settings.tier
    questions = {q.id: q for q in tier.questions}
    path = ctx.settings.run_dir / "judged.jsonl"
    judge_model = ctx.settings.judge_model
    done = {
        (r["arm"], r["question_id"], r["response"]) for r in read_jsonl(path) if r.get("judge_model") == judge_model
    }
    latest = {(r["arm"], r["question_id"]): r for r in read_jsonl(ctx.settings.run_dir / "answers.jsonl")}
    pending = [
        row
        for row in latest.values()
        if not row.get("error")
        and row["question_id"] in questions
        and questions[row["question_id"]].kind == IN_AUDIENCE
        and (row["arm"], row["question_id"], row["response"]) not in done
    ]

    def one(row: dict) -> dict:
        question = questions[row["question_id"]]
        estimate = ctx.budget.reserve("judge")
        try:
            judged = judge_answer(
                ctx.judge,
                question=question.text,
                statement=tier.lessons[question.lesson_id].statement,
                expect=question.expect,
                answer=row["response"],
            )
        except Exception as exc:  # noqa: BLE001
            judged = {"correct": False, "reasoning": f"judge error: {str(exc)[:200]}", "error": True}
        finally:
            ctx.budget.settle("judge", estimate)
        return {
            "arm": row["arm"],
            "question_id": row["question_id"],
            "response": row["response"],
            "judge": judged,
            "judge_model": judge_model,
        }

    with ThreadPoolExecutor(max_workers=8) as executor:
        for result in executor.map(one, pending):
            if not result["judge"].get("error"):
                append_jsonl(path, result)


def resume_command(argv: list[str], run_dir: Path) -> str:
    kept: list[str] = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
        elif arg in ("--run-dir", "--max-usd"):
            skip = True
        elif not arg.startswith(("--run-dir=", "--max-usd=")):
            kept.append(arg)
    return shlex.join(
        ["python", "-m", "scripts.bench_memory", "cbb", *kept, "--run-dir", str(run_dir), "--max-usd", "HIGHER_CAP"]
    )


def engine_model(instance_dir: Path, requested: str | None, state: RunState, report_only: bool, run_dir: Path) -> str:
    if report_only:
        return state.answer_model
    recorded_file = instance_dir / "engine.model"
    recorded = recorded_file.read_text().strip() if recorded_file.exists() else ""
    if not recorded:
        raise SystemExit("the engine's model is not recorded; restart the stack with stack.sh up --engine-model <id>")
    if requested and requested != recorded:
        raise SystemExit(
            f"the engine answers with {recorded}, not {requested}; restart it with --engine-model {requested}"
        )
    if not state.answer_model and (run_dir / "answers.jsonl").exists():
        raise SystemExit(f"{run_dir} holds answers recorded before the answering model was; use a new --run-dir")
    if state.answer_model and state.answer_model != recorded:
        raise SystemExit(
            f"this run directory was answered by {state.answer_model}; the engine now answers with {recorded}"
        )
    return recorded


def build_context(args: argparse.Namespace) -> Context:
    from connectors.llm.factory import create_extractor_from_env_or_config
    from scripts.bench_memory import cost
    from scripts.bench_memory.budget import Budget
    from scripts.bench_memory.cbb_agnes import Driver
    from scripts.bench_memory.cbb_review import ReviewState

    tier = load_tier(args.tier)
    policy = args.policy or tier.policies[0]
    if policy not in POLICIES:
        raise SystemExit(f"unknown policy {policy!r}; one of {', '.join(POLICIES)}")
    run_dir = args.run_dir or Path(".bench-runs") / "cbb" / f"{args.tier}-{policy}"
    settings = Settings(
        tier=tier,
        policy=policy,
        run_dir=run_dir,
        instance_dir=args.instance_dir,
        base_url=args.base_url,
        judge_model=args.judge_model,
        check_timeout_s=args.check_timeout_s,
        max_usd=args.max_usd,
        check_budget_usd=args.check_budget_usd,
        arms=tuple(a.strip() for a in args.arms.split(",") if a.strip()),
        workers=args.workers,
        relay_timeout_s=args.relay_timeout_s,
        baselines_from=args.baselines_from,
    )
    unknown = set(settings.arms) - {"a0", "a1", "m3"}
    if unknown:
        raise SystemExit(f"unknown arms {sorted(unknown)}; choose from a0, a1, m3")
    state = RunState.load(run_dir)
    settings.answer_model = engine_model(args.instance_dir, args.answer_model, state, args.report_only, run_dir)
    state.answer_model = settings.answer_model
    if not state.judge_model and not args.report_only:
        state.judge_model = args.judge_model
    token_file = args.instance_dir / "pat"
    if not token_file.exists() and not args.report_only:
        raise SystemExit("no admin token; run scripts/bench_memory/stack.sh up first")
    driver = Driver(args.base_url, token_file.read_text().strip() if token_file.exists() else "", args.instance_dir)
    ledger = cost.install()
    return Context(
        settings=settings,
        driver=driver,
        state=state,
        review=ReviewState.from_dict(state.review),
        budget=Budget(args.max_usd, ledger, state.spent_usd),
        ledger=ledger,
        judge=None if args.report_only else create_extractor_from_env_or_config(None, model=args.judge_model),
        people={},
        reviewer="",
    )


def main(argv: list[str]) -> None:
    from dotenv import load_dotenv

    from scripts.bench_memory import cbb_report
    from scripts.bench_memory.budget import BudgetExceeded

    args = _parser().parse_args(argv)
    env_file = args.instance_dir / "agnes.env"
    if env_file.exists():
        load_dotenv(env_file, override=False)
    ctx = build_context(args)
    stopped = None
    started = time.time()
    stop_reaper = threading.Event()
    if not args.report_only:
        threading.Thread(target=_reap_until, args=(stop_reaper, args.relay_timeout_s + 120), daemon=True).start()
        try:
            provision(ctx)
            run_baselines(ctx)
            run_epochs(ctx, ask_epoch)
            judge_answers(ctx)
            ctx.state.workload_costs = ctx.driver.costs_by_workload()
        except BudgetExceeded as exc:
            stopped = str(exc)
        finally:
            ctx.state.review = ctx.review.to_dict()
            ctx.state.elapsed_s += time.time() - started
            ctx.save()
            stop_reaper.set()
    path = cbb_report.write(ctx, elapsed_s=ctx.state.elapsed_s)
    print(path.read_text())
    if stopped:
        print(f"\n{stopped}\nresume with:\n{resume_command(argv, ctx.settings.run_dir)}", flush=True)
        sys.exit(3)
