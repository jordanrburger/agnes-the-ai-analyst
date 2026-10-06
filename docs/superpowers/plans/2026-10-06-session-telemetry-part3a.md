# Session Telemetry, Part 3a: telemetry sessions in today's overviews (implementation plan)

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to carry out this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Sessions stored by the OTLP endpoint (Parts 1 and 2) show up in the session overviews that exist today: the admin list, KPIs, facets, the transcript viewer, download, search, an owner's own list and the CLI. Each shows its source, client, identity and subagent tokens. How an uploaded file is processed does not change. Merging a session that arrives both as telemetry and as a file is Part 3b.

**Architecture:** A LIGHT-lane worker job, `client-session-projection`, reads one stored session. It rebuilds transcript lines with `legacy_turns(...)` and runs the existing `iter_events` / `compute_summary` / `iter_turn_usage` over them. Then, in one Postgres transaction that holds the session row lock and checks the session `revision`, it fully replaces that session's rows in `usage_session_summary`, `usage_events` and `usage_turns`, keyed by `client_sessions.legacy_key`. The job is queued after an OTLP request commits, after an admin assigns or unassigns an identity, and after a usage reprocess. A queue guard keeps at most one *queued* job per session and does not dedupe against a *running* job, so no update is lost. Unassigned sessions are written with `username = NULL` and `user_id = NULL`, which every user count skips. Deleting a store session deletes its projected rows in the same transaction. The list, KPIs, facets, viewer, download and search gain a source dimension and fall back to the store.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy and Alembic on Postgres, the worker job queue (`app/worker`), the Jinja page `admin_sessions.html`, typer CLI, pytest (`tests/db_pg` integration fixtures).

**Spec:** `docs/superpowers/specs/2026-10-03-session-telemetry-ingest-design.md`, sections "Projection into today's overviews", "Source, client and identity in the overviews", "Reading a session that has no file" and "Retention and deletion". Where this plan differs from the spec or from `docs/superpowers/plans/2026-10-04-session-telemetry-ingest-part3.md`, the user decisions of 2026-10-06 apply: split into 3a/3b; unassigned sessions listed but not counted as users; deleting a store session deletes its projected rows; key `telemetry/<client_session_id>.jsonl`.

**Executor note:** code blocks are the intended shape, written against the code as of 2026-10-06. Before applying one, read the target function and keep its real names/signatures; where a snippet and the code disagree on an existing name, the code wins and the intent of the snippet stays. All paths are relative to the worktree root; `≈` line numbers are approximate — find the named symbol.

---

## Global Constraints

- **The file path is untouched.** `UsageProcessor.process_session`, `UsageProcessor._record_turns`, `UsageTurnsPgRepository.supersede_for_session_file` and the DuckDB `UsageRepository.upsert_summary` keep their behaviour. The only edits on that path: moving the event-row loop (`services/session_processors/usage.py` ≈79-119) into `usage_lib.usage_event_rows`, and moving the body of `UsagePgRepository.upsert_events` / `upsert_summary` into a shared private helper plus an `_in(conn, …)` sibling. The golden snapshot in Task 1 pins every one of these byte for byte.
- **Projected key:** `telemetry/<client_session_id>.jsonl` when the id matches `^[A-Za-z0-9._-]{1,150}$` and does not start with `chat-`; otherwise `telemetry/<sha256(client_session_id)[:32]>.jsonl`. If taken by another session: `telemetry/<sha256(client + ":" + client_session_id)[:32]>.jsonl`. Stored once in `client_sessions.legacy_key`.
- **`origin`:** the projection writes `"telemetry"`. The file path never sends the key. `upsert_summary` keeps the stored value: `COALESCE(EXCLUDED.origin, usage_session_summary.origin)`.
- **Unassigned sessions:** `usage_session_summary.username = NULL` and `user_id = NULL`, `usage_turns.user_id = NULL`, and **no** `usage_events` rows. If the owner's user row is missing, `username = NULL` and `user_id` is the owner id. Rows with a NULL username never count as a user.
- **Job:** kind `client-session-projection`, LIGHT lane, `lease_seconds=_DEFAULT_LIGHT_LEASE_S`, `retry_in_seconds=300`, `run_after = now + 30 s`, `max_attempts=job_max_attempts(KIND)`. No idempotency key; a guard allows at most one *queued* job per session (never dedupes against a *running* one). Payload `{"session_id": <client_sessions.id>}`. Audit posture `"job.run"`.
- **Projection loop:** at most 3 build-and-write attempts. Each write is one transaction opened with `SELECT revision … FOR UPDATE` on `client_sessions`; it writes only when the revision is unchanged and ends with `projected_revision = revision`.
- **Alembic revision:** next free number after the latest in `migrations/versions` (was `0201_bigquery_enforcement_epoch` (the head after main moved) on 2026-10-06 → `0211_session_projection_cols`, ≤ 32 chars), appended to `migrations/shipped_revision_ids.txt`. Adds `usage_session_summary.origin` (String, nullable), drops `NOT NULL` on `usage_session_summary.username`, adds `usage_turns.agent` (String, nullable), adds `client_sessions.projected_revision` (BigInteger, nullable). No index, no `src/db.py` step.
- **Source vocabulary:** filter values `chat | cli | upload | telemetry` (pattern defined once in `src/session_listing.py`); row field `source` `chat | upload | telemetry`; `client` `claude_code | codex | chat | null`; `identity` `verified | claimed | assigned | unassigned`; `subagent_tokens` int on telemetry rows, null otherwise.
- **DuckDB frozen pair, maintenance edits only:** `UsageRepository._sessions_where`: `upload` behaves as `cli`, `telemetry` matches nothing (`1 = 0`). `REAL_SESSION_PREDICATE` gains `AND username IS NOT NULL` in all four copies (no-op on DuckDB).
- No comments in added or changed lines. One changelog fragment. User docs and `GLOSSARY.md` change in the same PR.

## Review Focus

1. **The file path drifts** — pinned in Task 1 (`test_the_file_path_writes_exactly_the_golden_rows`, `test_the_shared_helper_builds_the_rows_the_file_path_always_built`) and Task 3 (`test_processing_a_file_twice_keeps_every_row_and_sets_no_origin_or_agent`).
2. **A lost update** — telemetry arriving while a projection runs is never projected. Pinned in Task 5 (`test_telemetry_arriving_while_a_projection_runs_queues_another`, `test_a_revision_that_moves_during_the_build_is_projected_before_the_job_ends`).
3. **An unassigned session counts as a user** — pinned in Task 6 (`tests/db_pg/test_unassigned_sessions_pg.py`) and Task 5 (`test_an_unassigned_session_is_listed_without_a_user_and_moves_on_assignment`).
4. **A deleted session lingers or comes back** — pinned in Task 4 (`test_prune_deletes_the_projected_rows_of_the_sessions_it_removes`, `test_purge_owner_deletes_the_projected_rows_of_the_owners_sessions`) and Task 5 (`test_a_session_deleted_during_projection_leaves_no_rows`).
5. **Stale rows after a re-projection** — pinned in Task 3 (`test_replace_for_session_file_in_removes_rows_the_new_set_lacks_whatever_their_version`) and Task 5 (`test_a_re_projection_leaves_no_row_the_session_no_longer_produces`).

## File Structure

| File | Responsibility |
|---|---|
| `services/session_processors/usage_lib.py` | (modify) `usage_event_rows(...)`: the one event-row builder |
| `services/session_processors/usage.py` | (modify) the event-row loop becomes a call to `usage_event_rows` |
| `src/session_telemetry/claude_code.py` | (modify) subagent name on span tool events; `attrs["agent_id"]` |
| `src/session_telemetry/legacy_turns.py` | (modify) `client` keyword, `client` and `agent` on lines, a current line per agent, id-to-name normalization |
| `migrations/versions/0211_session_projection_cols.py`, `migrations/shipped_revision_ids.txt` | (create / modify) the four column changes |
| `src/models/telemetry.py`, `src/models/client_sessions.py` | (modify) model columns |
| `src/repositories/usage_turns_pg.py` | (modify) `agent` column, `replace_for_session_file_in`, `session_facts` |
| `src/repositories/usage_pg.py` | (modify) `origin` in upsert and list, `upsert_summary_in`, `replace_events_in`, source filter and facets, `REAL_SESSION_PREDICATE` |
| `src/repositories/usage.py`, `src/repositories/reports.py`, `src/repositories/reports_pg.py` | (modify) `REAL_SESSION_PREDICATE`; DuckDB `_sessions_where` source branches |
| `src/repositories/client_sessions_pg.py` | (modify) key reservation, projection claim, lookups, `_sessions` assign variants, lifecycle deletes, duplicate guard, content search |
| `src/session_telemetry/projection.py` | (create) `session_file_for`, `build_projection`, `project_session` |
| `app/worker/kinds_client_session_projection.py` | (create) `enqueue_projection(s)`, `run_client_session_projection` |
| `app/worker/kinds.py`, `src/audit_posture.py`, `docs/jobs-classification.md` | (modify) register the kind, posture, docs |
| `app/api/otlp.py`, `app/api/admin_telemetry_ingest.py`, `app/api/admin_usage.py` | (modify) queue projections |
| `src/session_listing.py` | (modify) `SESSION_SOURCES`, `SESSION_SOURCE_PATTERN` |
| `src/session_search.py` | (modify) `snippet_for` |
| `app/api/admin_sessions.py` | (modify) source pattern, row provenance, transcript, download and search fallback |
| `app/web/templates/admin_sessions.html` (or its SPA route), `cli/commands/admin_sessions.py` | (modify) Source column, labels, CLI column and help |
| `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts` | (regenerate) |
| `app/user_docs/admin-guide.md`, `app/user_docs/privacy-and-your-data.md`, `docs/api-reference.md`, `GLOSSARY.md`, `changelog.d/session-telemetry-overviews.md` | docs |

Order: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9.

---

### Task 1: Pin the file path, then extract the shared event-row helper

**Files:**
- Create: `tests/db_pg/test_usage_file_path_golden_pg.py`, `tests/fixtures/sessions/usage_file_path_golden.json` (generated), `tests/test_usage_event_rows.py`
- Modify: `services/session_processors/usage_lib.py`, `services/session_processors/usage.py`

**Interfaces:**
- Consumes: `UsageProcessor().process_session(path, username, session_key, None, *, user_id)` (`services/session_processors/usage.py` ≈59); `iter_events(turns)`; `MarketplaceItemLookup().resolve(event) -> (source, parent_plugin, local, type)`; `services.session_pipeline.lib.parse_jsonl(path)`; fixture `pg_engine_with_schema`.
- Produces: `usage_event_rows(events, *, session_id: str, session_file: str, username: str | None, user_id: str | None, lookup) -> list[dict]` in `usage_lib`.

- [ ] **Step 1: Write the golden test (no code change yet)** — `tests/db_pg/test_usage_file_path_golden_pg.py`:

