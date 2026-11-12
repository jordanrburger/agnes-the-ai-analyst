"""Read-only export of an instance's session-analysis facets and topic runs.

Runs inside the app container, where DATABASE_URL is already set:

    sudo docker exec -i agnes-app-1 python3 - < scripts/dev/session_facets_export.py > facets.json

or anywhere with --dsn. The connection is opened with default_transaction_read_only
as a libpq startup option, so no statement in it can write. Thread ids are
salted-hashed and no user identity is read. Free text is scrubbed by pattern only:
emails, URLs, hostnames, IP addresses, phone numbers, long identifiers and tokens.
Names and other personal details in labels and summaries are NOT removed, so treat
an export as confidential.

The admin-API mode (--api-profile) cannot see embeddings, run history or topic
assignments; it lists those under "missing".
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import secrets
import sys
from collections import Counter
from datetime import UTC, datetime

FACET_COLUMNS = (
    "source",
    "thread_id",
    "conversation_start",
    "model",
    "prompt_version",
    "conversation_language",
    "task_label",
    "task_summary",
    "task_category",
    "outcome_type",
    "task_succeeded",
    "success_signal_source",
    "task_success_confidence",
    "failure_type",
    "failure_category",
    "failure_detail",
    "improvement_suggestion",
    "is_technical_failure",
    "user_sentiment",
    "estimated_satisfaction",
    "user_acknowledgment",
    "follow_up_question",
    "conversation_completed",
    "explicit_feedback",
    "turn_count",
    "message_count",
    "tool_call_count",
    "tool_error_count",
    "abandonment_risk_score",
    "llm_failure_type",
    "knowledge_signals",
)

SCRUBBERS = (
    (re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+"), "<email>"),
    (re.compile(r"\bhttps?://\S+", re.IGNORECASE), "<url>"),
    (re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b"), "<ip>"),
    (re.compile(r"\b(?:[a-z0-9-]+\.){2,}[a-z]{2,}\b", re.IGNORECASE), "<host>"),
    (re.compile(r"\b[0-9a-f]{12,}\b", re.IGNORECASE), "<id>"),
    (re.compile(r"\+\d{1,3}[ .-]?\(?\d{1,4}\)?(?:[ .-]?\d{2,4}){2,4}\b"), "<phone>"),
    (re.compile(r"\(\d{3}\)\s?\d{3}[ .-]\d{4}\b"), "<phone>"),
    (re.compile(r"\b\d{3}([ .-])\d{3}\1\d{4}\b"), "<phone>"),
    (re.compile(r"\b\d{7,}\b"), "<num>"),
    (re.compile(r"\b(?:sk|pat|ghp|xox[bp])[-_][A-Za-z0-9_-]{8,}"), "<token>"),
)


def scrub(text: str | None, enabled: bool) -> str | None:
    if text is None or not enabled:
        return text
    for pattern, replacement in SCRUBBERS:
        text = pattern.sub(replacement, text)
    return text


def normalize_dsn(dsn: str) -> str:
    return re.sub(r"^postgresql\+\w+://", "postgresql://", dsn)


def connect(dsn: str):
    import psycopg

    conn = psycopg.connect(
        normalize_dsn(dsn),
        options="-c default_transaction_read_only=on -c statement_timeout=120000",
        autocommit=False,
    )
    conn.read_only = True
    return conn


def table_columns(cur, table: str) -> set[str]:
    cur.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = %s",
        (table,),
    )
    return {row[0] for row in cur.fetchall()}


def rows_as_dicts(cur) -> list[dict]:
    names = [d.name for d in cur.description]
    return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


def jsonable(value):
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def switch_state() -> dict:
    state: dict = {
        "env_session_analysis": os.environ.get("AGNES_SESSION_ANALYSIS_ENABLED"),
        "env_clustering": os.environ.get("AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED"),
        "embeddings_extra_installed": all(
            importlib.util.find_spec(name) is not None for name in ("sklearn", "sentence_transformers")
        ),
    }
    for candidate in ("/app", os.getcwd()):
        if os.path.isdir(os.path.join(candidate, "app")) and candidate not in sys.path:
            sys.path.insert(0, candidate)
    try:
        from app.instance_config import feature_enabled, get_value

        state["session_analysis_enabled"] = feature_enabled(
            "session_analysis", "enabled", env_var="AGNES_SESSION_ANALYSIS_ENABLED", default=False
        )
        state["clustering_enabled"] = feature_enabled(
            "session_analysis",
            "clustering",
            "enabled",
            env_var="AGNES_SESSION_ANALYSIS_CLUSTERING_ENABLED",
            default=False,
        )
        state["model"] = get_value("session_analysis", "model", default=None)
        state["corpora"] = get_value("session_analysis", "corpora", default=None)
    except Exception as exc:  # noqa: BLE001
        state["config_error"] = f"{type(exc).__name__}: {exc}"[:300]
    return state


def shape_facet(row: dict, hashed, scrub_text: bool) -> dict:
    row = {k: v for k, v in row.items() if k in FACET_COLUMNS}
    signals = row.pop("knowledge_signals", None)
    if isinstance(signals, str):
        try:
            signals = json.loads(signals)
        except ValueError:
            signals = None
    signals = signals if isinstance(signals, list) else []
    row["knowledge_signal_count"] = len(signals)
    row["knowledge_signal_kinds"] = sorted({str(s.get("kind")) for s in signals if isinstance(s, dict)})
    row["knowledge_signal_subjects"] = [
        scrub(str(s.get("subject") or ""), scrub_text) for s in signals if isinstance(s, dict)
    ]
    row["thread"] = hashed(row["source"], row.pop("thread_id"))
    start = row.pop("conversation_start", None)
    if isinstance(start, datetime):
        start = start.isoformat()
    row["conversation_month"] = start[:7] if start else None
    row["has_explicit_feedback"] = bool((row.pop("explicit_feedback", None) or "").strip())
    for key in ("task_label", "task_summary", "failure_detail", "improvement_suggestion"):
        if key in row:
            row[key] = scrub(row[key], scrub_text)
    return {k: jsonable(v) for k, v in row.items()}


def local_aggregates(facets: list[dict]) -> dict:
    by_cat = Counter((f["source"], f.get("task_category") or "<null>") for f in facets)
    by_sent = Counter(
        (f["source"], f.get("user_sentiment") or "<null>", f.get("estimated_satisfaction"), f.get("task_succeeded"))
        for f in facets
    )
    return {
        "category_by_source": [{"source": s, "task_category": c, "n": n} for (s, c), n in by_cat.most_common()],
        "sentiment_crosstab": [
            {"source": s, "user_sentiment": u, "estimated_satisfaction": e, "task_succeeded": t, "n": n}
            for (s, u, e, t), n in by_sent.most_common()
        ],
    }


def export_api(profile: str, *, limit: int | None, scrub_text: bool, salt: str) -> dict:
    os.environ["AGNES_PROFILE"] = profile
    from cli.client import api_get
    from cli.config import get_server_url

    def hashed(source: str, thread_id: str) -> str:
        return hashlib.sha256(f"{salt}|{source}|{thread_id}".encode()).hexdigest()[:16]

    def get(path: str, **params) -> dict:
        response = api_get(f"/api/admin/session-analysis{path}", params=params, timeout=120.0)
        response.raise_for_status()
        return response.json()

    out: dict = {
        "exported_at": datetime.now(UTC).isoformat(),
        "scrubbed": "patterns" if scrub_text else False,
        "mode": "api",
        "missing": ["embeddings", "topic_run_history", "active_assignments", "facet_columns_missing"],
        "server_host_hash": hashlib.sha256(get_server_url().encode()).hexdigest()[:12],
        "read_only": "http GET only",
    }
    status = get("/status")
    out["switches"] = {k: status.get(k) for k in ("enabled", "corpora", "model", "analyzed_count")}
    rows: dict[tuple[str, str], dict] = {}
    page = 500
    offset = 0
    total = 0
    first_page: set[tuple[str, str]] | None = None
    while True:
        batch = get("/facets", limit=page, offset=offset)
        page_rows = batch.get("rows") or []
        total = batch.get("total") or 0
        if first_page is None:
            first_page = {(row["source"], row["thread_id"]) for row in page_rows}
            first_total = total
        for row in page_rows:
            rows.setdefault((row["source"], row["thread_id"]), row)
        offset += len(page_rows)
        if not page_rows or offset >= total or (limit and len(rows) >= limit):
            break
    recheck = get("/facets", limit=page, offset=0)
    recheck_keys = {(row["source"], row["thread_id"]) for row in recheck.get("rows") or []}
    changed = recheck_keys != first_page or recheck.get("total") != first_total or total != first_total
    if changed or (not limit and len(rows) != total):
        out["paging_warning"] = (
            f"facets changed during the export ({len(rows)} exported, server total {first_total} -> "
            f"{recheck.get('total')}); rows may be missing, re-run when no analysis pass is running"
        )
        print(out["paging_warning"], file=sys.stderr)
    rows = list(rows.values())[:limit] if limit else list(rows.values())
    out["facets"] = [shape_facet(row, hashed, scrub_text) for row in rows]
    out["embeddings"] = None
    out.update(local_aggregates(out["facets"]))
    topics = get("/topics")
    out["switches"]["clustering_available"] = topics.get("available")
    out["switches"]["clustering_reason"] = topics.get("reason")
    out["topic_runs"] = [topics["run"]] if topics.get("run") else []
    out["active_topics"] = [
        {
            k: (scrub(v, scrub_text) if isinstance(v, str) and "name" in k else v)
            for k, v in t.items()
            if k != "centroid"
        }
        for t in topics.get("topics") or []
    ]
    out["active_assignments"] = None
    return out


def summarize(out: dict) -> dict:
    total = len(out["facets"])
    other = sum(1 for f in out["facets"] if f.get("task_category") == "other")
    out["summary"] = {
        "facets_exported": total,
        "other_share": round(other / total, 4) if total else None,
        "active_topic_count": len(out["active_topics"]),
    }
    return out


def export(dsn: str, *, limit: int | None, scrub_text: bool, salt: str) -> dict:
    def hashed(source: str, thread_id: str) -> str:
        return hashlib.sha256(f"{salt}|{source}|{thread_id}".encode()).hexdigest()[:16]

    out: dict = {
        "exported_at": datetime.now(UTC).isoformat(),
        "scrubbed": "patterns" if scrub_text else False,
        "switches": switch_state(),
    }
    with connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SHOW default_transaction_read_only")
        out["read_only"] = (cur.fetchone() or [None])[0]
        cur.execute("SELECT version_num FROM alembic_version")
        out["alembic_head"] = [row[0] for row in cur.fetchall()]

        present = table_columns(cur, "session_facets")
        if not present:
            out["error"] = "session_facets table not found"
            return out
        columns = [c for c in FACET_COLUMNS if c in present]
        out["facet_columns_missing"] = [c for c in FACET_COLUMNS if c not in present]

        cur.execute(
            "SELECT source, COALESCE(task_category, '<null>') AS task_category, count(*) AS n "
            "FROM session_facets GROUP BY 1, 2 ORDER BY 1, 3 DESC"
        )
        out["category_by_source"] = rows_as_dicts(cur)
        cur.execute(
            "SELECT source, COALESCE(user_sentiment, '<null>') AS user_sentiment, estimated_satisfaction, "
            "task_succeeded, count(*) AS n FROM session_facets GROUP BY 1, 2, 3, 4 ORDER BY 1, 5 DESC"
        )
        out["sentiment_crosstab"] = rows_as_dicts(cur)
        cur.execute(
            "SELECT source, model, prompt_version, count(*) AS n, min(conversation_start) AS first_start, "
            "max(conversation_start) AS last_start FROM session_facets GROUP BY 1, 2, 3 ORDER BY 1, 4 DESC"
        )
        out["extraction_versions"] = [{k: jsonable(v) for k, v in r.items()} for r in rows_as_dicts(cur)]

        order = "ORDER BY conversation_start DESC NULLS LAST"
        sql = f"SELECT {', '.join(columns)} FROM session_facets {order}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        cur.execute(sql)
        facets = [shape_facet(row, hashed, scrub_text) for row in rows_as_dicts(cur)]
        out["facets"] = facets

        out["embeddings"] = None
        if table_columns(cur, "session_facet_embeddings"):
            cur.execute(
                "SELECT embedding_version, embedding_model, count(*) AS n FROM session_facet_embeddings GROUP BY 1, 2"
            )
            out["embeddings"] = rows_as_dicts(cur)

        out["topic_runs"] = []
        out["active_topics"] = []
        out["active_assignments"] = []
        if table_columns(cur, "session_topic_runs"):
            cur.execute(
                "SELECT id, status, created_at, completed_at, algorithm, k, n_conversations, random_seed, "
                "embedding_model, embedding_version, mean_distance, left(error, 300) AS error "
                "FROM session_topic_runs ORDER BY created_at DESC LIMIT 50"
            )
            out["topic_runs"] = [
                {k: jsonable(scrub(v, scrub_text) if k == "error" else v) for k, v in r.items()}
                for r in rows_as_dicts(cur)
            ]
            cur.execute(
                "SELECT id FROM session_topic_runs WHERE status = 'active' "
                "ORDER BY completed_at DESC NULLS LAST, created_at DESC LIMIT 1"
            )
            active = cur.fetchone()
            if active:
                run_id = active[0]
                out["active_run_id"] = run_id
                cur.execute(
                    "SELECT t.topic_id, count(a.thread_id) AS size, t.size AS fit_size, t.mean_distance, "
                    "t.provisional_name, t.is_misc FROM session_topics t "
                    "LEFT JOIN session_topic_assignments a ON a.run_id = t.run_id AND a.topic_id = t.topic_id "
                    "WHERE t.run_id = %s GROUP BY t.topic_id, t.size, t.mean_distance, t.provisional_name, t.is_misc "
                    "ORDER BY size DESC",
                    (run_id,),
                )
                out["active_topics"] = [
                    {**r, "provisional_name": scrub(r["provisional_name"], scrub_text)} for r in rows_as_dicts(cur)
                ]
                cur.execute(
                    "SELECT source, thread_id, topic_id, distance, assigned_by FROM session_topic_assignments "
                    "WHERE run_id = %s",
                    (run_id,),
                )
                out["active_assignments"] = [
                    {
                        "thread": hashed(r["source"], r["thread_id"]),
                        "topic_id": r["topic_id"],
                        "distance": r["distance"],
                        "assigned_by": r["assigned_by"],
                    }
                    for r in rows_as_dicts(cur)
                ]
        conn.rollback()
    return summarize(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dsn", default=None, help="Postgres DSN; defaults to $DATABASE_URL.")
    parser.add_argument("--out", default="-", help="Output path, '-' for stdout (default).")
    parser.add_argument("--limit", type=int, default=None, help="Export at most N facet rows (newest first).")
    parser.add_argument("--no-scrub", action="store_true", help="Keep free text exactly as stored.")
    parser.add_argument(
        "--api-profile",
        default=None,
        help="Read through the admin HTTP API with this agnes CLI profile instead of Postgres.",
    )
    parser.add_argument("--salt", default=None, help="Salt for thread-id hashes; random per run by default.")
    args = parser.parse_args()

    salt = args.salt or secrets.token_hex(8)
    if args.api_profile:
        result = summarize(export_api(args.api_profile, limit=args.limit, scrub_text=not args.no_scrub, salt=salt))
    else:
        dsn = args.dsn or os.environ.get("DATABASE_URL") or os.environ.get("AGNES_DB_URL")
        if not dsn:
            print("no DSN: pass --dsn, set DATABASE_URL, or use --api-profile", file=sys.stderr)
            return 2
        result = export(dsn, limit=args.limit, scrub_text=not args.no_scrub, salt=salt)
    payload = json.dumps(result, ensure_ascii=False, indent=1, default=str)
    if args.out == "-":
        sys.stdout.write(payload)
    else:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(payload)
    summary = result.get("summary", {})
    print(
        f"exported {summary.get('facets_exported')} facets, other_share={summary.get('other_share')}, "
        f"active topics={summary.get('active_topic_count')}, read_only={result.get('read_only')}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
