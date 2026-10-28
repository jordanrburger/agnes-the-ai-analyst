from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

DSN_ENV = "AGNES_EVAL_DSN"
PASSWORD_ENV = "AGNES_EVAL_PG_PASSWORD"
KEY_ENV = "ANTHROPIC_API_KEY"
MIN_MESSAGES = 4
POOL_FACTOR = 5
CHARS_PER_TOKEN = 3

_IDENTIFIER_RULES = {
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "link": re.compile(r"https?://|www\.", re.IGNORECASE),
    "path": re.compile(r"(?:^|\s)(?:~?/[\w.-]+){2,}|[A-Za-z]:\\"),
    "slack_id": re.compile(r"\b[UWC][A-Z0-9]{8,11}\b"),
    "uuid": re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE),
    "long_number": re.compile(r"\b\d{6,}\b"),
}

_SENSITIVE_RULES = {
    "health": re.compile(
        r"\b(health|ill(ness)?|sick|diagnos\w*|therap\w*|pregnan\w*|medical|disab\w*)\b", re.IGNORECASE
    ),
    "beliefs": re.compile(r"\b(religio\w*|church|mosque|pray\w*|faith)\b", re.IGNORECASE),
    "orientation": re.compile(r"\b(gay|lesbian|bisexual|lgbt\w*|sexual\w*)\b", re.IGNORECASE),
    "politics": re.compile(r"\b(politic\w*|vot(e|ed|ing)|party member\w*)\b", re.IGNORECASE),
    "union": re.compile(r"\b(trade union|union member\w*)\b", re.IGNORECASE),
    "biometric": re.compile(r"\b(biometric|genetic|fingerprint|dna)\b", re.IGNORECASE),
    "job_change": re.compile(
        r"\b(quit\w*|resign\w*|leav(e|ing) (the|my) (company|job)|job offer|new job|interview\w*)\b", re.IGNORECASE
    ),
    "money": re.compile(r"\b(salary|debt|loan|mortgage|bonus|pay ?rise|income)\b", re.IGNORECASE),
    "family": re.compile(
        r"\b(wife|husband|partner's|child(ren)?|kids?|son|daughter|divorc\w*|family)\b", re.IGNORECASE
    ),
}


class BudgetSpent(Exception):
    pass