```python
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "fixtures" / "sessions" / "usage_file_path_golden.json"
CHAT_ID = "c0ffee00-0000-4000-8000-000000000001"
_COPIES = {
    "u1/claude-rich.jsonl": ROOT / "fixtures" / "session_telemetry" / "claude_rich" / "transcript.jsonl",
    "u1/claude-subagent.jsonl": ROOT / "fixtures" / "session_telemetry" / "claude_subagent_tool" / "transcript.jsonl",
    "u1/codex-rollout.jsonl": ROOT / "fixtures" / "codex" / "rollout-turns.jsonl",
    "u1/usage-mixed.jsonl": ROOT / "fixtures" / "sessions" / "usage" / "mixed.jsonl",
}
_EVENT_COLUMNS = (
    "id", "session_id", "session_file", "username", "user_id", "event_uuid", "parent_uuid", "event_type",
    "tool_name", "skill_name", "subagent_type", "command_name", "is_error", "source", "ref_id", "model", "cwd",
    "occurred_at", "processor_version", "friction_tags",
)
_SUMMARY_COLUMNS = (
    "session_file", "session_id", "username", "user_id", "started_at", "ended_at", "active_seconds",
    "wall_seconds", "user_messages", "assistant_messages", "tool_calls", "tool_errors", "skill_invocations",
    "subagent_dispatches", "mcp_calls", "slash_commands", "distinct_tools", "distinct_skills", "primary_model",
    "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens", "processor_version",
)
_TURN_COLUMNS = (
    "session_file", "session_id", "user_id", "surface", "turn_uuid", "parent_uuid", "model", "input_tokens",
    "output_tokens", "cache_read_tokens", "cache_creation_tokens", "occurred_at", "processor_version",
)


@pytest.fixture
def pg_instance(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import use_pg

    assert use_pg()
    yield pg_engine_with_schema
    db_pg.dispose()


def _chat_lines() -> list[dict]:
    base = {"sessionId": CHAT_ID, "parentUuid": None}
    return [
        {**base, "type": "user", "uuid": "c-u1", "timestamp": "2026-10-01T09:00:00.000Z",
         "message": {"role": "user", "content": "hello"}},
        {**base, "type": "assistant", "uuid": "c-a1", "parentUuid": "c-u1", "timestamp": "2026-10-01T09:00:04.000Z",
         "message": {"role": "assistant", "model": "claude-opus-5", "content": [{"type": "text", "text": "hi"}],
                     "usage": {"input_tokens": 7, "output_tokens": 9}}},
    ]


def _process_all(tmp_path: Path) -> None:
    from services.session_processors.usage import UsageProcessor

    user_dir = tmp_path / "user_sessions" / "u1"
    user_dir.mkdir(parents=True, exist_ok=True)
    sources: list[tuple[str, Path]] = []
    for key, source in _COPIES.items():
        target = tmp_path / "user_sessions" / key
        target.write_text(source.read_text())
        sources.append((key, target))
    chat = user_dir / f"chat-{CHAT_ID}.jsonl"
    chat.write_text("\n".join(json.dumps(line) for line in _chat_lines()) + "\n")
    sources.append((f"u1/chat-{CHAT_ID}.jsonl", chat))
    for key, path in sources:
        UsageProcessor().process_session(path, "alice@example.com", key, None, user_id="u1")


def _rows(engine, table: str, columns: tuple[str, ...], order: str) -> list[dict]:
    with engine.connect() as conn:
        result = conn.execute(sa.text(f"SELECT {', '.join(columns)} FROM {table} ORDER BY {order}")).mappings().all()
    return [dict(r) for r in result]


def _snapshot(engine) -> dict:
    return json.loads(
        json.dumps(
            {
                "usage_events": _rows(engine, "usage_events", _EVENT_COLUMNS, "session_file, id"),
                "usage_session_summary": _rows(engine, "usage_session_summary", _SUMMARY_COLUMNS, "session_file"),
                "usage_turns": _rows(engine, "usage_turns", _TURN_COLUMNS, "session_file, turn_uuid"),
            },
            default=str,
            sort_keys=True,
        )
    )


@pytest.mark.skipif(os.environ.get("AGNES_WRITE_USAGE_GOLDEN") != "1", reason="writes the golden snapshot on request")
def test_write_the_golden_snapshot(pg_instance, tmp_path):
    _process_all(tmp_path)
    GOLDEN.write_text(json.dumps(_snapshot(pg_instance), indent=1, sort_keys=True) + "\n")


def test_the_file_path_writes_exactly_the_golden_rows(pg_instance, tmp_path):
    _process_all(tmp_path)
    snapshot = _snapshot(pg_instance)
    assert snapshot["usage_events"] and snapshot["usage_turns"] and len(snapshot["usage_session_summary"]) == 5
    assert snapshot == json.loads(GOLDEN.read_text())
```

Verify every fixture path in `_COPIES` exists; substitute the closest existing fixture of the same kind (Claude transcript with tools, Claude with a subagent, Codex rollout, mixed usage) if one does not. Verify the column lists against the tables (drop columns that do not exist, e.g. `friction_tags`).

- [ ] **Step 2: Generate the snapshot on the unchanged code, twice, and diff** (must be identical; if a value changes between runs, drop the fixture carrying it):

```bash
source .venv/bin/activate
AGNES_WRITE_USAGE_GOLDEN=1 .venv/bin/pytest tests/db_pg/test_usage_file_path_golden_pg.py -k write -q
cp tests/fixtures/sessions/usage_file_path_golden.json "$TMPDIR/golden-1.json"
AGNES_WRITE_USAGE_GOLDEN=1 .venv/bin/pytest tests/db_pg/test_usage_file_path_golden_pg.py -k write -q
diff "$TMPDIR/golden-1.json" tests/fixtures/sessions/usage_file_path_golden.json
```

- [ ] **Step 3: Run the comparer** — `.venv/bin/pytest tests/db_pg/test_usage_file_path_golden_pg.py -q` → PASS.
- [ ] **Step 4: Commit:** `test(usage): pin the rows the session file path writes`

- [ ] **Step 5: Write the failing helper test** — `tests/test_usage_event_rows.py`. `_reference_rows` is a faithful copy of the CURRENT loop in `services/session_processors/usage.py` (≈79-119): same keys, same order, same id formula (read it first). It compares, over every existing fixture transcript (Claude usage fixtures under `tests/fixtures/sessions/usage/`, the session_telemetry `transcript.jsonl` files, Codex rollouts), `json.dumps(usage_event_rows(...), default=str) == json.dumps(_reference_rows(...), default=str)` with a stub lookup:

```python
class _Lookup:
    def resolve(self, event):
        ident = event.skill_name or event.subagent_type or event.command_name or ""
        if ident.startswith("myplug:"):
            return ("curated", "myplug", ident.split(":", 1)[1], "skill")
        if ident.startswith("flea:"):
            return ("flea", "", ident.split(":", 1)[1], "skill")
        return ("builtin", "", None, None)


def test_the_shared_helper_builds_the_rows_the_file_path_always_built():
    from services.session_processors.usage_lib import usage_event_rows

    built = 0
    for path in FIXTURES:
        events = list(iter_events(parse_jsonl(path)))
        expected = _reference_rows(events, "sess-1", "u1/x.jsonl", "alice@example.com", "u1", _Lookup())
        actual = usage_event_rows(
            events, session_id="sess-1", session_file="u1/x.jsonl", username="alice@example.com", user_id="u1",
            lookup=_Lookup(),
        )
        assert json.dumps(actual, default=str) == json.dumps(expected, default=str), path.name
        built += len(actual)
    assert built > 0
```

- [ ] **Step 6: Run** → FAIL (`ImportError: usage_event_rows`).
- [ ] **Step 7: Implement.** In `usage_lib.py` add `usage_event_rows(...)` whose body is the existing loop moved verbatim (lookup.resolve → `source, parent_plugin`; `ref_id = parent_plugin or None`; `id = sha256(f"{session_id}|{event_uuid or ''}|{tool_id or ''}|{event_type}|{tool_name or ''}|{command_name or ''}")`; `processor_version = USAGE_PROCESSOR_VERSION`; every other key as today). In `usage.py` replace the loop with:

```python
        rows = usage_event_rows(
            events,
            session_id=session_id,
            session_file=session_key,
            username=username,
            user_id=user_id,
            lookup=MarketplaceItemLookup(),
        )
```

Import it; remove imports that became unused. Change nothing else in `usage.py`.

- [ ] **Step 8: Run** → all PASS:

```bash
.venv/bin/pytest tests/test_usage_event_rows.py tests/db_pg/test_usage_file_path_golden_pg.py \
  tests/test_session_processor_usage.py tests/test_session_pipeline.py tests/test_upload_realtime_processing.py \
  tests/test_usage_processor_turns.py tests/db_pg/test_usage_processor_turns_pg.py -q -n 2
```

- [ ] **Step 9: Commit:** `refactor(usage): one builder for usage event rows`

---

### Task 2: Subagent attribution: one name everywhere, per-agent lines, the client marker

**Files:**
- Modify: `src/session_telemetry/claude_code.py`, `src/session_telemetry/legacy_turns.py`
- Test: `tests/test_session_telemetry_claude_code.py`, `tests/test_session_telemetry_legacy_turns.py`

**Interfaces:**
- Produces: every subagent tool event has `agent = <name>` and `attrs["agent_id"] = <id>`; `legacy_turns(rows, *, client_session_id: str, include_agents: bool = True, client: str = "claude_code") -> list[dict]` where every line carries `"client"` and subagent lines carry `"agent"`.

**Breaks-nothing guard:** every existing test in both modules passes unchanged (incl. the summary-equals-file tests).

Measured facts (fixture `claude_subagent_tool`): `claude_code.llm_request` spans carry `query_source_safe='agent.builtin.<name>'` + `agent_id`; the Agent tool span carries `subagent_type` but no `agent_id` and is the GRANDPARENT of the subagent's tool spans (tool → parent `tool.execution` → parent Agent span).

- [ ] **Step 1: Failing tests.** Append to `tests/test_session_telemetry_claude_code.py` (add a `_decoded(name)` helper returning `(log_records, spans)` from the fixture if missing):

```python
def test_a_subagent_has_one_agent_value_on_every_row():
    events = _events("claude_subagent_tool")
    assert {e.agent for e in events if e.agent} == {"general-purpose"}
    tools = [e for e in events if e.kind in ("tool_call", "tool_result") and e.agent]
    assert tools and all(e.attrs.get("agent_id") for e in tools)


def test_without_the_model_call_span_the_dispatching_agent_names_the_subagent():
    _, spans = _decoded("claude_subagent_tool")
    kept = [s for s in spans if s.name != "claude_code.llm_request"]
    assert {e.agent for e in events_from_spans(kept) if e.agent} == {"general-purpose"}


def test_with_neither_span_the_id_stands_in():
    _, spans = _decoded("claude_subagent_tool")
    kept = [s for s in spans if s.name == "claude_code.tool"]
    names = {e.agent for e in events_from_spans(kept) if e.agent}
    assert names and "general-purpose" not in names
```

Append to `tests/test_session_telemetry_legacy_turns.py`:

```python
def _tool_uses(lines):
    return [
        b for t in lines if t["type"] == "assistant" for b in t["message"]["content"] if b.get("type") == "tool_use"
    ]


def test_a_subagents_tool_calls_attach_to_its_own_model_call():
    turns = _telemetry_turns("claude_subagent_tool", include_agents=True)
    agent_lines = [t for t in turns if t.get("agent")]
    assert agent_lines and _tool_uses(agent_lines)
    assert {t.get("agent") for t in turns} == {None, "general-purpose"}
    assert all(b["id"] not in {u["id"] for u in _tool_uses(agent_lines)} for b in _tool_uses([t for t in turns if not t.get("agent")]))


def test_every_line_names_its_client_and_codex_reads_as_codex():
    from services.session_processors.usage import turn_surface

    _, sid, events = events_from_transcript(transcript_lines("codex_multi"))
    turns = legacy_turns(rows_from_events(events, source="file"), client_session_id=sid, client="codex")
    assert turns and all(t["client"] == "codex" for t in turns)
    assert turn_surface(turns) == "codex"
    assert turn_surface(_telemetry_turns("claude_rich", include_agents=True)) == "claude_code"


def test_an_unresolved_agent_id_takes_the_name_another_row_carries():
    events = [
        make_event("claude_code", "s", "u:q", "usage", _at(1), ref="q", model="m", input_tokens=1, agent="general-purpose"),
        make_event("claude_code", "s", "t:1", "tool_call", _at(2), ref="1", tool_name="Bash", agent="a1",
                   attrs={"agent_id": "a1"}),
        make_event("claude_code", "s", "t:2", "tool_call", _at(3), ref="2", tool_name="Read", agent="general-purpose",
                   attrs={"agent_id": "a1"}),
    ]
    turns = legacy_turns(rows_from_events(events, source="telemetry"), client_session_id="s")
    assert {t.get("agent") for t in turns} == {"general-purpose"}
    assert len(_tool_uses(turns)) == 2 and len(turns) == 1
```

