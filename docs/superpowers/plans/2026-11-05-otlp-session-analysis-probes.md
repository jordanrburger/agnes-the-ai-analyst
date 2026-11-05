# OTLP session analysis: probe scenarios

Scenarios behind [the plan](2026-11-05-otlp-session-analysis.md), for whoever builds its slices. They use invented sessions and a scripted extractor on a throwaway Postgres: no paid calls, no customer data, no production access.

**These are probes, not tests.** They print what happened and assert nothing, so they pass with the gaps open. Turn the scenarios a slice fixes into named regression tests in `tests/db_pg/test_session_facets_store_pg.py`, which has the same fixtures.

## How to run

Copy the script below to a file outside the repository, for example `/tmp/probe/test_otlp_probe.py`, then from the repository root, with the venv built:

```bash
.venv/bin/python -m pytest /tmp/probe/test_otlp_probe.py -c pyproject.toml --rootdir=. -p tests.conftest -p tests.db_pg.conftest -p no:cacheprovider --basetemp=/tmp/probe/bt -q -s -W ignore
```

Read the lines that start with `PROBE`. The run takes under a minute.

## What `origin/main` printed

At `4b3ab1dd62`, 2026-11-05:

| Probe | Result |
|---|---|
| `trace` | One call, one facet row, usage rows under `telemetry/<id>.jsonl` |
| `secret` | JWT in events and raw batches and sent to the extractor; the upload scrub removes it |
| `retention` | Session pruned, facet row stays |
| `account_purge` | Session gone, facet row stays, report says 0 facets |
| `signal_retention` | Memory signal stays after prune and after account purge |
| `control_file` | Uploaded file: facet row deleted at expiry and at account purge |
| `private` | No call on plain scrubbed text; one paid call once a slash command arrives; row hidden from reads |
| `private_race` | Mark during the call: facet row written, hidden from reads |
| `signal_private_race` | Mark during the call: live memory signal with its statement |
| `foreign_mark` | One person's mark hides another person's facets |
| `forged_upload` | Refused upload replaces the row: `user_id` moves from owner to uploader |
| `metadata_only` | Empty prompt: no call. Literal `<REDACTED>`: billed and analysed |
| `duplicates_file_then_telemetry` | Two calls, one row, tokens not doubled |
| `duplicates_telemetry_then_file` | Two calls, one row, tokens not doubled |

## The script