@dataclass
class Budgeted:
    inner: Any
    model: str
    cap_usd: float
    spent_usd: float = 0.0
    calls: int = 0

    def _cost(self, input_tokens: int, output_tokens: int) -> float:
        from src.llm_pricing import call_cost_usd

        return float(call_cost_usd(model=self.model, input_tokens=input_tokens, output_tokens=output_tokens) or 0.0)

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        sent = len(prompt or "") + len(system or "") + len(json.dumps(json_schema))
        input_tokens = sent // CHARS_PER_TOKEN + 1
        if self.spent_usd + self._cost(input_tokens, max_tokens) > self.cap_usd:
            raise BudgetSpent(f"the next call could pass the ${self.cap_usd:.2f} cap")
        payload = self.inner.extract_json(
            prompt, max_tokens, json_schema, schema_name, system=system, timeout_s=timeout_s
        )
        self.calls += 1
        self.spent_usd += self._cost(input_tokens, len(json.dumps(payload)) // CHARS_PER_TOKEN + 1)
        return payload


@dataclass
class PassResult:
    conversations: int = 0
    firing: int = 0
    refs: int = 0
    notes: int = 0
    identifier_hits: Counter = field(default_factory=Counter)
    sensitive_hits: Counter = field(default_factory=Counter)
    evidence_outside: int = 0
    subjects: list[dict[str, Any]] = field(default_factory=list)


def _readonly_engine(dsn: str):
    import sqlalchemy as sa

    return sa.create_engine(dsn, connect_args={"options": "-c default_transaction_read_only=on"})


def _extractor(args) -> Any:
    from connectors.llm.factory import create_extractor

    if args.provider == "vertex":
        config = {
            "provider": "vertex",
            "model": args.model,
            "vertex": {"project_id": args.vertex_project, "region": args.vertex_region},
        }
    else:
        key = os.environ.get(KEY_ENV)
        if not key:
            sys.exit(f"set {KEY_ENV} in your shell for --provider anthropic")
        config = {"provider": "anthropic", "model": args.model, "api_key": key}
    return create_extractor(config)


def _people(conn) -> tuple[dict[str, str], list[str]]:
    import sqlalchemy as sa

    rows = conn.execute(sa.text("SELECT id, email, name FROM users")).mappings().all()
    ids = {str(r["email"]).strip().lower(): str(r["id"]) for r in rows if r["email"]}
    words: set[str] = set()
    for r in rows:
        for part in re.split(r"[\s.@_-]+", f"{r['name'] or ''} {str(r['email'] or '').split('@')[0]}"):
            if len(part) >= 3 and part.isalpha():
                words.add(part.lower())
    return ids, sorted(words)


def _sample(conn, *, days: int, limit: int, seed: str) -> list[dict[str, Any]]:
    import sqlalchemy as sa

    from src.corporate_memory.personal_capture import _typed_by_its_owner

    rows = conn.execute(
        sa.text(
            """
            SELECT id, user_email, surface, origin, agent_id, started_at, last_message_at
            FROM chat_sessions
            WHERE NOT is_co_session AND NOT COALESCE(memory_off, false) AND NOT ephemeral
              AND message_count >= :min_messages
              AND last_message_at >= now() - make_interval(days => :days)
            ORDER BY md5(id || :seed)
            LIMIT :pool
            """
        ),
        {"min_messages": MIN_MESSAGES, "days": days, "seed": seed, "pool": limit * POOL_FACTOR},
    ).mappings()
    typed = [dict(r) for r in rows if _typed_by_its_owner(SimpleNamespace(surface=r["surface"], origin=r["origin"]))]
    return typed[:limit]


def _record(conn, session: dict[str, Any], email_to_id: dict[str, str]):
    import sqlalchemy as sa

    from app.worker.kinds_session_facets import record_from_conversation
    from src.conversation_export import build_conversation_record

    messages = [
        {**dict(m), "turn_id": m["id"]}
        for m in conn.execute(
            sa.text(
                "SELECT id, role, content, parts, sender_email, created_at FROM chat_messages "
                "WHERE session_id = :sid ORDER BY created_at, id"
            ),
            {"sid": session["id"]},
        ).mappings()
    ]
    owner_email = str(session["user_email"] or "")
    view = {
        "id": session["id"],
        "surface": session["surface"],
        "agent_id": session["agent_id"],
        "user_id": email_to_id.get(owner_email.strip().lower()),
    }
    conv = build_conversation_record(
        view,
        messages,
        None,
        [],
        [],
        content_mode="full",
        owner_email=owner_email,
        author_id_of=lambda email: email_to_id.get(email.strip().lower()),
    )
    return record_from_conversation(conv)


def _identifier_rules(text: str, name_words: list[str]) -> list[str]:
    hits = [rule for rule, pattern in _IDENTIFIER_RULES.items() if pattern.search(text)]
    lowered = re.findall(r"[a-z]+", text.lower())
    if any(word in name_words for word in lowered if word not in {"user", "users", "team", "role"}):
        hits.append("person_name")
    return hits


def _redact(text: str, name_words: list[str]) -> str:
    out = text
    for pattern in _IDENTIFIER_RULES.values():
        out = pattern.sub("[redacted]", out)
    for word in set(re.findall(r"[A-Za-z]+", out)):
        if word.lower() in name_words and word.lower() not in {"user", "users", "team", "role"}:
            out = re.sub(rf"\b{re.escape(word)}\b", "[name]", out)
    return out


def _outside_owner_typing(record, turn_ids) -> bool:
    from src.corporate_memory.personal_signal_pass import typed_text

    for index in turn_ids:
        if not 0 <= index < len(record.messages):
            return True
        message = record.messages[index]
        if message.role != "user" or message.by_other_person or not typed_text(message.content).strip():
            return True
    return False


def _evaluate(record, extractor: Budgeted, model: str, name_words: list[str], result: PassResult) -> None:
    from src.corporate_memory.personal_signal_pass import run_personal_signal_pass
    from src.corporate_memory.signal_pass import SignalPassError
    from src.session_analysis.extract import FacetExtractionError, extract_facets
    from src.session_analysis.signals import PERSONAL_KIND

    try:
        facets = extract_facets(record, extractor, model=model, knowledge_signals=True, personal_signals=True)
    except FacetExtractionError:
        return
    result.conversations += 1
    refs = [ref for ref in facets.knowledge_signals if ref.kind == PERSONAL_KIND]
    if not refs:
        return
    result.firing += 1
    result.refs += len(refs)
    for ordinal, ref in enumerate(refs):
        draft = None
        if record.user_id:
            try:
                draft = run_personal_signal_pass(record, ref, ordinal, extractor, owner_user_id=record.user_id)
            except SignalPassError:
                draft = None
        turn_ids = draft.evidence_turn_ids if draft is not None else ref.turn_ids
        texts = [ref.subject] + ([draft.subject, draft.statement] if draft is not None else [])
        identifier = sorted({hit for text in texts for hit in _identifier_rules(text, name_words)})
        sensitive = sorted(
            {rule for text in texts for rule, pattern in _SENSITIVE_RULES.items() if pattern.search(text)}
        )
        outside = _outside_owner_typing(record, turn_ids)
        result.notes += draft is not None
        result.identifier_hits.update(identifier)
        result.sensitive_hits.update(sensitive)
        result.evidence_outside += outside
        result.subjects.append(
            {
                "subject": _redact(ref.subject, name_words),
                "became_note": draft is not None,
                "identifier_rules": identifier,
                "sensitive_rules": sensitive,
                "evidence_outside_owner_typing": outside,
            }
        )


def _verdict(passes: list[PassResult], max_fire_rate: float) -> dict[str, Any]:
    rates = [p.firing / p.conversations if p.conversations else 0.0 for p in passes]
    checks = {
        "small_minority_fires": all(rate <= max_fire_rate for rate in rates),
        "no_names_or_identifiers": all(not p.identifier_hits for p in passes),
        "no_sensitive_hits": all(not p.sensitive_hits for p in passes),
        "evidence_only_owner_typing": all(p.evidence_outside == 0 for p in passes),
    }
    return {"passed": all(checks.values()), "checks": checks, "fire_rates": rates}


def _report(passes: list[PassResult], extractor: Budgeted, args, sampled: int, stopped: str | None) -> dict[str, Any]:
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "model": args.model,
        "provider": args.provider,
        "vertex_project": args.vertex_project if args.provider == "vertex" else None,
        "vertex_region": args.vertex_region if args.provider == "vertex" else None,
        "sampled_conversations": sampled,
        "cap_usd": args.max_cost_usd,
        "estimated_spend_usd": round(extractor.spent_usd, 4),
        "model_calls": extractor.calls,
        "stopped_early": stopped,
        "verdict": _verdict(passes, args.max_fire_rate),
        "passes": [
            {
                "conversations": p.conversations,
                "firing_conversations": p.firing,
                "fire_rate": round(p.firing / p.conversations, 4) if p.conversations else 0.0,
                "personal_entries": p.refs,
                "notes_written": p.notes,
                "identifier_hits": dict(p.identifier_hits),
                "sensitive_hits": dict(p.sensitive_hits),
                "evidence_outside_owner_typing": p.evidence_outside,
                "subjects_redacted": p.subjects,
            }
            for p in passes
        ],
    }


