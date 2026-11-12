from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import argparse
import json
import logging
import os
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from scripts.bench_memory.corpus import CORPUS_ROOT, Corpus, load_corpus
from scripts.bench_memory.corpus_score import ObservedProposal, Report, score

logger = logging.getLogger("bench_memory.corpus")

REPO_ROOT = Path(__file__).resolve().parents[2]
SAFE_DB_SUFFIX = "_bench"
SAFE_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
MARKER_TABLE = "corpus_bench_marker"
JUDGE_PURPOSE = "corpus_judge"
JUDGE_MAX_TOKENS = 1024
FACET_PURPOSE = "session_facets"
IMPROVEMENT_ROUNDS = 6
IMPROVEMENT_DEADLINE_S = 600.0
JUDGE_SYSTEM = (
    "You compare one proposed statement of organisational knowledge with candidate lessons. "
    "Answer with the id of the single lesson the statement states: rewording is fine, a narrower or wider fact "
    "that keeps the lesson's meaning is fine, a different fact is not. Answer none when no lesson matches."
)
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {"lesson": {"type": "string"}},
    "required": ["lesson"],
    "additionalProperties": False,
}


class UnsafeDatabase(SystemExit):
    pass


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.bench_memory corpus",
        description=(
            "Run the labelled corpus through the real signal pass and improvement agent against a throwaway local "
            "Postgres database, and report spec criterion 2 (precision, recall, person-naming, contradictions, "
            "one proposal per lesson) and the cost per conversation."
        ),
    )
    parser.add_argument(
        "--database-url", default=None, help="a local database whose name ends in _bench; required unless --rescore"
    )
    parser.add_argument("--model", default="claude-haiku-5-5", help="model for the signal pass and the agent")
    parser.add_argument("--facets-model", default=None, help="model for facet extraction; default: --model")
    parser.add_argument("--judge-model", default="claude-opus-5-5", help="model that matches proposals to lessons")
    parser.add_argument("--max-usd", type=float, default=15.0, help="stop before the next conversation past this")
    parser.add_argument("--run-dir", type=Path, default=None, help="default: .bench-runs/corpus/<UTC time>")
    parser.add_argument("--limit", type=int, default=None, help="only the first N conversations, for a smoke run")
    parser.add_argument("--corpus-root", type=Path, default=CORPUS_ROOT)
    parser.add_argument(
        "--rescore",
        type=Path,
        default=None,
        help="score an earlier run directory again, applying its matches-override.json, without calling any model",
    )
    return parser


def safe_database_url(raw: str) -> str:
    from sqlalchemy.engine import make_url

    url = make_url(raw)
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    if not url.drivername.startswith("postgresql") or url.host not in SAFE_HOSTS:
        raise UnsafeDatabase(f"refusing host {url.host!r}: the corpus harness runs only on a local Postgres database")
    if not (url.database or "").endswith(SAFE_DB_SUFFIX):
        raise UnsafeDatabase(f"refusing database {url.database!r}: its name must end in {SAFE_DB_SUFFIX}")
    return url.render_as_string(hide_password=False)


def _refuse_unsafe(engine: Any) -> None:
    import sqlalchemy as sa

    url = engine.url
    safe_database_url(url.render_as_string(hide_password=False))
    tables = set(sa.inspect(engine).get_table_names(schema="public"))
    if tables and MARKER_TABLE not in tables:
        raise UnsafeDatabase(
            f"refusing {url.database}: it holds tables but no {MARKER_TABLE}, so this harness did not create it"
        )


def _isolate_config(run_dir: Path, database_url: str) -> None:
    config_dir = run_dir / "config"
    state_dir = run_dir / "data" / "state"
    config_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "instance.yaml").write_text(yaml.safe_dump({"instance": {"name": "Corpus bench"}}), encoding="utf-8")
    overlay = {
        "session_analysis": {"enabled": True},
        "corporate_memory_v2": {"enabled": True, "approval_policy": "review", "check_daily_budget_usd": 0},
    }
    (state_dir / "instance.yaml").write_text(yaml.safe_dump(overlay), encoding="utf-8")
    os.environ["CONFIG_DIR"] = str(config_dir)
    os.environ["DATA_DIR"] = str(run_dir / "data")
    os.environ["STATE_DIR"] = str(state_dir)
    os.environ["DATABASE_URL"] = database_url
    os.environ.pop("AGNES_DB_URL", None)