(`_at(seconds)` = a fixed UTC datetime + seconds; add if missing. If the fixture's exact counts allow it, also assert the measured numbers of subagent vs main tool uses.)

- [ ] **Step 2: Run** → new tests FAIL.
- [ ] **Step 3: Implement.** In `claude_code.py`, add above `events_from_spans`:

```python
_BUILTIN_AGENT = "agent.builtin."


def _builtin_name(value: Any) -> str | None:
    if isinstance(value, str) and value.startswith(_BUILTIN_AGENT):
        return as_id(value[len(_BUILTIN_AGENT) :])
    return None


def _agent_names(spans: list[Span]) -> dict[str, str]:
    by_id = {s.span_id: s for s in spans if s.span_id}
    names: dict[str, str] = {}
    for s in spans:
        agent_id = as_id(s.attrs.get("agent_id"))
        if s.name != "claude_code.tool" or not agent_id:
            continue
        parent = by_id.get(s.parent_span_id)
        dispatch = by_id.get(parent.parent_span_id) if parent else None
        name = as_id(dispatch.attrs.get("subagent_type")) if dispatch else None
        if name:
            names.setdefault(agent_id, name)
    for s in spans:
        agent_id = as_id(s.attrs.get("agent_id"))
        if s.name != "claude_code.llm_request" or not agent_id:
            continue
        name = as_id(s.attrs.get("agent.name")) or _builtin_name(s.attrs.get("query_source_safe"))
        if name:
            names[agent_id] = name
    return names
```

In `events_from_spans`: compute `names = _agent_names(spans)` after the span filter; where the tool events get `agent`, use `agent_id = as_id(a.get("agent_id"))`, `agent = names.get(agent_id, agent_id) if agent_id else None`, `marker = {"agent_id": agent_id} if agent_id else {}`; pass `attrs={**attrs, **marker}` to the `tool_call` event and `attrs=marker` to the `tool_result` event.

In `legacy_turns.py` add:

```python
def _named_agents(rows: Sequence[Mapping[str, Any]]) -> Sequence[Mapping[str, Any]]:
    names: dict[str, str] = {}
    for row in rows:
        agent_id = (row.get("attrs") or {}).get("agent_id")
        if agent_id and row.get("agent") and row["agent"] != agent_id:
            names[agent_id] = row["agent"]
    if not names:
        return rows
    return [{**row, "agent": names[row["agent"]]} if row.get("agent") in names else row for row in rows]
```

and change `legacy_turns`: new keyword `client: str = "claude_code"`; first statement `rows = _named_agents(rows)`; the single "current assistant line" becomes `current: dict[str | None, dict] = {}` keyed by `row.get("agent")` (set in the `usage` branch for every agent, read by `response`/`thinking` fallback and by `tool_call` as `current.get(agent)`); every line built by the base-line helper gets `"client": client` and, when the row has one, `"agent"`. Adapt to the function's real variable names.

- [ ] **Step 4: Run** → all PASS:

```bash
.venv/bin/pytest tests/test_session_telemetry_claude_code.py tests/test_session_telemetry_legacy_turns.py \
  tests/test_session_telemetry_codex.py tests/test_session_telemetry_events.py tests/test_session_telemetry_transcript.py \
  tests/db_pg/test_session_telemetry_ingest.py -q -n 2
```

- [ ] **Step 5: Commit:** `fix(session-telemetry): one subagent name on every row; subagent tools on their own model call`

---

### Task 3: Columns and Postgres writers for a projection

**Files:**
- Create: `migrations/versions/0211_session_projection_cols.py`, `tests/db_pg/test_alembic_0211_session_projection_cols.py`, `tests/db_pg/test_usage_projection_writes_pg.py`
- Modify: `migrations/shipped_revision_ids.txt`, `src/models/telemetry.py`, `src/models/client_sessions.py`, `src/repositories/usage_turns_pg.py`, `src/repositories/usage_pg.py`, `tests/db_pg/test_usage_turns_repo.py`, `tests/db_pg/test_usage_file_path_golden_pg.py` (and `connectors/internal/access.py` column descriptions only if a guard requires them)

**Interfaces (produces):**
- `UsagePgRepository.upsert_summary_in(conn, summary: dict, *, processor_version: int) -> None`
- `UsagePgRepository.replace_events_in(conn, session_file: str, rows: list[dict], *, processor_version: int) -> int`
- `UsageTurnsPgRepository.replace_for_session_file_in(conn, session_file: str, rows, *, surface: str, user_id: str | None = None) -> dict` with `{"inserted", "removed", "elsewhere"}`
- columns `usage_session_summary.origin`, `usage_turns.agent`, `client_sessions.projected_revision`; `usage_session_summary.username` nullable.

- [ ] **Step 1: Failing tests.**

Append to `tests/db_pg/test_usage_file_path_golden_pg.py`:

```python
def _count(engine, sql: str) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.text(sql)).scalar_one()


def test_processing_a_file_twice_keeps_every_row_and_sets_no_origin_or_agent(pg_instance, tmp_path):
    _process_all(tmp_path)
    first = _snapshot(pg_instance)
    _process_all(tmp_path)
    assert _snapshot(pg_instance) == first == json.loads(GOLDEN.read_text())
    assert _count(pg_instance, "SELECT count(*) FROM usage_session_summary WHERE origin IS NOT NULL") == 0
    assert _count(pg_instance, "SELECT count(*) FROM usage_turns WHERE agent IS NOT NULL") == 0
    assert _count(pg_instance, "SELECT count(*) FROM usage_session_summary WHERE username IS NULL") == 0
```

Append to `tests/db_pg/test_usage_turns_repo.py` (its `repo` fixture and `_turn(**over)` helper; extend `_turn` to pass `agent`):

```python
def test_a_turn_row_keeps_its_agent(repo):
    repo.insert_batch([_turn(turn_uuid="t1", agent="general-purpose"), _turn(turn_uuid="t2")])
    agents = {r["turn_uuid"]: r["agent"] for r in repo.list_for_session_file("u1/s1.jsonl")}
    assert agents == {"t1": "general-purpose", "t2": None}


def test_replace_for_session_file_in_removes_rows_the_new_set_lacks_whatever_their_version(repo, pg_engine_with_schema):
    repo.insert_batch([_turn(turn_uuid="t1", processor_version=99), _turn(turn_uuid="t2", processor_version=99)])
    with pg_engine_with_schema.begin() as conn:
        written = repo.replace_for_session_file_in(
            conn, "u1/s1.jsonl", [_turn(turn_uuid="t1", input_tokens=7, agent="general-purpose")],
            surface="claude_code", user_id="u1",
        )
    rows = repo.list_for_session_file("u1/s1.jsonl")
    assert [(r["turn_uuid"], r["input_tokens"], r["agent"]) for r in rows] == [("t1", 7, "general-purpose")]
    assert written == {"inserted": 1, "removed": 2, "elsewhere": []}


def test_replace_for_session_file_in_keeps_a_turn_another_session_of_the_user_holds(repo, pg_engine_with_schema):
    repo.insert_batch([_turn(session_file="u1/a.jsonl", turn_uuid="t1")])
    with pg_engine_with_schema.begin() as conn:
        written = repo.replace_for_session_file_in(
            conn, "telemetry/s.jsonl",
            [_turn(session_file="telemetry/s.jsonl", turn_uuid="t1"), _turn(session_file="telemetry/s.jsonl", turn_uuid="t2")],
            surface="claude_code", user_id="u1",
        )
    assert written["elsewhere"] == ["t1"]
    assert [r["turn_uuid"] for r in repo.list_for_session_file("telemetry/s.jsonl")] == ["t2"]
    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/a.jsonl")] == ["t1"]


def test_replace_for_session_file_in_rolls_back_with_the_callers_transaction(repo, pg_engine_with_schema):
    repo.insert_batch([_turn(turn_uuid="t1")])
    with pytest.raises(RuntimeError):
        with pg_engine_with_schema.begin() as conn:
            repo.replace_for_session_file_in(conn, "u1/s1.jsonl", [], surface="claude_code")
            raise RuntimeError("abort")
    assert [r["turn_uuid"] for r in repo.list_for_session_file("u1/s1.jsonl")] == ["t1"]
```

`tests/db_pg/test_usage_projection_writes_pg.py`:

```python
from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa


@pytest.fixture
def usage(pg_engine_with_schema):
    from src.repositories.usage_pg import UsagePgRepository

    return UsagePgRepository(pg_engine_with_schema)


def _summary(**over) -> dict:
    row = {"session_file": "telemetry/s1.jsonl", "session_id": "s1", "username": "a@x", "user_id": "u1",
           "started_at": datetime(2026, 10, 5, tzinfo=UTC), "input_tokens": 3}
    row.update(over)
    return row


def _event(event_id: str, session_file: str) -> dict:
    return {"id": event_id, "session_id": "s1", "session_file": session_file, "username": "a@x", "user_id": "u1",
            "event_type": "tool_use", "tool_name": "Bash", "source": "builtin",
            "occurred_at": datetime(2026, 10, 5, tzinfo=UTC)}


def _one(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar()


def test_a_summary_keeps_its_origin_when_a_later_write_sends_none(usage, pg_engine_with_schema):
    usage.upsert_summary(_summary(origin="telemetry"), processor_version=13)
    usage.upsert_summary(_summary(input_tokens=9), processor_version=13)
    assert _one(pg_engine_with_schema, "select origin from usage_session_summary") == "telemetry"
    assert _one(pg_engine_with_schema, "select input_tokens from usage_session_summary") == 9


def test_a_file_summary_has_no_origin(usage, pg_engine_with_schema):
    usage.upsert_summary(_summary(session_file="u1/f.jsonl"), processor_version=13)
    assert _one(pg_engine_with_schema, "select origin from usage_session_summary") is None


def test_a_summary_may_have_no_user(usage, pg_engine_with_schema):
    usage.upsert_summary(_summary(username=None, user_id=None), processor_version=13)
    assert _one(pg_engine_with_schema, "select count(*) from usage_session_summary where username is null") == 1


def test_upsert_summary_in_writes_inside_the_callers_transaction(usage, pg_engine_with_schema):
    with pytest.raises(RuntimeError):
        with pg_engine_with_schema.begin() as conn:
            usage.upsert_summary_in(conn, _summary(origin="telemetry"), processor_version=13)
            raise RuntimeError("abort")
    assert _one(pg_engine_with_schema, "select count(*) from usage_session_summary") == 0


def test_replace_events_in_drops_the_files_stale_rows_and_leaves_others(usage, pg_engine_with_schema):
    usage.upsert_events([_event("stale", "telemetry/s1.jsonl"), _event("other", "u1/f.jsonl")], processor_version=13)
    with pg_engine_with_schema.begin() as conn:
        assert usage.replace_events_in(conn, "telemetry/s1.jsonl", [_event("fresh", "telemetry/s1.jsonl")],
                                       processor_version=13) == 1
    with pg_engine_with_schema.connect() as conn:
        ids = sorted(r[0] for r in conn.execute(sa.text("select id from usage_events")))
    assert ids == ["fresh", "other"]
```

`tests/db_pg/test_alembic_0211_session_projection_cols.py` — follow an existing per-revision alembic test in `tests/db_pg/` (e.g. the wallet scan-cursor one) for config and fixtures: upgrade to the previous revision, assert `origin` absent; upgrade to this one, assert `origin`/`username` nullable on `usage_session_summary`, `agent` nullable on `usage_turns`, `projected_revision` nullable on `client_sessions`; insert one row with NULL username and one with a username; downgrade → `username` NOT NULL again and only the non-NULL row left; upgrade to head.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**

Migration:

```python
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0211_session_projection_cols"
down_revision: str | None = "0205_cs_example_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("usage_session_summary", sa.Column("origin", sa.String(), nullable=True))
    op.alter_column("usage_session_summary", "username", existing_type=sa.String(), nullable=True)
    op.add_column("usage_turns", sa.Column("agent", sa.String(), nullable=True))
    op.add_column("client_sessions", sa.Column("projected_revision", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("client_sessions", "projected_revision")
    op.drop_column("usage_turns", "agent")
    op.execute("DELETE FROM usage_session_summary WHERE username IS NULL")
    op.alter_column("usage_session_summary", "username", existing_type=sa.String(), nullable=False)
    op.drop_column("usage_session_summary", "origin")
```

(Re-check the latest revision first; adjust number and `down_revision`.) Append the id to `migrations/shipped_revision_ids.txt`. Models: `UsageSessionSummary.username` → `Mapped[str | None]`, nullable; add `origin`; `UsageTurn.agent`; `ClientSession.projected_revision` (BigInteger, nullable).

`usage_turns_pg.py`: add `"agent"` to `_INSERT_COLUMNS` and `"agent": None` to `_INSERT_DEFAULTS`; add after `supersede_for_session_file`:

```python
    def replace_for_session_file_in(
        self,
        conn: sa.Connection,
        session_file: str,
        rows: Iterable[dict[str, Any]],
        *,
        surface: str,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        materialized = [dict(r) for r in rows]
        for row in materialized:
            if row.get("session_file") != session_file or not row.get("turn_uuid"):
                raise ValueError(f"every row must carry a 'turn_uuid' and session_file={session_file!r}")
            if row.get("surface", _INSERT_DEFAULTS["surface"]) != surface:
                raise ValueError(f"every row must be on surface {surface!r}")
        elsewhere: set[str] = set()
        if user_id is not None:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"usage_turns:{user_id}"})
            elsewhere = self._recorded_elsewhere(
                conn, session_file, [row["turn_uuid"] for row in materialized], user_id=user_id, surface=surface
            )
        removed = conn.execute(
            sa.text("DELETE FROM usage_turns WHERE session_file = :session_file RETURNING 1"),
            {"session_file": session_file},
        ).fetchall()
        inserted = self._insert(conn, [row for row in materialized if row["turn_uuid"] not in elsewhere])
        return {"inserted": inserted, "removed": len(removed), "elsewhere": sorted(elsewhere)}
```

(Use the same advisory-lock key and `_recorded_elsewhere`/`_insert` signatures that `supersede_for_session_file` uses.)

`usage_pg.py`: move the upsert SQL of `upsert_summary` into a module constant `_SUMMARY_UPSERT_SQL` unchanged except `origin` added to the column list, `:origin` to VALUES and `origin = COALESCE(EXCLUDED.origin, usage_session_summary.origin)` to `DO UPDATE SET`; move the parameter dict into `_summary_params(summary, processor_version)` with one new key `"origin": summary.get("origin")`; then

```python
    def upsert_summary(self, summary: dict, *, processor_version: int) -> None:
        with self._engine.begin() as conn:
            self.upsert_summary_in(conn, summary, processor_version=processor_version)

    def upsert_summary_in(self, conn, summary: dict, *, processor_version: int) -> None:
        conn.execute(sa.text(_SUMMARY_UPSERT_SQL), _summary_params(summary, processor_version))
```

(keep `upsert_summary`'s docstring). Move the `upsert_events` loop verbatim into `_insert_events(conn, rows, processor_version)`; `upsert_events` calls it inside `engine.begin()`; add

```python
    def replace_events_in(self, conn, session_file: str, rows: list[dict], *, processor_version: int) -> int:
        conn.execute(sa.text("DELETE FROM usage_events WHERE session_file = :sf"), {"sf": session_file})
        _insert_events(conn, rows, processor_version)
        return len(rows)
```

- [ ] **Step 4: Run** → all PASS:

```bash
.venv/bin/pytest tests/db_pg/test_usage_file_path_golden_pg.py tests/db_pg/test_usage_turns_repo.py \
  tests/db_pg/test_usage_projection_writes_pg.py tests/db_pg/test_alembic_0211_session_projection_cols.py \
  tests/db_pg/test_alembic_roundtrip.py tests/test_alembic_revision_ratchet.py tests/db_pg/test_startup_revision_check.py \
  tests/db_pg/test_schema_parity.py tests/db_pg/test_usage_contract.py tests/db_pg/test_repo_method_parity.py \
  tests/db_pg/test_usage_processor_turns_pg.py -q -n 2
```

- [ ] **Step 5: Commit:** `feat(usage): origin on summaries, agent on turns, and transactional writers for a projection`

---

### Task 4: Store support: keys, projection claim, assign ids, lifecycle deletes, duplicate guard

**Files:**
- Modify: `src/repositories/client_sessions_pg.py`
- Test: `tests/db_pg/test_client_sessions_pg.py`

**Interfaces (produces, on `ClientSessionsPgRepository`):** `find_by_legacy_key(legacy_key) -> dict | None`; `reserve_legacy_key(session_id, preferred, fallback) -> str | None`; `claim_projection_in(conn, session_id, revision) -> bool`; `mark_projected_in(conn, session_id, revision) -> None`; `forget_projections() -> list[str]`; `owners_by_legacy_key(keys) -> dict[str, dict]`; `assign_identity_sessions(identity_id, user_id, by_user_id) -> list[str] | None`; `unassign_identity_sessions(identity_id) -> list[str] | None`; `search_content(keys, term) -> dict[str, tuple[str, str]]`. Module level: `identity_of(owner_source, owner_user_id) -> str`. Unchanged contracts: `assign_identity -> int | None`, `unassign_identity -> bool`, `purge_owner -> int`, `prune_sessions -> int`. `ingest_status()["duplicate_summaries"]` computed.

**Breaks-nothing guard:** every existing test in `tests/db_pg/test_client_sessions_pg.py`, `tests/db_pg/test_session_telemetry_ingest.py` and `tests/db_pg/test_admin_telemetry_ingest.py` passes unchanged.

- [ ] **Step 1: Failing tests** (append to `tests/db_pg/test_client_sessions_pg.py`; uses `repo`, `T0`, `_turn(sid)`; include `session_annotations` in `_projected`/`_projected_count` only if that table has a `session_file` column — check `src/models`):

```python
def _projected(engine, key: str) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("insert into usage_session_summary (session_file, session_id, username, processor_version) "
                             "values (:k, 's', 'a@x', 13)"), {"k": key})
        conn.execute(sa.text("insert into usage_turns (id, session_file, turn_uuid) values (:i, :k, 't1')"),
                     {"i": f"turn-{key}", "k": key})
        conn.execute(sa.text("insert into usage_events (id, session_id, session_file, username, event_type, source, "
                             "occurred_at, processor_version) values (:i, 's', :k, 'a@x', 'tool_use', 'builtin', now(), 13)"),
                     {"i": f"event-{key}", "k": key})


def _projected_count(engine, key: str) -> int:
    with engine.connect() as conn:
        return sum(
            conn.execute(sa.text(f"select count(*) from {t} where session_file = :k"), {"k": key}).scalar_one()
            for t in ("usage_session_summary", "usage_turns", "usage_events")
        )


def test_a_legacy_key_is_reserved_once_and_falls_back_when_taken(repo):
    repo.append(_turn("k1"), source="telemetry", received_at=T0)
    repo.append(_turn("k2"), source="telemetry", received_at=T0)
    one, two = repo.find("claude_code", "k1")["id"], repo.find("claude_code", "k2")["id"]
    assert repo.reserve_legacy_key(one, "telemetry/k.jsonl", "telemetry/f1.jsonl") == "telemetry/k.jsonl"
    assert repo.reserve_legacy_key(one, "telemetry/other.jsonl", "telemetry/f9.jsonl") == "telemetry/k.jsonl"
    assert repo.reserve_legacy_key(two, "telemetry/k.jsonl", "telemetry/f2.jsonl") == "telemetry/f2.jsonl"
    assert repo.find_by_legacy_key("telemetry/f2.jsonl")["id"] == two
    assert repo.find_by_legacy_key("telemetry/none.jsonl") is None
    assert repo.reserve_legacy_key("gone", "telemetry/x.jsonl", "telemetry/y.jsonl") is None


def test_a_projection_claim_holds_only_for_the_revision_it_read(repo, pg_engine_with_schema):
    repo.append(_turn("c1"), source="telemetry", received_at=T0)
    session = repo.find("claude_code", "c1")
    with pg_engine_with_schema.begin() as conn:
        assert repo.claim_projection_in(conn, session["id"], session["revision"]) is True
        repo.mark_projected_in(conn, session["id"], session["revision"])
    with pg_engine_with_schema.begin() as conn:
        assert repo.claim_projection_in(conn, session["id"], session["revision"] - 1) is False
        assert repo.claim_projection_in(conn, "gone", 0) is False
    assert repo.get(session["id"])["projected_revision"] == session["revision"]
    assert repo.forget_projections() == [session["id"]]
    assert repo.get(session["id"])["projected_revision"] is None


def test_assignment_returns_the_sessions_it_moved(repo, pg_engine_with_schema):
    from src.repositories.client_sessions_pg import Owner
    from src.session_telemetry.ownership import ClientIdentity

    with pg_engine_with_schema.begin() as conn:
        identity, _ = repo.upsert_identity_in(conn, ClientIdentity("install", "i-1"), T0)
    repo.append(_turn("a1"), source="telemetry", owner=Owner(None, None, identity), received_at=T0)
    sid = repo.find("claude_code", "a1")["id"]
    assert repo.assign_identity_sessions(identity, "u-1", "u-admin") == [sid]
    assert repo.assign_identity_sessions(identity, "u-1", "u-admin") == []
    assert repo.unassign_identity_sessions(identity) == [sid]
    assert repo.assign_identity_sessions("nope", "u-1", "u-admin") is None
    assert repo.unassign_identity_sessions("nope") is None


def test_prune_deletes_the_projected_rows_of_the_sessions_it_removes(repo, pg_engine_with_schema):
    repo.append(_turn("dead"), source="telemetry", received_at=datetime(2026, 10, 1, tzinfo=UTC))
    repo.append(_turn("live"), source="telemetry", received_at=T0)
    for name in ("dead", "live"):
        repo.reserve_legacy_key(repo.find("claude_code", name)["id"], f"telemetry/{name}.jsonl", f"telemetry/x-{name}.jsonl")
        _projected(pg_engine_with_schema, f"telemetry/{name}.jsonl")
    _projected(pg_engine_with_schema, "u1/upload.jsonl")
    assert repo.prune_sessions(1, now=T0) == 1
    assert _projected_count(pg_engine_with_schema, "telemetry/dead.jsonl") == 0
    assert _projected_count(pg_engine_with_schema, "telemetry/live.jsonl") == 3
    assert _projected_count(pg_engine_with_schema, "u1/upload.jsonl") == 3


def test_purge_owner_deletes_the_projected_rows_of_the_owners_sessions(repo, pg_engine_with_schema):
    from src.repositories.client_sessions_pg import Owner

    repo.append(_turn("p1"), source="telemetry", owner=Owner("u-gone", "token"), received_at=T0)
    repo.append(_turn("p2"), source="telemetry", owner=Owner("u-stays", "token"), received_at=T0)
    for name in ("p1", "p2"):
        repo.reserve_legacy_key(repo.find("claude_code", name)["id"], f"telemetry/{name}.jsonl", f"telemetry/x-{name}.jsonl")
        _projected(pg_engine_with_schema, f"telemetry/{name}.jsonl")
    assert repo.purge_owner("u-gone") == 1
    assert _projected_count(pg_engine_with_schema, "telemetry/p1.jsonl") == 0
    assert _projected_count(pg_engine_with_schema, "telemetry/p2.jsonl") == 3


def test_ingest_status_counts_a_session_that_also_has_an_uploaded_summary(repo, pg_engine_with_schema):
    repo.append(_turn("dup"), source="telemetry", received_at=T0)
    repo.append(_turn("solo"), source="telemetry", received_at=T0)
    repo.reserve_legacy_key(repo.find("claude_code", "solo")["id"], "telemetry/solo.jsonl", "telemetry/x.jsonl")
    with pg_engine_with_schema.begin() as conn:
        for key, sid in (("u1/dup.jsonl", "dup"), ("u1/chat-solo.jsonl", "solo"), ("telemetry/solo.jsonl", "solo")):
            conn.execute(sa.text("insert into usage_session_summary (session_file, session_id, username, processor_version) "
                                 "values (:k, :s, 'a@x', 13)"), {"k": key, "s": sid})
    assert repo.ingest_status()["duplicate_summaries"] == 1


def test_owners_by_legacy_key_and_identity(repo):
    from src.repositories.client_sessions_pg import Owner, identity_of

    repo.append(_turn("o1"), source="telemetry", owner=Owner("u-1", "client"), received_at=T0)
    repo.reserve_legacy_key(repo.find("claude_code", "o1")["id"], "telemetry/o1.jsonl", "telemetry/x.jsonl")
    owners = repo.owners_by_legacy_key(["telemetry/o1.jsonl", "telemetry/none.jsonl"])
    assert owners == {"telemetry/o1.jsonl": {"legacy_key": "telemetry/o1.jsonl", "client": "claude_code",
                                             "owner_user_id": "u-1", "owner_source": "client"}}
    assert identity_of("client", "u-1") == "claimed"
    assert identity_of("token", "u-1") == "verified" and identity_of("upload", "u-1") == "verified"
    assert identity_of("admin", "u-1") == "assigned" and identity_of(None, None) == "unassigned"


def test_search_content_returns_the_first_matching_event_per_session(repo):
    repo.append(_turn("q1"), source="telemetry", received_at=T0)
    repo.reserve_legacy_key(repo.find("claude_code", "q1")["id"], "telemetry/q1.jsonl", "telemetry/x.jsonl")
    assert repo.search_content(["telemetry/q1.jsonl"], "DON") == {"telemetry/q1.jsonl": ("response", "done")}
    assert repo.search_content(["telemetry/q1.jsonl"], "50%_") == {}
    assert repo.search_content([], "done") == {}
```

(Adapt `_turn`'s response content and the prune window semantics to the real module; keep the intent.)

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** in `client_sessions_pg.py`.

Module level:

```python
_PROJECTED_TABLES = ("usage_turns", "usage_events", "usage_session_summary")
_DUPLICATE_SUMMARIES_SQL = (
    "select count(*) from client_sessions s where exists (select 1 from usage_session_summary u "
    "where u.session_file is distinct from s.legacy_key "
    "and regexp_replace(u.session_file, '^.*/', '') is distinct from 'chat-' || u.session_id || '.jsonl' "
    "and (u.session_id = s.client_session_id "
    "or regexp_replace(u.session_file, '^.*/', '') = s.client_session_id || '.jsonl'))"
)


def _delete_projection(conn: Connection, legacy_keys: Sequence[str | None]) -> None:
    keys = [key for key in dict.fromkeys(legacy_keys) if key]
    if not keys:
        return
    for table in _PROJECTED_TABLES:
        conn.execute(sa.text(f"delete from {quote_ident(table)} where session_file = any(:keys)"), {"keys": keys})


def identity_of(owner_source: str | None, owner_user_id: str | None) -> str:
    if owner_user_id is None:
        return "unassigned"
    if owner_source in VERIFIED_SOURCES:
        return "verified"
    if owner_source in CLAIMED_SOURCES:
        return "claimed"
    if owner_source in ASSIGNED_SOURCES:
        return "assigned"
    return "unassigned"
```

(Add `session_annotations` and any other per-session_file table to `_PROJECTED_TABLES` if such tables exist and should go with the session; check what the existing file-session purge deletes.)

Methods:

```python
    def find_by_legacy_key(self, legacy_key: str) -> dict | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("select * from client_sessions where legacy_key = :k"), {"k": legacy_key})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def _legacy_key(self, session_id: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("select legacy_key from client_sessions where id = :id"), {"id": session_id}
            ).scalar()

    def reserve_legacy_key(self, session_id: str, preferred: str, fallback: str) -> str | None:
        for key in (preferred, fallback):
            try:
                with self._engine.begin() as conn:
                    conn.execute(
                        sa.text(
                            "update client_sessions set legacy_key = :k where id = :id and legacy_key is null "
                            "and not exists (select 1 from client_sessions o where o.legacy_key = :k)"
                        ),
                        {"k": key, "id": session_id},
                    )
            except sa.exc.IntegrityError:
                continue
            current = self._legacy_key(session_id)
            if current is not None:
                return current
        return self._legacy_key(session_id)

    def claim_projection_in(self, conn: Connection, session_id: str, revision: int) -> bool:
        current = conn.execute(
            sa.text("select revision from client_sessions where id = :id for update"), {"id": session_id}
        ).scalar()
        return current is not None and current == revision

    def mark_projected_in(self, conn: Connection, session_id: str, revision: int) -> None:
        conn.execute(
            sa.text("update client_sessions set projected_revision = :r where id = :id"),
            {"r": revision, "id": session_id},
        )

    def forget_projections(self) -> list[str]:
        with self._engine.begin() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "update client_sessions set projected_revision = null "
                        "where projected_revision is not null returning id"
                    )
                ).scalars()
            )

    def owners_by_legacy_key(self, legacy_keys: Sequence[str]) -> dict[str, dict]:
        keys = [key for key in dict.fromkeys(legacy_keys) if key]
        if not keys:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "select legacy_key, client, owner_user_id, owner_source from client_sessions "
                        "where legacy_key = any(:keys)"
                    ),
                    {"keys": keys},
                )
                .mappings()
                .all()
            )
        return {row["legacy_key"]: dict(row) for row in rows}

    def search_content(self, legacy_keys: Sequence[str], term: str) -> dict[str, tuple[str, str]]:
        keys = [key for key in dict.fromkeys(legacy_keys) if key]
        if not keys or not term:
            return {}
        pattern = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "select distinct on (s.legacy_key) s.legacy_key, e.kind, e.content from client_sessions s "
                    "join client_session_events e on e.part = s.part and e.session_id = s.id "
                    "where s.legacy_key = any(:keys) and e.content ilike :pattern escape '\\' "
                    "order by s.legacy_key, e.occurred_at, e.rank, e.seq, e.event_key"
                ),
                {"keys": keys, "pattern": pattern},
            ).all()
        return {row.legacy_key: (row.kind, row.content) for row in rows}
```

Assignment: rename the body of `assign_identity` to `assign_identity_sessions` (its session update gets `returning id`; returns `list(...)`, `None` when the identity is not found); `assign_identity` becomes `moved = self.assign_identity_sessions(...); return None if moved is None else len(moved)`. Same for `unassign_identity_sessions`; `unassign_identity` returns `self.unassign_identity_sessions(identity_id) is not None`.

Lifecycle: in `purge_owner`, the session delete returns `id, part, legacy_key`; after deleting events per partition, call `_delete_projection(conn, [row.legacy_key for row in sessions])` in the same transaction (keep the existing lock order: identities first). In `prune_sessions` (and its per-month/per-row helper), every session delete returns `id, legacy_key`; keep the partition logic as is and call `_delete_projection(conn, keys)` in the same transaction. In `ingest_status`, compute `duplicates = conn.execute(sa.text(_DUPLICATE_SUMMARIES_SQL)).scalar_one()` and return it as `"duplicate_summaries"`.

- [ ] **Step 4: Run** → all PASS:

```bash
.venv/bin/pytest tests/db_pg/test_client_sessions_pg.py tests/db_pg/test_session_telemetry_ingest.py \
  tests/db_pg/test_admin_telemetry_ingest.py tests/db_pg/test_session_purge_pg.py tests/test_retention_prune.py -q -n 2
```

- [ ] **Step 5: Commit:** `feat(session-telemetry): store support for projection keys, claims and lifecycle deletes`

---

### Task 5: The projection, its job, and where it is queued

**Files:**
- Create: `src/session_telemetry/projection.py`, `app/worker/kinds_client_session_projection.py`, `tests/db_pg/test_session_projection_pg.py`
- Modify: `app/worker/kinds.py` (shim next to `_run_session_facets`, registration next to the `session-facets` `register_kind`), `src/audit_posture.py` (`JOB_POSTURE`), `app/api/otlp.py`, `app/api/admin_telemetry_ingest.py`, `app/api/admin_usage.py` (`reprocess_usage`), `docs/jobs-classification.md`, `tests/test_worker_kinds.py` (`_ALWAYS_REGISTERED`, `test_lanes_are_correct`), `tests/db_pg/test_otlp_route.py`, `tests/db_pg/test_admin_telemetry_ingest.py`

**Interfaces:**
- Consumes: Task 1 `usage_event_rows`; Task 2 `legacy_turns(..., client=)`; Task 3 `upsert_summary_in`, `replace_events_in`, `replace_for_session_file_in`; Task 4 `reserve_legacy_key`, `claim_projection_in`, `mark_projected_in`, `assign_identity_sessions`, `unassign_identity_sessions`, `forget_projections`; existing `jobs_repo().enqueue(...)` (`src/repositories/jobs_pg.py` ≈97 — read its real parameters; the queue guard below assumes `require_sql`, `require_params`, `lock_key` — if those do not exist, implement "at most one QUEUED job per session, never dedupe against a running one" with the repo's own mechanism and say so), `job_max_attempts` (`app/worker/registry.py`), `users_repo().get_by_id`, `IngestResult.changed_sessions`.
- Produces: `session_file_for(client_session_id) -> str`; `fallback_session_file_for(client, client_session_id) -> str`; `build_projection(session, rows, *, session_file, username, user_id, lookup) -> dict`; `project_session(session_id) -> dict` (`{"session_file", "turns", "events", "skipped": None}` or `{"skipped": "session_gone" | "up_to_date" | "revision_moved", ...}`); `enqueue_projection(session_id) -> bool`; `enqueue_projections(session_ids) -> int` (never raises); `run_client_session_projection(payload) -> dict`.

- [ ] **Step 1: Failing tests.** `tests/db_pg/test_session_projection_pg.py`:

```python
from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from tests.session_telemetry_fixtures import batches

pytestmark = pytest.mark.integration

PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}
SERVICE = {"id": "svc1", "email": "svc@test.com", "kind": "service"}


@pytest.fixture
def pg_factories(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import use_pg, users_repo

    assert use_pg()
    users_repo().create("u-anna", "anna@example.com", "Anna")
    users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    yield pg_engine_with_schema
    db_pg.dispose()


def _ids(engine) -> set[str]:
    with engine.connect() as conn:
        return set(conn.execute(sa.text("select id from client_sessions")).scalars())


def _ingest(engine, name: str, user: dict) -> str:
    before = _ids(engine)
    for signal, body in batches(name):
        ingest(signal, body, token_user=user, token_id="tok")
    (sid,) = _ids(engine) - before
    return sid


def _all(engine, sql: str, **params) -> list:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql), params)]


def test_a_telemetry_session_appears_once_with_its_subagent_tokens(pg_factories):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool", PERSON)
    session = client_sessions_repo().get(sid)
    result = project_session(sid)
    sf = f"telemetry/{session['client_session_id']}.jsonl"
    assert result["session_file"] == sf and result["skipped"] is None
    stored = client_sessions_repo().events(sid)
    expected = sum(r["input_tokens"] or 0 for r in stored if r["kind"] == "usage")
    [(username, user_id, origin, tokens)] = _all(
        pg_factories, "select username, user_id, origin, input_tokens from usage_session_summary")
    assert (username, user_id, origin, tokens) == ("anna@example.com", "u-anna", "telemetry", expected)
    turns = _all(pg_factories, "select agent, surface, user_id, input_tokens from usage_turns where session_file = :sf", sf=sf)
    assert {t[0] for t in turns} == {None, "general-purpose"}
    assert {t[1] for t in turns} == {"claude_code"} and {t[2] for t in turns} == {"u-anna"}
    assert sum(t[3] for t in turns) == expected
    assert _all(pg_factories, "select count(*) from usage_events where session_file = :sf and username = 'anna@example.com'", sf=sf)[0][0] > 0
    assert client_sessions_repo().get(sid)["legacy_key"] == sf


def test_projection_is_idempotent_and_skips_an_unchanged_session(pg_factories):
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    project_session(sid)
    counts = _all(pg_factories, "select (select count(*) from usage_turns), (select count(*) from usage_events), "
                                "(select count(*) from usage_session_summary)")
    assert project_session(sid)["skipped"] == "up_to_date"
    assert _all(pg_factories, "select (select count(*) from usage_turns), (select count(*) from usage_events), "
                              "(select count(*) from usage_session_summary)") == counts


def test_a_re_projection_leaves_no_row_the_session_no_longer_produces(pg_factories):
    from src.repositories import usage_repo, usage_turns_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    sf = project_session(sid)["session_file"]
    usage_turns_repo().insert_batch([{"session_file": sf, "turn_uuid": "stale", "surface": "claude_code"}])
    usage_repo().upsert_events([{"id": "stale-event", "session_id": "x", "session_file": sf, "username": "a@x",
                                 "event_type": "tool_use", "source": "builtin",
                                 "occurred_at": "2026-10-01T00:00:00+00:00"}], processor_version=13)
    with pg_factories.begin() as conn:
        conn.execute(sa.text("update client_sessions set revision = revision + 1 where id = :id"), {"id": sid})
    assert project_session(sid)["skipped"] is None
    assert _all(pg_factories, "select count(*) from usage_turns where turn_uuid = 'stale'") == [(0,)]
    assert _all(pg_factories, "select count(*) from usage_events where id = 'stale-event'") == [(0,)]


def test_an_unassigned_session_is_listed_without_a_user_and_moves_on_assignment(pg_factories):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "codex_basic", SERVICE)
    sf = project_session(sid)["session_file"]
    assert _all(pg_factories, "select username, user_id, origin from usage_session_summary") == [(None, None, "telemetry")]
    assert _all(pg_factories, "select count(*) from usage_events") == [(0,)]
    assert {r[0] for r in _all(pg_factories, "select user_id from usage_turns")} == {None}
    assert {r[0] for r in _all(pg_factories, "select surface from usage_turns")} == {"codex"}
    identity = client_sessions_repo().get(sid)["identity_id"]
    assert client_sessions_repo().assign_identity_sessions(identity, "u-anna", "u-admin") == [sid]
    project_session(sid)
    assert _all(pg_factories, "select username, user_id from usage_session_summary") == [("anna@example.com", "u-anna")]
    assert {r[0] for r in _all(pg_factories, "select user_id from usage_turns where session_file = :sf", sf=sf)} == {"u-anna"}
    assert _all(pg_factories, "select count(*) from usage_events where username = 'anna@example.com'")[0][0] > 0


def _jobs(engine) -> list[tuple[str, str]]:
    rows = _all(engine, "select status, payload_json from jobs where kind = 'client-session-projection' order by status")
    return [(status, json.loads(payload)["session_id"]) for status, payload in rows]


def test_telemetry_arriving_while_a_projection_runs_queues_another(pg_factories):
    from app.worker.kinds_client_session_projection import enqueue_projection

    assert enqueue_projection("s-1") is True
    assert enqueue_projection("s-1") is False
    with pg_factories.begin() as conn:
        conn.execute(sa.text("update jobs set status = 'running' where kind = 'client-session-projection'"))
    assert enqueue_projection("s-1") is True
    assert enqueue_projection("s-2") is True
    assert sorted(_jobs(pg_factories)) == [("queued", "s-1"), ("queued", "s-2"), ("running", "s-1")]


def test_a_revision_that_moves_during_the_build_is_projected_before_the_job_ends(pg_factories, monkeypatch):
    from src.repositories import client_sessions_repo
    from src.session_telemetry import projection

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    real, calls = projection.build_projection, []

    def moving(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            with pg_factories.begin() as conn:
                conn.execute(sa.text("update client_sessions set revision = revision + 1 where id = :id"), {"id": sid})
        return real(*args, **kwargs)

    monkeypatch.setattr(projection, "build_projection", moving)
    assert projection.project_session(sid)["skipped"] is None and len(calls) == 2
    session = client_sessions_repo().get(sid)
    assert session["projected_revision"] == session["revision"]


def test_a_session_deleted_during_projection_leaves_no_rows(pg_factories, monkeypatch):
    from src.repositories import client_sessions_repo
    from src.session_telemetry import projection

    sid = _ingest(pg_factories, "claude_rich", PERSON)
    real = projection.build_projection

    def deleting(*args, **kwargs):
        client_sessions_repo().purge_owner("u-anna")
        return real(*args, **kwargs)

    monkeypatch.setattr(projection, "build_projection", deleting)
    assert projection.project_session(sid) == {"skipped": "session_gone"}
    assert _all(pg_factories, "select (select count(*) from usage_session_summary), (select count(*) from usage_turns), "
                              "(select count(*) from usage_events)") == [(0, 0, 0)]


def test_the_handler_skips_cleanly(pg_factories):
    from app.worker.kinds_client_session_projection import run_client_session_projection

    assert run_client_session_projection({}) == {"skipped": "no_session_id"}
    assert run_client_session_projection({"session_id": "gone"}) == {"skipped": "session_gone"}


@pytest.mark.parametrize(
    ("client_session_id", "expected"),
    [
        ("e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7", "telemetry/e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7.jsonl"),
        ("chat-123", None),
        ("a/b", None),
        ("x" * 151, None),
    ],
)
def test_the_session_key(client_session_id, expected):
    import hashlib

    from src.session_telemetry.projection import session_file_for

    hashed = f"telemetry/{hashlib.sha256(client_session_id.encode()).hexdigest()[:32]}.jsonl"
    assert session_file_for(client_session_id) == (expected or hashed)
```

Also add a test that a usage reprocess (the code path behind `POST /api/admin/telemetry/reprocess` / `reprocess_usage` in `app/api/admin_usage.py` — read how it is invoked) clears projections and re-queues the telemetry session, after which `project_session` writes it again. Verify `users_repo().create` / `create_service_account` signatures.

Append to `tests/db_pg/test_otlp_route.py` (use the module's own client/token/engine fixtures and `_logs_body`/`_post` helpers): a batch that changes a session queues exactly one `client-session-projection` job; with `jobs_repo` in `app.worker.kinds_client_session_projection` monkeypatched to raise, the request still answers 200 and no job is queued.

Append to `tests/db_pg/test_admin_telemetry_ingest.py`: assigning an identity with an unassigned session queues one projection job; after marking jobs done, unassigning (204) queues one again.

Add `"client-session-projection"` to `_ALWAYS_REGISTERED` in `tests/test_worker_kinds.py`, and assert its lane is LIGHT in `test_lanes_are_correct`.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** `src/session_telemetry/projection.py`:

```python
from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any

from services.session_processors.usage_lib import (
    USAGE_PROCESSOR_VERSION,
    MarketplaceItemLookup,
    compute_summary,
    iter_events,
    iter_turn_usage,
    usage_event_rows,
)
from src.repositories import client_sessions_repo, usage_repo, usage_turns_repo, users_repo
from src.session_telemetry.legacy_turns import legacy_turns

ORIGIN = "telemetry"
_KEY_DIR = "telemetry"
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,150}$")
_CHAT_PREFIX = "chat-"
_ATTEMPTS = 3
_TOKEN_COLUMNS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def session_file_for(client_session_id: str) -> str:
    safe = _SAFE_ID.match(client_session_id) and not client_session_id.startswith(_CHAT_PREFIX)
    return f"{_KEY_DIR}/{client_session_id if safe else _digest(client_session_id)}.jsonl"


def fallback_session_file_for(client: str, client_session_id: str) -> str:
    return f"{_KEY_DIR}/{_digest(f'{client}:{client_session_id}')}.jsonl"


def _owner(session: Mapping[str, Any]) -> tuple[str | None, str | None]:
    user_id = session.get("owner_user_id")
    if not user_id:
        return None, None
    user = users_repo().get_by_id(user_id)
    return (user.get("email") if user else None), user_id


def build_projection(
    session: Mapping[str, Any],
    rows: Sequence[Mapping[str, Any]],
    *,
    session_file: str,
    username: str | None,
    user_id: str | None,
    lookup: Any,
) -> dict[str, Any]:
    client_session_id = session["client_session_id"]
    turns = legacy_turns(rows, client_session_id=client_session_id, client=session["client"])
    events = usage_event_rows(
        iter_events(turns),
        session_id=client_session_id,
        session_file=session_file,
        username=username,
        user_id=user_id,
        lookup=lookup,
    )
    summary = compute_summary(turns, events)
    summary.update(
        session_file=session_file,
        session_id=client_session_id,
        username=username,
        user_id=user_id,
        origin=ORIGIN,
    )
    surface = "codex" if session["client"] == "codex" else "claude_code"
    agent_by_uuid = {line.get("uuid"): line.get("agent") for line in turns}
    turn_rows = [
        {
            **turn,
            "session_file": session_file,
            "session_id": client_session_id,
            "user_id": user_id,
            "surface": surface,
            "processor_version": USAGE_PROCESSOR_VERSION,
            "agent": agent_by_uuid.get(turn["turn_uuid"]),
        }
        for turn in iter_turn_usage(turns)
    ]
    return {"summary": summary, "events": events if username else [], "turns": turn_rows, "surface": surface}


def _write(store: Any, session_id: str, revision: int, session_file: str, projection: dict, user_id: str | None) -> dict | None:
    summary = projection["summary"]
    with store.engine.begin() as conn:
        if not store.claim_projection_in(conn, session_id, revision):
            return None
        written = usage_turns_repo().replace_for_session_file_in(
            conn, session_file, projection["turns"], surface=projection["surface"], user_id=user_id
        )
        elsewhere = set(written["elsewhere"])
        for row in projection["turns"]:
            if row["turn_uuid"] in elsewhere:
                for column in _TOKEN_COLUMNS:
                    summary[column] = (summary.get(column) or 0) - (row.get(column) or 0)
        usage = usage_repo()
        usage.replace_events_in(conn, session_file, projection["events"], processor_version=USAGE_PROCESSOR_VERSION)
        usage.upsert_summary_in(conn, summary, processor_version=USAGE_PROCESSOR_VERSION)
        store.mark_projected_in(conn, session_id, revision)
    return written


def project_session(session_id: str) -> dict[str, Any]:
    store = client_sessions_repo()
    for _ in range(_ATTEMPTS):
        session = store.get(session_id)
        if session is None:
            return {"skipped": "session_gone"}
        if session.get("projected_revision") == session["revision"]:
            return {"skipped": "up_to_date", "session_file": session.get("legacy_key")}
        session_file = session["legacy_key"] or store.reserve_legacy_key(
            session_id,
            session_file_for(session["client_session_id"]),
            fallback_session_file_for(session["client"], session["client_session_id"]),
        )
        if session_file is None:
            return {"skipped": "session_gone"}
        username, user_id = _owner(session)
        projection = build_projection(
            session,
            store.events(session_id),
            session_file=session_file,
            username=username,
            user_id=user_id,
            lookup=MarketplaceItemLookup(),
        )
        written = _write(store, session_id, session["revision"], session_file, projection, user_id)
        if written is not None:
            return {
                "session_file": session_file,
                "turns": written["inserted"],
                "events": len(projection["events"]),
                "skipped": None,
            }
    return {"skipped": "revision_moved"}
```

Verify against the code: `compute_summary` / `iter_turn_usage` signatures and the keys they produce (`turn_uuid`, token column names); how the file path sets `uploaded_at`/timestamps on the summary (mirror it; e.g. `uploaded_at = session["first_received_at"]` if the summary has that column); the store's `engine` attribute; how the file path constructs `MarketplaceItemLookup`. The summary's tokens must equal the stored usage events (subagent included) — follow what the file path does for the same lines.

`app/worker/kinds_client_session_projection.py`:

```python
from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from app.worker.registry import job_max_attempts
from src.repositories import RequiresPostgresBackend, jobs_repo

logger = logging.getLogger(__name__)

KIND = "client-session-projection"
DELAY = timedelta(seconds=30)
_NOT_QUEUED = (
    "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :projection_kind AND status = 'queued' "
    "AND payload_json = :projection_payload)"
)


def enqueue_projection(session_id: str) -> bool:
    payload = {"session_id": session_id}
    row = jobs_repo().enqueue(
        KIND,
        payload,
        run_after=datetime.now(UTC) + DELAY,
        max_attempts=job_max_attempts(KIND),
        require_sql=_NOT_QUEUED,
        require_params={"projection_kind": KIND, "projection_payload": json.dumps(payload)},
        lock_key=f"{KIND}:{session_id}",
    )
    return row is not None


def enqueue_projections(session_ids: Iterable[str]) -> int:
    queued = 0
    for session_id in dict.fromkeys(session_ids):
        try:
            queued += enqueue_projection(session_id)
        except Exception:
            logger.warning("session projection: could not queue %s", session_id, exc_info=True)
    return queued


def run_client_session_projection(payload: dict) -> dict:
    session_id = payload.get("session_id")
    if not session_id:
        return {"skipped": "no_session_id"}
    from src.session_telemetry.projection import project_session

    try:
        return project_session(str(session_id))
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
```

(The payload comparison must use exactly the serialization the jobs repo stores — check whether it uses `sort_keys` or a JSONB column and adapt the guard, e.g. `payload_json::jsonb = CAST(:projection_payload AS jsonb)`.)

`app/worker/kinds.py`: add a lazy shim `_run_client_session_projection(payload)` that imports and calls `run_client_session_projection`, and register `JobKind(name="client-session-projection", handler=_run_client_session_projection, lane=LIGHT_LANE, lease_seconds=_DEFAULT_LIGHT_LEASE_S, retry_in_seconds=300)` next to `session-facets`. Add `"client-session-projection": "job.run",` to `JOB_POSTURE` in `src/audit_posture.py`.

`app/api/otlp.py`: import `enqueue_projections`; after the slot is released and `ingest` has returned, `if result.changed_sessions: await run_in_threadpool(enqueue_projections, result.changed_sessions)` (it never raises; the request's status is unaffected).

`app/api/admin_telemetry_ingest.py`: `assign_identity` uses `repo.assign_identity_sessions(...)`, keeps the 404 on `None`, calls `enqueue_projections(moved)`, and reports `len(moved)` as `reowned_sessions` (and in audit params). `unassign_identity` uses `unassign_identity_sessions`, 404 on `None`, then `enqueue_projections(moved)`.

`app/api/admin_usage.py`: add

```python
def _requeue_projections() -> int:
    from app.worker.kinds_client_session_projection import enqueue_projections
    from src.repositories import RequiresPostgresBackend, client_sessions_repo

    try:
        sessions = client_sessions_repo().forget_projections()
    except RequiresPostgresBackend:
        return 0
    return enqueue_projections(sessions)
```

and in `reprocess_usage`, after the rollup rebuild, call it inside `try/except Exception: logger.exception(...)` (continue on failure).

`docs/jobs-classification.md`: add a paragraph: `client-session-projection` (session telemetry) is a queued LIGHT kind with no scheduler row; it is queued by `POST /api/otlp/v1/{signal}` after a request changes a session, by the identity assign/unassign routes, and by the usage reprocess; at most one queued job per session, never deduped against a running one, so telemetry arriving during a run gets a fresh job 30 s later.

- [ ] **Step 4: Run** → all PASS:

```bash
.venv/bin/pytest tests/db_pg/test_session_projection_pg.py tests/db_pg/test_otlp_route.py \
  tests/db_pg/test_admin_telemetry_ingest.py tests/test_worker_kinds.py tests/test_audit_nonhttp_posture.py \
  tests/db_pg/test_session_telemetry_ingest.py tests/db_pg/test_usage_file_path_golden_pg.py -q -n 2
```

(Plus the existing reprocess test file for `admin_usage`, found with `grep -rl reprocess tests | head`.)

- [ ] **Step 5: Commit:** `feat(session-telemetry): project stored sessions into the usage tables`

---

### Task 6: Overviews API: source filter, row provenance, unassigned exclusions

**Files:**
- Create: `tests/db_pg/test_admin_sessions_sources_pg.py`, `tests/db_pg/test_unassigned_sessions_pg.py`
- Modify: `src/session_listing.py`; `app/api/admin_sessions.py` (`source` Query on `/list`, `/search`, `/kpis`; `_SAVED_VIEW_ENUMS`; `_decorate_rows`); `src/repositories/usage_pg.py` (`_SESSION_COLS`, `_sessions_where`, `sessions_facets`, `REAL_SESSION_PREDICATE`); `src/repositories/usage.py` (`_sessions_where`, `REAL_SESSION_PREDICATE`); `src/repositories/reports.py`, `src/repositories/reports_pg.py` (`REAL_SESSION_PREDICATE`); `src/repositories/usage_turns_pg.py` (`session_facts`); `tests/db_pg/test_parity_admin_usage_sessions.py`; `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts`

**Interfaces:**
- Produces: `SESSION_SOURCES = ("chat", "cli", "upload", "telemetry")`, `SESSION_SOURCE_PATTERN = "^(chat|cli|upload|telemetry)$"`; `UsageTurnsPgRepository.session_facts(session_files) -> dict[str, {"codex": bool, "subagent_tokens": int}]`; `/list` and `/search` rows carry `origin`, `source`, `client`, `identity`, `subagent_tokens`.
- Consumes: `identity_of`, `owners_by_legacy_key` (Task 4); `project_session` (Task 5, tests only).

**Breaks-nothing guards:** `tests/db_pg/test_parity_admin_usage_sessions.py` passes on both backends; the new DuckDB assertion: `source=telemetry` returns 0 rows. Existing facet/predicate contract tests (`tests/db_pg/test_usage_contract.py`, `tests/db_pg/test_reports_contract.py`) and `tests/test_admin_sessions_cost_and_source.py`, `tests/test_admin_sessions_saved_view_page.py` pass unchanged (the facets keep reporting exactly `chat`/`cli` when there are no telemetry rows). Grep every read that groups or counts by `username` over `usage_session_summary` (KPIs distinct users, user facets, adoption KPIs/top users, the digest session count) and make sure NULL usernames are excluded (the predicate change covers most; add `username IS NOT NULL` where a NULL group would otherwise appear).

- [ ] **Step 1: Failing tests.**

Append to `tests/db_pg/test_parity_admin_usage_sessions.py` (existing `_seed_summary`, `_h`, `seeded_app_both`):

```python
def test_telemetry_matches_nothing_and_upload_equals_cli_without_telemetry_rows(seeded_app_both):
    from src.repositories import usage_repo

    repo = usage_repo()
    _seed_summary(repo, "alice@test.com/s1.jsonl", "alice@test.com")
    repo.upsert_summary({"session_file": "u-1/chat-c1.jsonl", "session_id": "c1", "username": "alice@test.com",
                         "started_at": datetime.now(timezone.utc)}, processor_version=1)
    client, headers = seeded_app_both["client"], _h(seeded_app_both["admin_token"])

    def total(source):
        r = client.get("/api/admin/sessions/list", headers=headers, params={"source": source})
        assert r.status_code == 200, r.text
        return r.json()["total"]

    assert total("telemetry") == 0
    assert total("upload") == total("cli") == 1
    rows = client.get("/api/admin/sessions/list", headers=headers).json()["rows"]
    assert {(r["source"], r["identity"], r["subagent_tokens"]) for r in rows if r["session_file"].endswith("s1.jsonl")} == {
        ("upload", "verified", None)
    }
```

`tests/db_pg/test_unassigned_sessions_pg.py`: seed two summaries through `UsagePgRepository.upsert_summary` — `u1/a.jsonl` with username `a@x`, and `telemetry/b.jsonl` with `username=None`, `user_id=None`, `origin="telemetry"` (both with `started_at=now`, `ended_at=now`, `active_seconds=10`, `tool_calls=1`, `primary_model="claude-x"`, `input_tokens=5`). Assert: session KPIs list 2 sessions but 1 distinct user; the user facet lists only `a@x`; adoption KPIs/top users count one user and skip the NULL row; the reports digest session count (`ReportsPgRepository`) counts 1. Use the real method names (read `usage_pg.py` / `reports_pg.py`).

`tests/db_pg/test_admin_sessions_sources_pg.py`: build a seeded PG admin client (`tests/db_pg/_parity_sweep_util.build_seeded_client` or the module's usual fixture), ingest `claude_rich` with a person token user (an existing seeded analyst) and `codex_basic` with a created service account, `project_session` every stored session, then add an uploaded summary `analyst1/up-1.jsonl` (with one `usage_turns` row `surface="codex"`) and a chat summary `analyst1/chat-c1.jsonl`. Assert:
- `/list` rows: the Claude telemetry row is `("telemetry", "verified", <analyst e-mail>)` with `subagent_tokens` equal to the sum of its agent turns' tokens; the Codex telemetry row is `("telemetry", "unassigned", None, 0)`; the upload row is `("upload", "codex", "verified", None)`; the chat row is `("chat", "chat", "verified")`.
- Filter totals: `telemetry` 2, `upload` 1, `chat` 1, `cli` 3.
- `/kpis`: 4 sessions, 1 distinct user. `/facets` sources `{"chat": 1, "cli": 3, "upload": 1, "telemetry": 2}`; users only the analyst.
- A saved view with `{"source": "telemetry"}` is accepted.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**

`src/session_listing.py`:

```python
SESSION_SOURCES: tuple[str, ...] = ("chat", "cli", "upload", "telemetry")

SESSION_SOURCE_PATTERN = "^(" + "|".join(SESSION_SOURCES) + ")$"
```

`app/api/admin_sessions.py`: use `SESSION_SOURCE_PATTERN` for the three `source` Queries and `SESSION_SOURCES` in `_SAVED_VIEW_ENUMS["source"]`; `/list` description: "Where the session came from: `chat` (an exported web-chat conversation), `cli` (every coding-agent session: uploaded or received over telemetry), `upload` (an uploaded transcript) or `telemetry` (received over OpenTelemetry). Omit for all." Add:

```python
def _row_provenance(rows: list[dict]) -> tuple[dict[str, dict], dict[str, dict]]:
    files = [d["session_file"] for d in rows if d.get("session_file")]
    stored = [d["session_file"] for d in rows if d.get("origin") and d.get("session_file")]
    try:
        turns = usage_turns_repo().session_facts(files) if files else {}
    except (RequiresPostgresBackend, AttributeError):
        turns = {}
    try:
        owners = client_sessions_repo().owners_by_legacy_key(stored) if stored else {}
    except RequiresPostgresBackend:
        owners = {}
    return turns, owners


def _provenance(d: dict, turns: dict[str, dict], owners: dict[str, dict]) -> dict:
    session_file = d.get("session_file") or ""
    session_id = d.get("session_id")
    facts = turns.get(session_file)
    if session_id is not None and session_file.rsplit("/", 1)[-1] == f"chat-{session_id}.jsonl":
        return {"source": "chat", "client": "chat", "identity": "verified", "subagent_tokens": None}
    if d.get("origin"):
        owner = owners.get(session_file) or {}
        return {
            "source": d["origin"],
            "client": owner.get("client"),
            "identity": identity_of(owner.get("owner_source"), owner.get("owner_user_id")),
            "subagent_tokens": (facts or {}).get("subagent_tokens", 0),
        }
    client = None if facts is None else ("codex" if facts["codex"] else "claude_code")
    return {"source": "upload", "client": client, "identity": "verified", "subagent_tokens": None}
```

(Use the same chat predicate the repository uses for `source=chat`.) In `_decorate_rows`, compute `turn_facts, owners = _row_provenance(rows)` once; per row `d.setdefault("origin", None)` and `d.update(_provenance(d, turn_facts, owners))`. If the response model is typed, add the five fields (optional) to it.

`usage_turns_pg.py`:

```python
    def session_facts(self, session_files: Sequence[str]) -> dict[str, dict[str, Any]]:
        wanted = [f for f in dict.fromkeys(session_files) if f]
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT session_file, BOOL_OR(surface = 'codex') AS codex, "
                        "COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens) "
                        "FILTER (WHERE agent IS NOT NULL), 0) AS subagent_tokens "
                        "FROM usage_turns WHERE session_file = ANY(:files) GROUP BY session_file"
                    ),
                    {"files": wanted},
                )
                .mappings()
                .all()
            )
        return {
            r["session_file"]: {"codex": bool(r["codex"]), "subagent_tokens": int(r["subagent_tokens"])} for r in rows
        }
```

`usage_pg.py`: append `"origin"` to `_SESSION_COLS`; in `_sessions_where` after the `cli` branch add `upload` → `NOT (<chat predicate>) AND origin IS NULL`, `telemetry` → `origin IS NOT NULL`; in `sessions_facets` count by `CASE WHEN <chat> THEN 'chat' WHEN origin IS NOT NULL THEN 'telemetry' ELSE 'upload' END` and return `chat` and `cli` (= upload + telemetry) as today, adding separate `upload` and `telemetry` entries only when telemetry rows exist (so the existing exact-facets contract test stays green). `usage.py` (DuckDB, maintenance): `upload` → `NOT (<chat predicate>)`, `telemetry` → `1 = 0`. `REAL_SESSION_PREDICATE` in `usage.py`, `usage_pg.py`, `reports.py`, `reports_pg.py`: append `AND username IS NOT NULL` inside the existing predicate, identical text in all four (there is a test that they are identical).

Regenerate API snapshots with `make update-openapi-snapshot`; revert unrelated churn (e.g. `info.version`).

- [ ] **Step 4: Run** → all PASS:

```bash
.venv/bin/pytest tests/db_pg/test_admin_sessions_sources_pg.py tests/db_pg/test_unassigned_sessions_pg.py \
  tests/db_pg/test_parity_admin_usage_sessions.py tests/db_pg/test_usage_contract.py tests/db_pg/test_reports_contract.py \
  tests/test_admin_sessions_cost_and_source.py tests/test_admin_sessions_saved_view_page.py \
  tests/test_openapi_snapshot.py tests/test_api_response_typing_ratchet.py -q -n 2
python3 scripts/verify_syncmap.py
```

(Plus every existing `tests/test_admin_sessions_*.py` and `tests/db_pg/test_admin_sessions_*.py` that the diff touches.)

- [ ] **Step 5: Commit:** `feat(admin-sessions): source, client, identity and subagent tokens on every session row`

---

### Task 7: The sessions page and the CLI

**Files:**
- Create: `tests/test_admin_sessions_source_column.py`, `tests/test_cli_admin_sessions_source.py`
- Modify: `app/web/templates/admin_sessions.html` (or the SPA route if `/admin/sessions` is flipped in `web/spa-routes.json` — check `web/mirrors.json`, `docs/frontend-spa.md`; a page that has two heads gets the change in both), `cli/commands/admin_sessions.py`, `tests/test_admin_sessions_cost_and_source.py` (`test_the_source_param_is_whitelisted_client_side` literal)

**Interfaces:** consumes the Task 6 row fields `source`, `client`, `identity`, `subagent_tokens` and a NULL `username`.

- [ ] **Step 1: Failing tests.**
- Page test: the rendered `/admin/sessions` page (admin) contains a `Source` column header, a `sourceCell(` renderer, labels `upload: 'Uploaded'`, `telemetry: 'Telemetry'`, `cli: 'All coding clients'`, the strings `does not include subagent calls`, `by subagents` and `Unassigned`.
- Update `test_the_source_param_is_whitelisted_client_side` to expect `['chat', 'cli', 'upload', 'telemetry'].includes(`.
- CLI test (`tests._cli.CliRunner`, monkeypatch the module's API getter): `agnes admin sessions list --source telemetry` passes `source=telemetry` and prints a `Source` column, `telemetry`, and `(unassigned)` for a row with `username=None, identity="unassigned"`; `--help` of `list`, `search`, `kpis` names `upload` and `telemetry` (strip ANSI before asserting).

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- Page CSS (design-system `--ds-*` tokens only; check which exist):

```css
.sx-src-chip { display: inline-block; padding: 1px 6px; border-radius: 4px; background: var(--ds-surface-dim);
  color: var(--ds-text-secondary); font-size: 11px; font-weight: 500; white-space: nowrap; }
.sx-src-chip.is-telemetry { background: var(--ds-accent-info-bg); color: var(--ds-accent-info-ink); }
.sx-src-chip.is-claimed, .sx-src-chip.is-assigned, .sx-src-chip.is-unassigned {
  background: var(--ds-accent-warning-bg); color: var(--ds-accent-warning-ink); }
```

- Source URL whitelist: `['chat', 'cli', 'upload', 'telemetry'].includes(p.get('source')) ? p.get('source') : ''`.
- JS next to `SOURCE_LABELS`:

```js
  const SOURCE_LABELS = { chat: 'Web chat', cli: 'All coding clients', upload: 'Uploaded', telemetry: 'Telemetry' };
  const IDENTITY_LABELS = { claimed: 'Claimed', assigned: 'Assigned', unassigned: 'Unassigned' };
  const IDENTITY_TITLES = {
    claimed: 'Attributed on the client’s word (a shared token naming an e-mail), not the person’s own token.',
    assigned: 'An admin assigned this client identity to the account.',
    unassigned: 'No account yet. Assign the client identity; until then the session counts toward no user.',
  };
  function sourceCell(r) {
    const label = (SOURCE_LABELS[r.source] || r.source || '—') + (r.client === 'codex' ? ' · Codex' : '');
    const chip = '<span class="sx-src-chip' + (r.source === 'telemetry' ? ' is-telemetry' : '') + '">'
      + escapeHtml(label) + '</span>';
    if (!r.identity || r.identity === 'verified') return chip;
    return chip + ' <span class="sx-src-chip is-' + escapeHtml(r.identity) + '" title="'
      + escapeHtml(IDENTITY_TITLES[r.identity] || '') + '">'
      + escapeHtml(IDENTITY_LABELS[r.identity] || r.identity) + '</span>';
  }
```

- Header gets `<th>Source</th>` after User; the user cell renders `r.username || (r.identity === 'unassigned' ? 'Unassigned' : '—')`, followed by `sourceCell(r)`; `colSpan()` returns one more than today; the Tokens tooltip gets one more line: `fmtN(r.subagent_tokens) + ' by subagents'` when `subagent_tokens != null`, else `'does not include subagent calls'` for an uploaded non-Codex row.
- CLI: `--source` help in `list` and `kpis`: "Where the session came from: 'chat' (exported web chat), 'cli' (every coding-agent session), 'upload' (an uploaded transcript) or 'telemetry' (received over OpenTelemetry). All by default."; in `search`: "'chat', 'cli', 'upload' or 'telemetry'". The `list` table gets a `Source` column (width 10) after User; the user cell shows `(unassigned)` when `username` is null and `identity == "unassigned"`.

- [ ] **Step 4: Run** → all PASS (the new tests, `tests/test_admin_sessions_cost_and_source.py`, `tests/test_design_system_contract.py`, and existing `tests/test_cli_admin_sessions*.py` / `tests/test_web_admin_sessions*.py`; for an SPA page also `pnpm --dir web check`).
- [ ] **Step 5: Commit:** `feat(admin-sessions): Source column, identity badges and subagent share on the page and in the CLI`

---

### Task 8: Viewer, download and search for sessions without a file

**Files:**
- Create: `tests/db_pg/test_admin_sessions_store_fallback.py`
- Modify: `app/api/admin_sessions.py` (`transcript`, `download`, `search_sessions`), `src/session_search.py`

**Interfaces:** consumes `find_by_legacy_key`, `events`, `search_content` (Task 4), `legacy_turns` (Task 2), `project_session` (Task 5, tests only). Produces `snippet_for(text, term) -> str` in `src/session_search.py`.

**Breaks-nothing guards:** the fallback runs only after `_resolve_session_target` raises 404 and outside the chat branch; search sends only rows with `origin` to the store; existing transcript/download/search tests pass unchanged.

- [ ] **Step 1: Failing tests** (`tests/db_pg/test_admin_sessions_store_fallback.py`; seeded PG admin client; ingest `claude_rich` with a person user; `project_session`):
- `GET /api/admin/sessions/<session_file>/transcript` → 200 with events, positive token totals and summary input tokens; exactly one `session.transcript_view` audit row with resource = the session file key.
- `GET …/download` → 200 `application/x-ndjson`, first line `type == "user"`, every line `client == "claude_code"`.
- `GET /api/admin/sessions/search?q=<a phrase from the fixture's first prompt>` → the telemetry row matches (`match == "transcript"`, snippet contains the phrase, `match_role == "user"`), `search.unreadable == 0`, `search.complete is True`.
- `telemetry/nope.jsonl` transcript and download still 404.

(Check the real URL shapes, response keys and audit action names in `admin_sessions.py`.)

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** `src/session_search.py`: add `snippet_for(text, term)` built from the module's existing locate/snippet helpers (first case-insensitive match; a leading snippet when none). `app/api/admin_sessions.py`:

```python
_STORED_ROLE = {"prompt": "user", "tool_result": "user", "response": "assistant", "thinking": "assistant",
                "tool_call": "assistant"}


def _stored_session_turns(session_dir: str, session_file: str) -> list[dict] | None:
    try:
        store = client_sessions_repo()
    except RequiresPostgresBackend:
        return None
    session = store.find_by_legacy_key(f"{session_dir}/{session_file}")
    if session is None:
        return None
    return legacy_turns(
        store.events(session["id"]), client_session_id=session["client_session_id"], client=session["client"]
    )


def _search_stored(keys: list[str], q: str) -> dict[str, tuple[str, str | None]]:
    if not keys:
        return {}
    try:
        found = client_sessions_repo().search_content(keys, q)
    except RequiresPostgresBackend:
        return {}
    return {key: (snippet_for(text, q), _STORED_ROLE.get(kind)) for key, (kind, text) in found.items()}
```

- `transcript`: when `_resolve_session_target` raises 404 and the chat branch does not apply, try `_stored_session_turns(username, session_file)`; when found, use those turns instead of reading/parsing the file (no raw text), set `session_dir = username`, and continue unchanged (render, summary lookup by `f"{session_dir}/{session_file}"`, the same audit). Otherwise re-raise.
- `download`: on a 404 from `_resolve_session_target`, try `_stored_session_turns`; when found, return the turns as NDJSON (`application/x-ndjson`, `Content-Disposition: attachment; filename="<session_file>"`) and write the same download audit the file path writes (same action and resource, `params={"bytes": len(payload)}`); otherwise re-raise.
- `search_sessions`: rows with `origin` are collected into `stored` (keyed by `session_file`) instead of resolving a file path; after the file-scan hits, every `_search_stored(list(stored), q)` result sets `match="transcript"`, `snippet`, `match_role` and joins the matches; `scanned` (response and audit) becomes `report.scanned_files + len(stored)`.

- [ ] **Step 4: Run** → all PASS (the new file plus existing `tests/test_admin_sessions_transcript.py`, `tests/test_admin_sessions_download_username.py`, `tests/test_admin_sessions_search.py`, `tests/db_pg/test_admin_sessions_search_pg.py`, `tests/test_audit_catalog.py`, `tests/test_audit_read_posture.py`).
- [ ] **Step 5: Commit:** `feat(admin-sessions): read, download and search telemetry sessions without a transcript file`

---

### Task 9: Documentation, glossary, changelog

**Files:**
- Modify: `app/user_docs/admin-guide.md` (section "Coding-agent session telemetry"), `app/user_docs/privacy-and-your-data.md`, `docs/api-reference.md` (`/api/admin/sessions`), `GLOSSARY.md` (section "Session Telemetry")
- Create: `changelog.d/session-telemetry-overviews.md`

- [ ] **Step 1: Docs.**
- `admin-guide.md`: a subsection **Where telemetry sessions appear**: telemetry sessions appear in [Sessions](/admin/sessions) about half a minute after the client sends them, with a **Source** column (Web chat, Uploaded, Telemetry; Codex marked); claimed, assigned and unassigned sessions carry a badge; an unassigned session is listed but counts toward no user and no adoption figure until its identity is assigned, and assigning moves it to the account within a minute; totals of telemetry sessions include subagent model calls (the Tokens tooltip shows the share), an uploaded Claude Code session does not, so the two are not directly comparable; the `Source` filter and `agnes admin sessions list --source upload|telemetry`; deleting a telemetry session (retention or account deletion) removes it from the overviews.
- `privacy-and-your-data.md`: a row for Claude Code and Codex sessions received over OpenTelemetry (when an administrator turned it on): sent by the client while you work; visible in your session list and to admins in Sessions.
- `docs/api-reference.md`: `source` accepts `chat|cli|upload|telemetry`; `/list` and `/search` rows carry `origin`, `source`, `client`, `identity`, `subagent_tokens`; `transcript`, `download` and `search` read a telemetry session from the session store when no file exists; the `client-session-projection` job builds these rows.
- `GLOSSARY.md` (run the `agnes-domain-language` checks):

```markdown
**Session Source**:
Where a session in the overviews came from: a web chat, an uploaded transcript, or telemetry received over OpenTelemetry.
_Avoid_: surface, channel

**Unassigned Session**:
A telemetry session sent with a shared token whose client identity has no account yet. Admins see it; it counts toward no user until the identity is assigned.
_Avoid_: anonymous session, orphan session
```

- `changelog.d/session-telemetry-overviews.md`:

```markdown
### Added

- Coding-agent sessions received over OpenTelemetry now appear in the admin session list, KPIs, facets, transcript viewer, download and search, marked by source (web chat, uploaded, telemetry), client (Claude Code, Codex) and owner status (verified, claimed, assigned, unassigned). The `source` filter (`/api/admin/sessions/list|search|kpis`, saved views, `agnes admin sessions list|search|kpis --source`) accepts `upload` and `telemetry`. Totals of telemetry sessions include subagent model calls and show their share. An unassigned session is listed but counts toward no user or adoption figure until its identity is assigned. Deleting a telemetry session through retention or account deletion removes it from the overviews. Requires the Postgres app-state backend.

### Changed

- The sessions page labels the `cli` source "All coding clients", since it now also covers Codex and telemetry sessions.
```

- [ ] **Step 2: Guards** → PASS: `python3 scripts/verify_syncmap.py`; `.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py -q` plus the user-docs and glossary guards (`ls tests | grep -i -E "user_doc|documentation|gloss"`).
- [ ] **Step 3: Commit:** `docs(session-telemetry): sessions from telemetry in the overviews`

The live check and the PR are done by the controller.

---

## Not in this part

- **3b:** merging a session that arrives both as telemetry and as an uploaded file (any change to `UsageProcessor.process_session`, file-first adoption, `has_file`, `origin = "telemetry+upload"`).
- Session analysis (facets) for telemetry sessions.
- A periodic sweep that re-queues sessions whose `revision > projected_revision` after a failed enqueue; today the next telemetry for that session, an assignment, or a usage reprocess re-queues it.