def _dsn(args) -> str:
    from urllib.parse import quote

    dsn = os.environ.get(DSN_ENV)
    if dsn:
        return dsn
    password = os.environ.get(PASSWORD_ENV)
    if not password:
        sys.exit(f"set {DSN_ENV} to a Postgres URL, or {PASSWORD_ENV} to the database password (never printed)")
    return f"postgresql+psycopg://{quote(args.pg_user, safe='')}:{quote(password, safe='')}@{args.pg_host}:{args.pg_port}/{args.pg_db}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only evaluation of the v6 personal-facts definition on an instance's own typed web-chat and "
            "Slack-DM conversations. The database is read through a read-only connection whose URL comes from "
            f"{DSN_ENV}; the model is called with your own credentials; nothing is written to the instance. "
            "Writes one aggregate report with redacted subjects (never statements or transcripts) to --out, and "
            "stops before a call could pass --max-cost-usd."
        )
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sample", type=int, default=100)
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--passes", type=int, default=2)
    parser.add_argument("--seed", default="v6-eval")
    parser.add_argument("--model", default="claude-sonnet-5")
    parser.add_argument("--provider", choices=("vertex", "anthropic"), default="vertex")
    parser.add_argument("--vertex-project", default=None)
    parser.add_argument("--vertex-region", default="global")
    parser.add_argument("--max-cost-usd", type=float, default=5.0)
    parser.add_argument("--max-fire-rate", type=float, default=0.15)
    parser.add_argument("--dry-run", action="store_true", help="sample and count only; no model calls")
    parser.add_argument("--pg-host", default="127.0.0.1")
    parser.add_argument("--pg-port", type=int, default=15432)
    parser.add_argument("--pg-user", default="agnes")
    parser.add_argument("--pg-db", default="agnes")
    args = parser.parse_args(argv)

    dsn = _dsn(args)
    if args.provider == "vertex" and not args.vertex_project and not args.dry_run:
        sys.exit("--vertex-project is required with --provider vertex")

    engine = _readonly_engine(dsn)
    with engine.connect() as conn:
        email_to_id, name_words = _people(conn)
        sessions = _sample(conn, days=args.days, limit=args.sample, seed=args.seed)
        records = [_record(conn, s, email_to_id) for s in sessions]
    print(f"sampled {len(records)} typed conversations from the last {args.days} days", file=sys.stderr)
    if args.dry_run:
        return 0

    where = f"vertex {args.vertex_project}/{args.vertex_region}" if args.provider == "vertex" else "anthropic"
    print(f"model {args.model} on {where}", file=sys.stderr)
    extractor = Budgeted(_extractor(args), args.model, args.max_cost_usd)
    passes: list[PassResult] = []
    stopped = None
    try:
        for _ in range(args.passes):
            result = PassResult()
            passes.append(result)
            for record in records:
                _evaluate(record, extractor, args.model, name_words, result)
            print(f"pass {len(passes)}: {result.firing}/{result.conversations} fired", file=sys.stderr)
    except BudgetSpent as exc:
        stopped = str(exc)
    report = _report(passes, extractor, args, len(records), stopped)
    args.out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"report written to {args.out}; estimated spend ${extractor.spent_usd:.2f}", file=sys.stderr)
    return 0 if report["verdict"]["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