def _reset_schema(database_url: str) -> None:
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config

    engine = sa.create_engine(database_url)
    try:
        _refuse_unsafe(engine)
        with engine.begin() as conn:
            conn.execute(sa.text("DROP SCHEMA IF EXISTS public CASCADE"))
            conn.execute(sa.text("CREATE SCHEMA public"))
        cfg = Config(str(REPO_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
        cfg.attributes["sqlalchemy.url"] = database_url
        cfg.attributes["configure_logger"] = False
        command.upgrade(cfg, "heads")
        with engine.begin() as conn:
            conn.execute(sa.text(f"CREATE TABLE {MARKER_TABLE} (created_at timestamptz NOT NULL DEFAULT now())"))
            conn.execute(sa.text(f"INSERT INTO {MARKER_TABLE} DEFAULT VALUES"))
    finally:
        engine.dispose()


def _user_id(email: str) -> str:
    return "corpus-" + email.split("@")[0]


def _semantic_document(corpus: Corpus) -> dict:
    company = corpus.company
    glossary = [{"term": g["term"], "definition": g.get("text") or ""} for g in company.glossary if g.get("term")]
    model = {
        "name": "outfitters",
        "datasets": [{"name": name, "source": name, "fields": []} for name in company.modeled_datasets],
        "metrics": [{"name": metric.rsplit("/", 1)[-1]} for metric in company.modeled_metrics],
        "custom_extensions": [{"vendor_name": "AGNES", "data": json.dumps({"glossary": glossary})}],
    }
    return {"version": "0.2.0.dev0", "semantic_model": [model]}


def _seed_semantic_model(corpus: Corpus) -> None:
    from src.repositories import semantic_model_repo

    if not corpus.company.modeled_datasets and not corpus.company.modeled_metrics:
        return
    document = _semantic_document(corpus)
    semantic_model_repo().upsert(
        id="corpus/outfitters",
        slug="outfitters",
        name="Example Outfitters",
        description="corpus semantic model",
        document=yaml.safe_dump(document),
        document_json=document,
        spec_version=document["version"],
        content_hash="corpus",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=[],
        validated_at=datetime.now(UTC),
    )


def _share_domains(corpus: Corpus, domain_ids: dict[str, str]) -> None:
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.grant_scopes import EVERYONE
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    groups = user_groups_repo()
    grants = resource_grants_repo()
    everyone = groups.ensure_system(SYSTEM_EVERYONE_GROUP, "Every account")
    grants.ensure_grant(everyone["id"], "memory_domain", domain_ids["company"], scope=EVERYONE)
    group_ids = {g["name"]: groups.ensure(g["name"], created_by="corpus")["id"] for g in corpus.company.groups}
    for name, group_id in group_ids.items():
        if name.lower() in domain_ids:
            grants.ensure_grant(group_id, "memory_domain", domain_ids[name.lower()])
    for user in corpus.company.users:
        user_id = _user_id(user["email"])
        users_repo().create(id=user_id, email=user["email"], name=user["name"])
        for group in user.get("groups") or []:
            user_group_members_repo().add_member(user_id, group_ids[group], source="admin", added_by="corpus")


def _seed(corpus: Corpus, descriptions: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    from src.repositories import memory_domains_repo, memory_items_repo
    from src.repositories.memory_items_pg import new_item_id

    domains = memory_domains_repo()
    domain_ids = {
        slug: domains.create(
            name=slug.capitalize(),
            slug=slug,
            description=descriptions.get(slug) or f"{slug} knowledge",
            icon=None,
            color=None,
            created_by="corpus",
        )
        for slug in corpus.company.domains
    }
    _share_domains(corpus, domain_ids)
    seeded: dict[str, str] = {}
    for lesson_id in sorted({s for label in corpus.labels.values() for s in label.seed_items}):
        lesson = corpus.lessons[lesson_id]
        item = memory_items_repo().create_item(
            item_id=new_item_id(),
            title=lesson_id.replace("-", " ").capitalize(),
            statement=lesson.statement,
            entities=[],
            scope="all",
            domain_ids=[domain_ids.get(lesson.audience, domain_ids["company"])],
            provenance="corpus_seed",
            proposal_id=None,
            created_by="corpus",
        )
        seeded[item["id"]] = lesson_id
    _seed_semantic_model(corpus)
    return domain_ids, seeded


class _Spend:
    def __init__(self, ledger: Any, max_usd: float) -> None:
        self.ledger = ledger
        self.max_usd = max_usd

    def exhausted(self) -> bool:
        return self.ledger.total_usd >= self.max_usd


def _capture(
    corpus: Corpus,
    facets_extractor: Any,
    facets_model: str,
    extractor: Any,
    model: str,
    spend: _Spend,
    limit: int | None,
) -> dict[str, dict]:
    from services.session_processors.facets import record_from_turns
    from src.corporate_memory.capture import capture_memory_signals
    from src.session_analysis.extract import FacetExtractionError, extract_facets

    ordered = sorted(corpus.conversations.values(), key=lambda c: c.turns[0].get("timestamp") or "")
    if limit is not None:
        ordered = ordered[:limit]
    captured: dict[str, dict] = {}
    for conversation in ordered:
        if spend.exhausted():
            logger.warning("stopping capture at %s: spend cap reached", conversation.id)
            break
        record = record_from_turns(conversation.turns, thread_id=conversation.id, user_id=_user_id(conversation.author))
        try:
            facets = extract_facets(record, facets_extractor, model=facets_model, knowledge_signals=True)
        except FacetExtractionError as exc:
            captured[conversation.id] = {"error": str(exc), "refs": [], "status": "facet_error"}
            continue
        status = capture_memory_signals(facets, extractor, model=model)
        captured[conversation.id] = {
            "status": str(status),
            "refs": [{"kind": r.kind, "subject": r.subject} for r in facets.knowledge_signals],
        }
        logger.info("captured %s: %s, %d refs", conversation.id, status, len(facets.knowledge_signals))
    return captured


def _improve(extractor: Any, spend: _Spend) -> tuple[list[dict], bool]:
    from src.corporate_memory.improvement_agent import run_improvement

    runs: list[dict] = []
    for _ in range(IMPROVEMENT_ROUNDS):
        if spend.exhausted():
            return runs, True
        stats = run_improvement(extractor, deadline=time.monotonic() + IMPROVEMENT_DEADLINE_S, max_signals=1000)
        runs.append(stats)
        if not stats.get("signals") and not stats.get("direct_signals"):
            break
    return runs, False


def _signals_by_conversation() -> dict[str, list[dict]]:
    from src.repositories import memory_signals_repo

    rows = memory_signals_repo().list_signals(limit=10_000, reader=MemoryReader.organisation())
    out: dict[str, list[dict]] = {}
    for row in rows:
        out.setdefault(row["thread_id"], []).append(
            {
                "kind": row["signal_kind"],
                "subject": row["subject"],
                "statement": row["statement"],
                "entities": list(row.get("entities") or []),
            }
        )
    return out


def _proposals(seeded: dict[str, str], conversation_ids: set[str]) -> list[dict]:
    from src.repositories import improvement_proposals_repo

    repo = improvement_proposals_repo()
    rows = [*repo.list(target_kind="memory", limit=None, reader=MemoryReader.organisation()), *repo.list(target_kind="semantic_model", limit=None, reader=MemoryReader.organisation())]
    out = []
    for row in rows:
        full = repo.get(row["id"], reader=MemoryReader.organisation()) or row
        payload = full.get("payload") or {}
        threads = sorted(
            {e.get("thread_id") for e in full.get("evidence") or [] if e.get("thread_id") in conversation_ids}
        )
        out.append(
            {
                "id": full["id"],
                "target_kind": full["target_kind"],
                "action": "semantic_model" if full["target_kind"] == "semantic_model" else full["action"],
                "status": full["status"],
                "title": str(payload.get("title") or full.get("subject") or ""),
                "statement": str(payload.get("statement") or payload.get("new_text") or ""),
                "target_lesson": seeded.get(full.get("target_id") or ""),
                "conversation_ids": threads,
                "support_distinct_users": full.get("support_distinct_users"),
            }
        )
    return sorted(out, key=lambda p: p["id"])


def _candidates(corpus: Corpus, proposal: dict) -> dict[str, str]:
    candidates: dict[str, str] = {}
    for conversation_id in proposal["conversation_ids"]:
        label = corpus.labels.get(conversation_id)
        if label is None:
            continue
        for lesson_id in [e.lesson for e in label.expected if e.lesson] + list(label.seed_items):
            candidates[lesson_id] = corpus.lessons[lesson_id].statement
    return candidates


def match_lesson(judge: Any, proposal: dict, candidates: dict[str, str], errors: dict[str, str]) -> str | None:
    from connectors.llm.exceptions import LLMError
    from src.observability.llm_context import llm_context

    if not candidates or not proposal["statement"]:
        return None
    lessons = "\n".join(f"- {lesson_id}: {text}" for lesson_id, text in sorted(candidates.items()))
    prompt = f"PROPOSED STATEMENT:\n{proposal['statement']}\n\nCANDIDATE LESSONS:\n{lessons}\n"
    try:
        with llm_context(workload="bench", purpose=JUDGE_PURPOSE, subject_id=proposal["id"]):
            reply = judge.extract_json(
                prompt=prompt,
                max_tokens=JUDGE_MAX_TOKENS,
                json_schema=JUDGE_SCHEMA,
                schema_name="corpus_match",
                system=JUDGE_SYSTEM,
            )
    except LLMError as exc:
        errors[proposal["id"]] = f"{type(exc).__name__}: {exc}"
        logger.warning("judge failed for %s: %s", proposal["id"], exc)
        return None
    lesson = str((reply or {}).get("lesson") or "").strip()
    return lesson if lesson in candidates else None


def _observed(proposals: list[dict]) -> list[ObservedProposal]:
    return [
        ObservedProposal(
            id=p["id"],
            action=p["action"],
            statement=p["statement"],
            title=p["title"],
            target_lesson=p["target_lesson"],
            conversation_ids=tuple(p["conversation_ids"]),
        )
        for p in proposals
    ]


def _signal_diagnostics(corpus: Corpus, signals: dict[str, list[dict]], analysed: set[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for conversation_id in sorted(analysed):
        expected = Counter(e.kind for e in corpus.labels[conversation_id].expected)
        observed = Counter(s["kind"] for s in signals.get(conversation_id, []))
        for kind in set(expected) | set(observed):
            row = out.setdefault(kind, {"expected": 0, "observed": 0, "matched": 0})
            row["expected"] += expected[kind]
            row["observed"] += observed[kind]
            row["matched"] += min(expected[kind], observed[kind])
    return dict(sorted(out.items()))


def _costs(ledger_snapshot: dict[str, dict], conversations: int) -> dict[str, Any]:
    memory = sum(
        row["cost_usd"] for purpose, row in ledger_snapshot.items() if purpose not in (FACET_PURPOSE, JUDGE_PURPOSE)
    )
    facets = ledger_snapshot.get(FACET_PURPOSE, {}).get("cost_usd", 0.0)
    judge = ledger_snapshot.get(JUDGE_PURPOSE, {}).get("cost_usd", 0.0)
    return {
        "by_purpose": ledger_snapshot,
        "memory_usd": memory,
        "facets_usd": facets,
        "judge_usd": judge,
        "memory_per_conversation": memory / conversations if conversations else None,
        "facets_per_conversation": facets / conversations if conversations else None,
    }


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _verdict(report: Report) -> str:
    if report.incomplete_reasons:
        return "incomplete, not a criterion 2 result: " + "; ".join(report.incomplete_reasons)
    return "meets criterion 2" if report.passes() else "misses criterion 2"


def _held_source_gaps(meta: dict) -> int:
    return sum(int((run or {}).get("held_source_gaps") or 0) for run in meta.get("improvement_runs") or [])


def _markdown(report: Report, costs: dict, diagnostics: dict, meta: dict) -> str:
    lines = [
        "# Labelled corpus run",
        "",
        f"- Run: {meta['started_at']}, model `{meta['model']}`, facets `{meta.get('facets_model', meta['model'])}`, "
        f"judge `{meta['judge_model']}`",
        f"- Conversations analysed: {meta['analysed']} of {meta['total']}; proposals: {report.proposals}",
        f"- **Result: {_verdict(report)}**",
        f"- Judge failures (scored as unmatched; fix with matches-override.json): {len(meta.get('judge_errors') or {})}",
        f"- Source gaps held for the semantic layer (not proposals, so not scored): {_held_source_gaps(meta)}",
        "",
        "| Measure | Value | Target |",
        "|---|---|---|",
        f"| Proposal precision | {_fmt(report.precision)} | ≥ 0.80 |",
        f"| Recall, taught and corrected | {_fmt(report.recall_taught_corrected)} | ≥ 0.70 |",
        f"| Proposals naming a person | {len(report.person_violations)} | 0 |",
        f"| Contradictions not resolved as conflicts | {len(report.contradiction_failures)} | 0 |",
        f"| Multi-lesson conversations without one proposal per lesson | {len(report.multi_lesson_failures)} | 0 |",
        f"| Memory LLM cost per conversation (USD) | {_fmt(costs['memory_per_conversation'])} | reported |",
        f"| Facet extraction cost per conversation (USD) | {_fmt(costs['facets_per_conversation'])} | reported |",
        "",
        "## Failures",
        "",
        f"- Missed lessons: {', '.join(report.missed_lessons) or 'none'}",
        f"- Person-naming proposals: {', '.join(report.person_violations) or 'none'}",
        f"- Contradiction failures: {', '.join(report.contradiction_failures) or 'none'}",
        f"- Multi-lesson failures: {', '.join(report.multi_lesson_failures) or 'none'}",
        "",
        "## Per case",
        "",
        "| Case | Conversations | With proposals | Proposals |",
        "|---|---|---|---|",
        *[
            f"| {case} | {r['conversations']} | {r['with_proposals']} | {r['proposals']} |"
            for case, r in report.per_case.items()
        ],
        "",
        "## Signals per kind (diagnostic, not a criterion-2 score)",
        "",
        "| Kind | Expected | Observed | Matched |",
        "|---|---|---|---|",
        *[f"| {kind} | {r['expected']} | {r['observed']} | {r['matched']} |" for kind, r in diagnostics.items()],
        "",
    ]
    return "\n".join(lines)


def _write(run_dir: Path, name: str, data: Any) -> None:
    (run_dir / name).write_text(json.dumps(data, indent=2, default=str, ensure_ascii=False) + "\n", encoding="utf-8")


def apply_overrides(corpus: Corpus, proposals: list[dict], matches: dict, overrides: dict) -> dict:
    by_id = {p["id"]: p for p in proposals}
    for proposal_id, lesson in overrides.items():
        proposal = by_id.get(proposal_id)
        if proposal is None:
            raise SystemExit(f"matches-override.json names an unknown proposal {proposal_id!r}")
        if lesson is not None and lesson not in _candidates(corpus, proposal):
            raise SystemExit(
                f"matches-override.json maps {proposal_id} to {lesson!r}, which none of its evidence conversations "
                f"expects ({', '.join(proposal['conversation_ids']) or 'no corpus conversation'})"
            )
    return {**matches, **overrides}


def incomplete_reasons(meta: dict) -> list[str]:
    reasons = []
    if meta.get("analysed", 0) < meta.get("total", 0):
        reasons.append(f"only {meta.get('analysed', 0)} of {meta.get('total', 0)} conversations were analysed")
    if meta.get("improvement_stopped_by_cap"):
        reasons.append("the spend cap stopped the improvement agent before its signals were drained")
    elif "improvement_stopped_by_cap" not in meta and meta.get("spend_cap_reached"):
        reasons.append("the spend cap was reached in a run recorded before cap stops were tracked per step")
    if meta.get("judge_skipped"):
        reasons.append(f"{len(meta['judge_skipped'])} proposals were not judged because of the spend cap")
    return reasons


def _finish(run_dir: Path, corpus: Corpus, proposals: list[dict], matches: dict, extra: dict) -> int:
    overrides_path = run_dir / "matches-override.json"
    if overrides_path.exists():
        overrides = json.loads(overrides_path.read_text(encoding="utf-8"))
        matches = apply_overrides(corpus, proposals, matches, overrides)
    analysed = set(extra["analysed_ids"])
    scoped = Corpus(
        corpus.company,
        {k: v for k, v in corpus.conversations.items() if k in analysed},
        {k: v for k, v in corpus.labels.items() if k in analysed},
        corpus.lessons,
    )
    report = score(scoped, _observed(proposals), matches)
    report.cost_per_conversation = extra["costs"]["memory_per_conversation"]
    report.incomplete_reasons = incomplete_reasons(extra["meta"])
    _write(
        run_dir,
        "report.json",
        {**report.to_dict(), "costs": extra["costs"], "signals": extra["diagnostics"], "meta": extra["meta"]},
    )
    (run_dir / "report.md").write_text(
        _markdown(report, extra["costs"], extra["diagnostics"], extra["meta"]), encoding="utf-8"
    )
    print((run_dir / "report.md").read_text(encoding="utf-8"))
    return 0 if report.passes() else 4


def _rescore(run_dir: Path, corpus_root: Path) -> int:
    corpus = load_corpus(corpus_root)
    proposals = json.loads((run_dir / "proposals.json").read_text(encoding="utf-8"))
    matches = json.loads((run_dir / "matches.json").read_text(encoding="utf-8"))
    extra = json.loads((run_dir / "extra.json").read_text(encoding="utf-8"))
    return _finish(run_dir, corpus, proposals, matches, extra)


def run(args: argparse.Namespace) -> int:
    started = datetime.now(UTC)
    if not args.database_url:
        raise SystemExit("--database-url is required for a run (only --rescore works without it)")
    database_url = safe_database_url(args.database_url)
    run_dir = args.run_dir or REPO_ROOT / ".bench-runs" / "corpus" / started.strftime("%Y%m%dT%H%M%SZ")
    run_dir.mkdir(parents=True, exist_ok=True)
    corpus = load_corpus(args.corpus_root)
    _isolate_config(run_dir, database_url)
    _reset_schema(database_url)

    from connectors.llm.factory import create_extractor_from_env_or_config
    from scripts.bench_memory import cost
    from src import db_pg

    db_pg.dispose()
    ledger = cost.install()
    spend = _Spend(ledger, args.max_usd)
    extractor = create_extractor_from_env_or_config(None, model=args.model)
    facets_model = args.facets_model or args.model
    facets_extractor = create_extractor_from_env_or_config(None, model=facets_model)
    judge = create_extractor_from_env_or_config(None, model=args.judge_model)

    company = yaml.safe_load((args.corpus_root / "company.yaml").read_text(encoding="utf-8")) or {}
    _, seeded = _seed(corpus, dict(company.get("domain_descriptions") or {}))
    captured = _capture(corpus, facets_extractor, facets_model, extractor, args.model, spend, args.limit)
    improvement_runs, improvement_stopped = _improve(extractor, spend)
    analysed = set(captured)
    proposals = _proposals(seeded, analysed)
    signals = _signals_by_conversation()
    _write(run_dir, "captured.json", captured)
    _write(run_dir, "signals.json", signals)
    _write(run_dir, "proposals.json", proposals)
    judge_errors: dict[str, str] = {}
    judge_skipped: list[str] = []
    matches: dict[str, str | None] = {}
    for proposal in proposals:
        if spend.exhausted():
            judge_skipped.append(proposal["id"])
            matches[proposal["id"]] = None
            continue
        matches[proposal["id"]] = match_lesson(judge, proposal, _candidates(corpus, proposal), judge_errors)
    extra = {
        "analysed_ids": sorted(analysed),
        "costs": _costs(ledger.snapshot(), len(analysed)),
        "diagnostics": _signal_diagnostics(corpus, signals, analysed),
        "meta": {
            "started_at": started.isoformat(),
            "model": args.model,
            "facets_model": facets_model,
            "judge_model": args.judge_model,
            "analysed": len(analysed),
            "total": len(corpus.conversations),
            "spend_cap_reached": spend.exhausted(),
            "improvement_stopped_by_cap": improvement_stopped,
            "improvement_runs": improvement_runs,
            "judge_errors": judge_errors,
            "judge_skipped": judge_skipped,
        },
    }
    _write(run_dir, "matches.json", matches)
    _write(run_dir, "extra.json", extra)
    return _finish(run_dir, corpus, proposals, matches, extra)


def main(argv: list[str]) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    args = _parser().parse_args(argv)
    if args.rescore is not None:
        sys.exit(_rescore(args.rescore, args.corpus_root))
    sys.exit(run(args))
