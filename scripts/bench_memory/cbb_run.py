from __future__ import annotations

import argparse
import json
import shlex
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from scripts.bench_memory.cbb_corpus import POLICIES, Tier, Upload, load_tier

AUTO_SETTINGS = {"min_distinct_users": 1, "check_runs_per_arm": 1, "check_daily_budget_usd": 25.0}
IMPROVE_ROUNDS = 6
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

    @classmethod
    def load(cls, run_dir: Path) -> RunState:
        path = run_dir / STATE_FILE
        return cls(**json.loads(path.read_text())) if path.exists() else cls()

    def save(self, run_dir: Path) -> None:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / STATE_FILE).write_text(json.dumps(self.__dict__, indent=2, default=str))


def instance_sections(policy: str) -> dict[str, dict[str, Any]]:
    memory: dict[str, Any] = {"enabled": True, "approval_policy": "auto" if policy == "auto" else "review"}
    memory |= AUTO_SETTINGS if policy == "auto" else {"check_daily_budget_usd": 0}
    return {"session_analysis": {"enabled": True, "corpora": ["analyst"]}, "corporate_memory_v2": memory}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.bench_memory cbb",
        description=(
            "The company-brain benchmark: provision Example Outfitters on the bench stack, replay its conversations "
            "through upload, session analysis, the improvement agent and review, and report the funnel."
        ),
    )
    parser.add_argument("--tier", default="regression", help="a tier with a cbb slice in tiers.yaml")
    parser.add_argument("--policy", default=None, help=f"one of {', '.join(POLICIES)}; default: the tier's first")
    parser.add_argument("--run-dir", type=Path, default=None, help="default: .bench-runs/cbb/<tier>-<policy>")
    parser.add_argument("--instance-dir", type=Path, default=Path(".bench-runs/instance"))
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument("--judge-model", default="claude-opus-5-5")
    parser.add_argument("--max-usd", type=float, default=40.0, help="stop before a step whose estimate passes this")
    parser.add_argument("--check-timeout-s", type=float, default=1800.0, help="auto: how long to wait for checks")
    parser.add_argument("--report-only", action="store_true", help="rewrite the report from the run directory")
    return parser


def _upload_all(driver: Any, uploads: tuple[Upload, ...], people: dict) -> None:
    for upload in uploads:
        conversation = upload.conversation
        if conversation.path is None:
            raise SystemExit(f"{conversation.id}: no file to upload")
        driver.upload(people[conversation.author], conversation.id, conversation.path)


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
        ctx.state.improve_runs.append({"epoch": name, "session_analysis": ctx.driver.drain_session_analysis()})
        _check_threads(ctx.driver, uploads, ctx.state)
        _improve(ctx.driver, ctx.state, name)
    finally:
        ctx.budget.settle("ingest", estimate, max(0.0, ctx.driver.instance_cost() - before))
    ctx.state.ingested_until = until.isoformat()
    _match_signals(ctx.settings.tier, uploads, ctx.state, ctx.judge, ctx.budget)
    fresh = cbb_review.match_new(ctx.driver, ctx.settings.tier, ctx.judge, ctx.review, ctx.budget)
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
    (ctx.settings.run_dir / "proposals_final.json").write_text(
        json.dumps(ctx.driver.proposals(), indent=2, default=str)
    )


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
    if not ctx.state.seeded:
        ctx.driver.configure(instance_sections(ctx.settings.policy))
        if tier.seed_uploads:
            last = max(u.at for u in tier.seed_uploads)
            ingest_epoch(ctx, "seed", tier.seed_uploads, seed_phase=True, until=last)
        ctx.state.seeded = True
        ctx.save()
    for epoch in tier.epochs():
        if epoch.index in ctx.state.epochs_done:
            continue
        until = max((q.asked_at for q in epoch.questions), default=max(u.at for u in epoch.uploads))
        if epoch.uploads:
            ingest_epoch(ctx, f"epoch-{epoch.index}", epoch.uploads, seed_phase=False, until=until)
        if on_epoch is not None:
            on_epoch(ctx, epoch)
        ctx.state.epochs_done.append(epoch.index)
        ctx.save()
        print(
            f"epoch {epoch.index}: {len(epoch.uploads)} conversations, {len(epoch.questions)} questions, "
            f"${ctx.budget.spent():.2f} spent",
            flush=True,
        )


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
    )
    state = RunState.load(run_dir)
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
    if not args.report_only:
        try:
            provision(ctx)
            run_epochs(ctx)
        except BudgetExceeded as exc:
            stopped = str(exc)
        finally:
            ctx.state.review = ctx.review.to_dict()
            ctx.state.elapsed_s += time.time() - started
            ctx.save()
    path = cbb_report.write(ctx, elapsed_s=ctx.state.elapsed_s)
    print(path.read_text())
    if stopped:
        print(f"\n{stopped}\nresume with:\n{resume_command(argv, ctx.settings.run_dir)}", flush=True)
        sys.exit(3)