```python
from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from tests.session_telemetry_fixtures import (
    batches,
    claude_prompt_batch,
    transcript_lines,
)

pytestmark = pytest.mark.integration

PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}
INVENTED_JWT = ".".join(
    base64.urlsafe_b64encode(part).decode().rstrip("=")
    for part in (b'{"alg":"HS256"}', b'{"sub":"invented"}', b"signature-invented")
)

_REPLY = {
    "task_summary": "The user ran a short scripted check.",
    "task_label": "Run a scripted check",
    "task_category": "troubleshooting",
    "outcome_type": "explanation",
    "task_succeeded": True,
    "failure_type": "",
    "failure_detail": "",
    "improvement_suggestion": "",
    "conversation_completed": True,
    "user_acknowledgment": False,
    "follow_up_question": False,
    "task_completed": True,
    "estimated_satisfaction": 4,
    "user_sentiment": "neutral",
    "task_success_confidence": 0.8,
    "explicit_feedback": "",
}


class _Extractor:
    _model = "scripted-test-model"

    def __init__(self, during=None) -> None:
        self.prompts: list[str] = []
        self.systems: list[str] = []
        self.during = during

    def extract_json(
        self,
        prompt,
        max_tokens,
        json_schema,
        schema_name,
        system=None,
        *,
        timeout_s=None,
    ):
        self.prompts.append(prompt)
        self.systems.append(system or "")
        if self.during:
            self.during()
        return dict(_REPLY)


@pytest.fixture
def store(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv(
        "DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False)
    )
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import users_repo

    users_repo().create("u-anna", "anna@example.com", "Anna")
    users_repo().create("u-mal", "mal@example.com", "Mal")
    yield pg_engine_with_schema
    db_pg.dispose()


def _store_session(engine, payloads, person=PERSON) -> str:
    from src.session_telemetry.projection import project_session

    with engine.connect() as conn:
        before = set(conn.execute(sa.text("select id from client_sessions")).scalars())
    for signal, body in payloads:
        ingest(signal, body, token_user=person, token_id="tok")
    with engine.connect() as conn:
        (sid,) = (
            set(conn.execute(sa.text("select id from client_sessions")).scalars())
            - before
        )
    project_session(sid)
    return sid


def _settle(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "update client_sessions set last_received_at = now() - interval '2 hours'"
            )
        )


def _processor(extractor):
    from services.session_processors.facets import FacetsProcessor
    from src.repositories import session_facets_repo

    return FacetsProcessor(
        extractor=extractor,
        model="scripted-test-model",
        repo_factory=session_facets_repo,
    )


def _write_file(tmp_path, owner: str, name: str, turns: list[dict]) -> None:
    directory = tmp_path / "user_sessions" / owner
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(
        "\n".join(json.dumps(t) for t in turns), encoding="utf-8"
    )


def _raw_rows(engine):
    with engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.text(
                    "select source, thread_id, user_id, task_label from session_facets order by thread_id"
                )
            ).mappings()
        ]


def _tick(tmp_path, extractor):
    from services.session_processors.facets_store import run_facets_tick

    return run_facets_tick(
        None, _processor(extractor), max_sessions_per_run=20, session_data_dir=tmp_path / "user_sessions"
    )


def _report(name, **values):
    print(f"\nPROBE {name}: " + json.dumps(values, default=str))


def test_trace_and_prompt_size(store, tmp_path):
    from src.repositories import client_sessions_repo, session_facets_repo

    sid = _store_session(store, batches("claude_rich"))
    _settle(store)
    session = client_sessions_repo().get(sid)
    extractor = _Extractor()
    stats = _tick(tmp_path, extractor)
    rows = _raw_rows(store)
    since = datetime.now(UTC) - timedelta(days=3650)
    failing = session_facets_repo().failing_conversations(
        ("tool_error", "capability_gap"), since
    )
    with store.connect() as conn:
        summary = (
            conn.execute(
                sa.text(
                    "select session_file, origin, user_id from usage_session_summary where session_id = :s"
                ),
                {"s": session["client_session_id"]},
            )
            .mappings()
            .all()
        )
        turns = conn.execute(sa.text("select count(*) from usage_turns")).scalar()
    sizes = [(len(p), len(s)) for p, s in zip(extractor.prompts, extractor.systems)]
    _report(
        "trace",
        owner_source=session["owner_source"],
        legacy_key=session["legacy_key"],
        calls=len(extractor.prompts),
        prompt_and_system_chars=sizes,
        facets=rows,
        summary=[dict(s) for s in summary],
        usage_turns=turns,
        failing=len(failing),
        store_stats=stats.get("store"),
    )


def test_secret_reaches_the_extractor_unredacted(store, tmp_path):
    from cli.lib.transcript_redact import redact_text

    payload = claude_prompt_batch(
        session_id="sess-secret",
        prompt=f"please use token {INVENTED_JWT} for the check",
    )
    _store_session(store, [("logs", payload)])
    _settle(store)
    extractor = _Extractor()
    _tick(tmp_path, extractor)
    with store.connect() as conn:
        stored = conn.execute(
            sa.text("select count(*) from client_session_events where content like :j"),
            {"j": f"%{INVENTED_JWT}%"},
        ).scalar()
        raw = conn.execute(sa.text("select count(*) from telemetry_batches")).scalar()
    _report(
        "secret",
        upload_scrub_removes_it=INVENTED_JWT
        not in redact_text(f"token {INVENTED_JWT}"),
        events_with_token=stored,
        raw_batches=raw,
        sent_to_llm=any(INVENTED_JWT in p for p in extractor.prompts),
        calls=len(extractor.prompts),
    )


def test_retention_prune_leaves_analysis(store, tmp_path):
    from src.repositories import client_sessions_repo

    payload = claude_prompt_batch(
        session_id="sess-old", prompt="invented question about revenue"
    )
    sid = _store_session(store, [("logs", payload)])
    _settle(store)
    _tick(tmp_path, _Extractor())
    before = _raw_rows(store)
    with store.begin() as conn:
        conn.execute(
            sa.text(
                "update client_sessions set last_received_at = now() - interval '400 days' where id = :i"
            ),
            {"i": sid},
        )
    removed = client_sessions_repo().prune_sessions(90)
    _report(
        "retention",
        facets_before=len(before),
        sessions_pruned=removed,
        facets_after=_raw_rows(store),
    )


def test_account_purge_leaves_analysis(store, tmp_path):
    from src.session_purge import purge_user

    payload = claude_prompt_batch(
        session_id="sess-gone", prompt="invented question about margin"
    )
    _store_session(store, [("logs", payload)])
    _settle(store)
    _tick(tmp_path, _Extractor())
    before = _raw_rows(store)
    report = purge_user("u-anna", "anna@example.com", [])
    with store.connect() as conn:
        sessions = conn.execute(
            sa.text("select count(*) from client_sessions")
        ).scalar()
    _report(
        "account_purge",
        facets_before=len(before),
        sessions_after=sessions,
        facets_after=_raw_rows(store),
        report_facets=report.facets,
        failed=report.failed,
    )


def test_private_session_with_slash_command_is_billed(store, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_purge import purge_session_analysis

    payload = claude_prompt_batch("sess-priv", "invented private question")
    sid = _store_session(store, [("logs", payload)])
    client_session_id = client_sessions_repo().get(sid)["client_session_id"]
    mark = client_sessions_repo().mark_private(client_session_id, "u-anna")
    purge_session_analysis([client_session_id, *mark.legacy_keys])
    _settle(store)
    plain = _Extractor()
    _tick(tmp_path, plain)
    later = claude_prompt_batch(
        "sess-priv", "/some-command secret argument", attrs={"prompt.id": "p2", "command_name": "some-command"}
    )
    ingest("logs", later, token_user=PERSON, token_id="tok")
    from src.session_telemetry.projection import project_session

    project_session(sid)
    _settle(store)
    after = _Extractor()
    stats = _tick(tmp_path, after)
    from src.repositories import session_facets_repo

    _report(
        "private",
        calls_plain_prompt=len(plain.prompts),
        calls_after_slash_command=len(after.prompts),
        prompt_tail=[p[-200:] for p in after.prompts],
        raw_rows=_raw_rows(store),
        visible=session_facets_repo().get("analyst", client_session_id) is not None,
        store_stats=stats.get("store"),
    )


def test_private_mark_during_the_llm_call(store, tmp_path):
    from src.repositories import client_sessions_repo, session_facets_repo
    from src.session_purge import purge_session_analysis

    payload = claude_prompt_batch(
        session_id="sess-race", prompt="invented text marked private mid call"
    )
    sid = _store_session(store, [("logs", payload)])
    client_session_id = client_sessions_repo().get(sid)["client_session_id"]
    _settle(store)

    def mark():
        m = client_sessions_repo().mark_private(client_session_id, "u-anna")
        purge_session_analysis([client_session_id, *m.legacy_keys])

    _tick(tmp_path, _Extractor(during=mark))
    _report(
        "private_race",
        raw_rows_after_mark=_raw_rows(store),
        visible=session_facets_repo().get("analyst", client_session_id) is not None,
    )


def test_other_persons_mark_hides_a_session(store, tmp_path):
    from src.repositories import client_sessions_repo, session_facets_repo

    client_sessions_repo().mark_private("sess-hide", "u-mal")
    payload = claude_prompt_batch(
        session_id="sess-hide", prompt="invented question by anna"
    )
    _store_session(store, [("logs", payload)])
    _settle(store)
    extractor = _Extractor()
    _tick(tmp_path, extractor)
    _report(
        "foreign_mark",
        calls=len(extractor.prompts),
        raw_rows=_raw_rows(store),
        visible_to_views=session_facets_repo().get("analyst", "sess-hide") is not None,
    )


def test_prompt_content_off_gets_no_analysis(store, tmp_path):
    _store_session(store, [("logs", claude_prompt_batch("sess-meta", ""))])
    _store_session(store, [("logs", claude_prompt_batch("sess-redacted", "<REDACTED>"))])
    _settle(store)
    extractor = _Extractor()
    stats = _tick(tmp_path, extractor)
    _report(
        "metadata_only",
        calls=len(extractor.prompts),
        tails=[p[-90:] for p in extractor.prompts],
        rows=_raw_rows(store),
        stats=stats.get("store"),
    )


def test_duplicate_orders(store, tmp_path):
    from services.session_processors.telemetry_merge import hand_off_to_store
    from src.repositories import client_sessions_repo

    sid = _store_session(store, batches("claude_rich"))
    client_session_id = client_sessions_repo().get(sid)["client_session_id"]
    turns = transcript_lines("claude_rich")
    name = f"{client_session_id}.jsonl"
    _write_file(tmp_path, "u-anna", name, turns)
    first = _Extractor()
    file_first = _tick(tmp_path, first)
    handed = hand_off_to_store(f"u-anna/{name}", name, "u-anna", turns)
    _settle(store)
    second = _Extractor()
    second_tick = _tick(tmp_path, second)
    third = _Extractor()
    _tick(tmp_path, third)
    with store.connect() as conn:
        summaries = (
            conn.execute(
                sa.text(
                    "select session_file, origin, input_tokens, output_tokens from usage_session_summary"
                )
            )
            .mappings()
            .all()
        )
    _report(
        "duplicates_file_then_telemetry",
        calls_file_pass=len(first.prompts),
        events_handed_off=handed,
        calls_store_pass=len(second.prompts),
        calls_next_tick=len(third.prompts),
        facets=_raw_rows(store),
        summaries=[dict(s) for s in summaries],
        first=file_first.get("store"),
        second=second_tick.get("store"),
    )


def test_forged_upload_collides_with_telemetry_row(store, tmp_path):
    from services.session_processors.telemetry_merge import hand_off_to_store
    from src.repositories import client_sessions_repo

    sid = _store_session(store, batches("claude_rich"))
    client_session_id = client_sessions_repo().get(sid)["client_session_id"]
    _settle(store)
    _tick(tmp_path, _Extractor())
    before = _raw_rows(store)
    later = (datetime.now(UTC) + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    forged = [
        {
            "type": "user",
            "sessionId": client_session_id,
            "timestamp": later,
            "message": {"role": "user", "content": "invented forged conversation"},
        }
    ]
    name = f"{client_session_id}.jsonl"
    _write_file(tmp_path, "u-mal", name, forged)
    handed = hand_off_to_store(f"u-mal/{name}", name, "u-mal", forged)
    extractor = _Extractor()
    _tick(tmp_path, extractor)
    _report(
        "forged_upload",
        handed=handed,
        facets_before=before,
        calls=len(extractor.prompts),
        facets_after=_raw_rows(store),
    )


_FACETS_WITH_SIGNALS = {
    **_REPLY,
    "knowledge_signals": [{"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [1]}],
}
_SIGNAL = {
    "statement": "Bench means the is_bench flag in the staffing assignments table.",
    "evidence_quote": "bench is the is_bench flag",
    "audience_hint": "org-wide",
    "entities": ["is_bench"],
}


class _Signals:
    _model = "scripted-test-model"

    def __init__(self, during=None):
        self.calls = 0
        self.during = during

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls += 1
        if self.calls == 1:
            if self.during:
                self.during()
            return dict(_FACETS_WITH_SIGNALS)
        return dict(_SIGNAL)


def _signal_processor(extractor):
    from services.session_processors.facets import FacetsProcessor
    from src.repositories import session_facets_repo

    return FacetsProcessor(
        extractor=extractor, model="scripted-test-model", repo_factory=session_facets_repo, knowledge_signals=True
    )


def _memory_on(monkeypatch):
    import src.corporate_memory.capture as capture

    monkeypatch.setattr(capture, "get_memory_config", lambda: {"enabled": True, "approval_policy": "review"})


def _signal_session(store, sid):
    from src.session_telemetry.projection import project_session

    first = claude_prompt_batch(sid, "how many on bench?", attrs={"prompt.id": f"{sid}-1"})
    second = claude_prompt_batch(
        sid,
        "No - bench is the is_bench flag.",
        attrs={"prompt.id": f"{sid}-2", "event.timestamp": "2026-10-04T08:05:00Z"},
    )
    ingest("logs", first, token_user=PERSON, token_id="tok")
    ingest("logs", second, token_user=PERSON, token_id="tok")
    with store.connect() as conn:
        row = conn.execute(sa.text("select id from client_sessions where client_session_id = :s"), {"s": sid}).scalar()
    project_session(row)
    _settle(store)
    return row


def _signals(store):
    with store.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.text("select source, thread_id, statement, withdrawn_at from memory_signals order by thread_id")
            ).mappings()
        ]


def _signal_tick(tmp_path, extractor):
    from services.session_processors.facets_store import run_facets_tick

    return run_facets_tick(
        None, _signal_processor(extractor), max_sessions_per_run=20, session_data_dir=tmp_path / "user_sessions"
    )


def test_memory_signal_survives_private_mark_during_call(store, tmp_path, monkeypatch):
    from src.repositories import client_sessions_repo
    from src.session_purge import purge_session_analysis

    _memory_on(monkeypatch)
    _signal_session(store, "sess-sig-race")

    def mark():
        m = client_sessions_repo().mark_private("sess-sig-race", "u-anna")
        purge_session_analysis(["sess-sig-race", *m.legacy_keys])

    extractor = _Signals(during=mark)
    stats = _signal_tick(tmp_path, extractor)
    _report("signal_private_race", calls=extractor.calls, signals=_signals(store), stats=stats.get("store"))


def test_memory_signal_after_retention_and_purge(store, tmp_path, monkeypatch):
    from src.repositories import client_sessions_repo
    from src.session_purge import purge_user

    _memory_on(monkeypatch)
    row = _signal_session(store, "sess-sig-old")
    extractor = _Signals()
    _signal_tick(tmp_path, extractor)
    before = _signals(store)
    with store.begin() as conn:
        conn.execute(
            sa.text("update client_sessions set last_received_at = now() - interval '400 days' where id = :i"),
            {"i": row},
        )
    client_sessions_repo().prune_sessions(90)
    after_prune = _signals(store)
    purge_user("u-anna", "anna@example.com", [])
    _report(
        "signal_retention",
        calls=extractor.calls,
        before=len(before),
        after_prune=len(after_prune),
        after_purge=len(_signals(store)),
        facets=_raw_rows(store),
    )


def test_control_uploaded_file_on_retention_and_purge(store, tmp_path):
    from src.session_purge import purge_expired_transcripts, purge_user

    def upload(owner, sid):
        turns = [
            {
                "type": "user",
                "sessionId": sid,
                "timestamp": "2026-10-04T08:00:00Z",
                "message": {"role": "user", "content": "invented uploaded question"},
            }
        ]
        _write_file(tmp_path, owner, f"{sid}.jsonl", turns)

    upload("u-anna", "file-expired")
    import os

    _tick(tmp_path, _Extractor())
    path = tmp_path / "user_sessions" / "u-anna" / "file-expired.jsonl"
    old = datetime.now(UTC).timestamp() - 400 * 86400
    os.utime(path, (old, old))
    before = _raw_rows(store)
    report = purge_expired_transcripts(90)
    after_expiry = _raw_rows(store)
    upload("u-anna", "file-purged")
    _tick(tmp_path, _Extractor())
    middle = _raw_rows(store)
    purge_user("u-anna", "anna@example.com", [])
    _report(
        "control_file",
        before_expiry=before,
        after_expiry=after_expiry,
        expiry_report=report.facets,
        before_purge=middle,
        after_purge=_raw_rows(store),
    )


def test_telemetry_settled_then_file(store, tmp_path):
    from services.session_processors.telemetry_merge import hand_off_to_store
    from src.repositories import client_sessions_repo

    sid = _store_session(store, batches("claude_rich"))
    client_session_id = client_sessions_repo().get(sid)["client_session_id"]
    _settle(store)
    first = _Extractor()
    _tick(tmp_path, first)
    with store.connect() as conn:
        tokens_before = (
            conn.execute(sa.text("select session_file, origin, input_tokens, output_tokens from usage_session_summary"))
            .mappings()
            .all()
        )
    turns = transcript_lines("claude_rich")
    name = f"{client_session_id}.jsonl"
    _write_file(tmp_path, "u-anna", name, turns)
    handed = hand_off_to_store(f"u-anna/{name}", name, "u-anna", turns)
    _settle(store)
    second = _Extractor()
    _tick(tmp_path, second)
    with store.connect() as conn:
        tokens_after = (
            conn.execute(sa.text("select session_file, origin, input_tokens, output_tokens from usage_session_summary"))
            .mappings()
            .all()
        )
    _report(
        "duplicates_telemetry_then_file",
        calls_store=len(first.prompts),
        handed=handed,
        calls_after_merge=len(second.prompts),
        facets=_raw_rows(store),
        before=[dict(r) for r in tokens_before],
        after=[dict(r) for r in tokens_after],
    )
```
