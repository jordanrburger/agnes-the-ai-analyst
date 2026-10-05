# Session Telemetry Ingest — Part 3 (projection into the overviews) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every telemetry session appears in the existing session overviews (admin list, KPIs, transcript viewer, a user's own list, the CLI) with its source visible. A session that arrives both as telemetry and as an uploaded file is counted once.

**Architecture:** A worker job projects a stored session into today's tables by running the EXISTING usage code (`iter_events`, `compute_summary`, `iter_turn_usage`) over `legacy_turns(...)`. The upload processor hands a file whose session is already in the store to the store instead of writing its own rows. The list, KPIs and viewer gain a source dimension and a store fallback.

**Tech Stack:** Python, SQLAlchemy/Alembic on Postgres, the worker job queue, Jinja admin page `admin_sessions.html`, typer.

**Spec:** `docs/superpowers/specs/2026-10-03-session-telemetry-ingest-design.md` (sections "One session, one row", "Projection into today's overviews", "Source, client and identity in the overviews", "Reading a session that has no file").
**Builds on:** Part 1 (#3372) and Part 2 (`docs/superpowers/plans/2026-10-04-session-telemetry-ingest-part2.md`). Start after Part 2 has merged.

## Global Constraints

- Nothing about how a summary is computed is reimplemented: projection calls `services.session_processors.usage_lib.iter_events`, `compute_summary`, `iter_turn_usage` and the existing repository writers (`upsert_events`, `upsert_summary`, `usage_turns_repo().supersede_for_session_file`).
- A session with no telemetry is processed exactly as today, by the same code, with the same numbers.
- A session is never counted twice: one `usage_session_summary` row per session (the three merge cases in the spec).
- `legacy_key` of a telemetry-first session is `telemetry/<client>-<client_session_id>.jsonl`; a file-first session keeps its file's `session_file`.
- New columns are Postgres-only, added by one Alembic revision with the next free number at implementation time (check `migrations/shipped_revision_ids.txt` on `main`), nullable, no index.
- Subagent model calls are counted and every total can be split by `usage_turns.agent`; the value is the subagent's NAME on every row.
- Projection job: kind `client-session-projection`, LIGHT lane, idempotency key `client-session-projection:<session id>`, `run_after` now + 30 s.
- No comments in added lines; changelog fragment; user documentation updated in the same PR.

## Review Focus

1. **A file uploaded for a session that already streamed telemetry.** One row in the list, tokens = telemetry's (includes subagents), transcript complete. Pinned by Task 4.
2. **A file uploaded first, telemetry later** (the person enables telemetry mid-session). The existing row is adopted, not duplicated. Pinned by Task 4.
3. **Codex: telemetry then the rollout file.** The file replaces telemetry rows; the summary equals the file's. Pinned by Task 4.
4. **The admin opens a telemetry-only session in the viewer.** The transcript renders from the store; download returns JSONL. Pinned by Task 6.
5. **Totals by subagent.** A per-agent split adds up to the total, and a subagent's tool calls are attributed to it, not to the main thread. Pinned by Task 1.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/session_telemetry/claude_code.py` | (modify) subagent name on tool events |
| `src/session_telemetry/legacy_turns.py` | (modify) `client` marker, per-agent current line, `agent` on lines |
| `migrations/versions/<next>_session_projection_columns.py` | `usage_session_summary.origin`, `usage_turns.agent` |
| `src/models/telemetry.py` | (modify) the two columns |
| `src/repositories/usage_turns_pg.py`, `src/repositories/usage_pg.py` | (modify) write and read the columns, source filter and facets |
| `src/repositories/client_sessions_pg.py` | (modify) `set_legacy_key`, `find_by_legacy_key`, `find_by_client_session_id` |
| `src/session_telemetry/projection.py` | build summary, events and turns for one stored session |
| `app/worker/kinds_client_session_projection.py`, `app/worker/kinds.py` | the job |
| `app/api/otlp.py`, `app/api/admin_telemetry_ingest.py` | (modify) enqueue after a change |
| `services/session_processors/usage.py` | (modify) hand store sessions to the store |
| `app/api/admin_sessions.py`, `app/web/templates/admin_sessions.html`, `cli/commands/admin_sessions.py` | (modify) source fields, filter, viewer fallback |
| `app/user_docs/admin-guide.md`, `GLOSSARY.md`, `changelog.d/…` | docs |

---

### Task 1: Subagent attribution with one value, per-agent lines, Codex marker

**Files:**
- Modify: `src/session_telemetry/claude_code.py`, `src/session_telemetry/legacy_turns.py`
- Test: `tests/test_session_telemetry_claude_code.py`, `tests/test_session_telemetry_legacy_turns.py`

**Interfaces:**
- Produces: every subagent event (usage, response, tool call, tool result) carries `agent` = the subagent's name; tool events keep the id in `attrs["agent_id"]`. Every line `legacy_turns` emits carries `"client"` (`"claude_code"` or `"codex"`) and, for a subagent row, `"agent"`.

Name resolution inside a batch, in order: the `claude_code.llm_request` span with the same `agent_id` (attribute `query_source_safe` `agent.builtin.<name>`, or `agent.name` when present); the parent Agent tool span's `subagent_type` attribute; else the id itself. Measured fixture: `claude_subagent_tool`.

- [ ] **Step 1: Failing tests**

```python
def test_a_subagent_has_one_agent_value_on_every_row():
    events = _events("claude_subagent_tool")
    values = {e.agent for e in events if e.agent}
    assert values == {"general-purpose"}
    tool_ids = {e.attrs.get("agent_id") for e in events if e.kind in ("tool_call", "tool_result") and e.agent}
    assert all(tool_ids)
```

```python
def test_a_subagents_tool_calls_attach_to_its_own_model_call():
    turns = _telemetry_turns("claude_subagent_tool", include_agents=True)
    sub_lines = [t for t in turns if t.get("type") == "assistant" and t.get("agent")]
    sub_tools = [b for t in sub_lines for b in t["message"]["content"] if b.get("type") == "tool_use"]
    main_tools = [b for t in turns if t.get("type") == "assistant" and not t.get("agent") for b in t["message"]["content"] if b.get("type") == "tool_use"]
    assert len(sub_tools) == 2 and len(main_tools) == 3


def test_codex_lines_carry_the_client_marker():
    from services.session_processors.usage import turn_surface

    _, sid, events = events_from_transcript(transcript_lines("codex_multi"))
    turns = legacy_turns(rows_from_events(events, source="file"), client_session_id=sid)
    assert turn_surface(turns) == "codex"
```

(`_events` and `_telemetry_turns` are the helpers already in those test modules.)

- [ ] **Step 2: Run, see them fail.** `.venv/bin/pytest tests/test_session_telemetry_claude_code.py tests/test_session_telemetry_legacy_turns.py -q`

- [ ] **Step 3: Implement**

In `claude_code.events_from_spans`, build `names = {agent_id: name}` from the batch's `claude_code.llm_request` spans (`query_source_safe` split on `.` last segment, or `agent.name`) and Agent tool spans' `subagent_type`, then set `agent=names.get(agent_id, agent_id)` and `attrs={"agent_id": agent_id, ...}` on the two tool events. Log-derived usage keeps `agent.name`.

In `legacy_turns.legacy_turns`, replace the single `current` with `current: dict[str | None, dict]` keyed by `row.get("agent")`; a `tool_call` attaches to `current.get(row.get("agent"))`; a `usage` sets `current[row.get("agent")]`. Add to `base(...)`: `"client": client`, where `client` is a new keyword argument `client: str = "claude_code"` of `legacy_turns`, and `"agent": row.get("agent")` when set. Callers pass the store session's `client`.

- [ ] **Step 4: Run, see them pass.** Same command plus the whole `tests/test_session_telemetry_*.py`.
- [ ] **Step 5: Commit** `fix(session-telemetry): one subagent name everywhere; subagent tools on their own model call`

---

### Task 2: Columns for origin and agent

**Files:**
- Create: `migrations/versions/<next>_session_projection_columns.py`
- Modify: `src/models/telemetry.py` (`UsageSessionSummary.origin`, `UsageTurn.agent`), `src/repositories/usage_turns_pg.py` (`_INSERT_COLUMNS`, `_INSERT_DEFAULTS["agent"] = None`), `src/repositories/usage_pg.py` (`upsert_summary` writes `origin` when the key is present, keeps the stored value otherwise), `migrations/shipped_revision_ids.txt`
- Test: `tests/db_pg/test_alembic_roundtrip.py` (existing), `tests/db_pg/test_usage_turns_contract.py` or the closest existing usage-turns PG test

- [ ] **Step 1: Failing test** — a PG test that inserts a `usage_turns` row with `agent="general-purpose"` through `insert_batch` and an `upsert_summary` with `origin="telemetry"`, and reads both back; a second `upsert_summary` without `origin` keeps `"telemetry"`.
- [ ] **Step 2: Run, see it fail** (unknown column).
- [ ] **Step 3: Implement**

```python
def upgrade() -> None:
    op.add_column("usage_session_summary", sa.Column("origin", sa.String(), nullable=True))
    op.add_column("usage_turns", sa.Column("agent", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("usage_turns", "agent")
    op.drop_column("usage_session_summary", "origin")
```

Models: `origin: Mapped[str | None] = mapped_column(String, nullable=True)` and `agent: Mapped[str | None] = mapped_column(String, nullable=True)`. In `upsert_summary`'s `ON CONFLICT … DO UPDATE`, set `origin = COALESCE(EXCLUDED.origin, usage_session_summary.origin)`. The DuckDB `usage` repository is a frozen pair: leave its SQL alone and make sure it ignores an `origin` key (pop it before building the statement if it would fail).

- [ ] **Step 4: Run** the new test, `tests/db_pg/test_alembic_roundtrip.py`, `tests/test_alembic_revision_ratchet.py`.
- [ ] **Step 5: Commit** `feat(usage): origin on session summaries, agent on turns`

---

### Task 3: The projection and its job

**Files:**
- Create: `src/session_telemetry/projection.py`, `app/worker/kinds_client_session_projection.py`
- Modify: `src/repositories/client_sessions_pg.py` (`set_legacy_key`, `find_by_legacy_key`), `app/worker/kinds.py` (register), `src/audit_posture.py` (`JOB_POSTURE["client-session-projection"] = "job.run"`), `app/api/otlp.py` (enqueue changed sessions), `app/api/admin_telemetry_ingest.py` (enqueue re-owned sessions)
- Test: `tests/db_pg/test_session_projection.py`

**Interfaces:**
- `project_session(session_id: str) -> dict` in `projection.py` returns `{"session_file", "turns", "events", "skipped": reason | None}`.
- `enqueue_projection(session_id: str) -> None` in `projection.py` (idempotency key and `run_after` from Global Constraints; `job_max_attempts("client-session-projection")`).
- Repository: `set_legacy_key(session_id, legacy_key) -> str` (sets only when null; returns the stored value), `find_by_legacy_key(legacy_key) -> dict | None`.

Rules:
- `session_file` = the session's `legacy_key`, set on first projection to `telemetry/<client>-<client_session_id>.jsonl` when null.
- `username` = owner's e-mail; an unassigned session uses `unassigned` and `user_id` None (it is still listed for admins).
- `origin` = `telemetry` or `telemetry+upload` (`has_file`).
- `usage_turns` rows: `surface` = `codex` for Codex, else `claude_code`; `agent` from the line; written with `supersede_for_session_file(session_file, rows, surface=…, processor_version=USAGE_PROCESSOR_VERSION, user_id=…)`, so copied history across this user's sessions keeps today's dedupe.
- An owner change (assignment) re-projects: the summary's `username`/`user_id` follow the owner.

- [ ] **Step 1: Failing tests** (ingest the fixtures through Part 2's `ingest`, run `project_session` directly):

```python
def test_a_telemetry_session_appears_once_with_its_tokens(...):
    ...
    result = project_session(sid)
    summary = usage_repo().get_session_summary(result["session_file"])
    assert summary["input_tokens"] == expected_with_subagents["input_tokens"]
    assert result["session_file"].startswith("telemetry/claude_code-")


def test_projection_is_idempotent(...):
    project_session(sid); project_session(sid)
    assert usage_repo().sessions_count({...}) == 1


def test_turns_carry_agent_and_surface(...):
    rows = usage_turns_repo().list_for_session_file(session_file)
    assert {r["agent"] for r in rows} == {None, "general-purpose"}
    assert {r["surface"] for r in rows} == {"claude_code"}


def test_an_unassigned_session_is_listed_and_follows_a_later_assignment(...):
    ...
```

Write the elided setup in each test from the Part 2 ingest test helpers (same fixtures).

- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement** `projection.py`:

```python
from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from services.session_processors.usage_lib import USAGE_PROCESSOR_VERSION, compute_summary, iter_events, iter_turn_usage
from src.repositories import client_sessions_repo, jobs_repo, usage_repo, usage_turns_repo, users_repo
from src.session_telemetry.legacy_turns import legacy_turns

KIND = "client-session-projection"
DELAY = timedelta(seconds=30)


def enqueue_projection(session_id: str) -> None:
    from app.worker.registry import job_max_attempts

    jobs_repo().enqueue(
        KIND,
        {"session_id": session_id},
        idempotency_key=f"{KIND}:{session_id}",
        run_after=datetime.now(UTC) + DELAY,
        max_attempts=job_max_attempts(KIND),
    )


def _event_rows(turns, session_id, session_file, username, user_id):
    rows = []
    for e in iter_events(turns):
        material = f"{session_id}|{e.event_uuid or ''}|{e.tool_id or ''}|{e.event_type}|{e.tool_name or ''}|{e.command_name or ''}"
        rows.append({
            "id": hashlib.sha256(material.encode()).hexdigest(), "session_id": session_id, "session_file": session_file,
            "username": username, "user_id": user_id, "event_uuid": e.event_uuid, "parent_uuid": e.parent_uuid,
            "event_type": e.event_type, "tool_name": e.tool_name, "skill_name": e.skill_name, "subagent_type": e.subagent_type,
            "command_name": e.command_name, "is_error": e.is_error, "source": None, "ref_id": None, "model": e.model,
            "cwd": e.cwd, "occurred_at": e.occurred_at, "processor_version": USAGE_PROCESSOR_VERSION,
        })
    return rows


def project_session(session_id: str) -> dict:
    store = client_sessions_repo()
    session = store.get(session_id)
    if session is None:
        return {"skipped": "session_gone"}
    session_file = store.set_legacy_key(session_id, f"telemetry/{session['client']}-{session['client_session_id']}.jsonl")
    owner = users_repo().get_by_id(session["owner_user_id"]) if session["owner_user_id"] else None
    username, user_id = (owner["email"], owner["id"]) if owner else ("unassigned", None)
    turns = legacy_turns(store.events(session_id), client_session_id=session["client_session_id"], client=session["client"])
    events = _event_rows(turns, session["client_session_id"], session_file, username, user_id)
    summary = compute_summary(turns, events)
    summary.update({
        "session_file": session_file, "session_id": session["client_session_id"], "username": username, "user_id": user_id,
        "origin": "telemetry+upload" if session["has_file"] else "telemetry",
    })
    usage = usage_repo()
    usage.upsert_events(events, processor_version=USAGE_PROCESSOR_VERSION)
    surface = "codex" if session["client"] == "codex" else "claude_code"
    turn_rows = [
        {**t, "session_file": session_file, "session_id": session["client_session_id"], "user_id": user_id,
         "surface": surface, "processor_version": USAGE_PROCESSOR_VERSION}
        for t in iter_turn_usage(turns)
    ]
    written = usage_turns_repo().supersede_for_session_file(session_file, turn_rows, surface=surface, processor_version=USAGE_PROCESSOR_VERSION, user_id=user_id)
    for row in turn_rows:
        if row["turn_uuid"] in set(written["elsewhere"]):
            for column in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens"):
                summary[column] -= row[column] or 0
    usage.upsert_summary(summary, processor_version=USAGE_PROCESSOR_VERSION)
    return {"session_file": session_file, "turns": len(turn_rows), "events": len(events), "skipped": None}
```

`iter_turn_usage` must carry the line's `agent` into the turn dict: extend `usage_lib.iter_turn_usage` to add `"agent": turn.get("agent")` (a file transcript has none, so file processing is unchanged), and `usage_turns_pg._INSERT_COLUMNS` includes `agent` (Task 2). Event `source`/`ref_id` stay `None` here; if the file path's `MarketplaceItemLookup` attribution is needed for telemetry sessions, move that into a shared helper used by both (`usage.py` lines 79-90) rather than copying it.

`kinds_client_session_projection.py`:

```python
from __future__ import annotations

from src.repository_errors import RequiresPostgresBackend
from src.session_telemetry.projection import project_session


def run_client_session_projection(payload: dict) -> dict:
    session_id = payload.get("session_id")
    if not session_id:
        return {"skipped": "no_session_id"}
    try:
        return project_session(str(session_id))
    except RequiresPostgresBackend:
        return {"skipped": "requires_postgres_backend"}
```

Register in `app/worker/kinds.py` with a lazy shim like `_run_session_facets` and `register_kind(JobKind(name="client-session-projection", handler=..., lane=LIGHT_LANE, lease_seconds=_DEFAULT_LIGHT_LEASE_S, retry_in_seconds=300))`.

Enqueue: in `app/api/otlp.py::receive`, after `ingest(...)` returns, `for sid in result.changed_sessions: enqueue_projection(sid)` (inside `run_in_threadpool`, best effort: log and continue on failure). In `assign_identity`/`unassign_identity`, enqueue every session whose owner changed (have the repository return their ids).

- [ ] **Step 4: Run** the new tests plus `tests/test_worker_kinds.py`, `tests/test_audit_nonhttp_posture.py`.
- [ ] **Step 5: Commit** `feat(session-telemetry): project stored sessions into the usage tables`

---

### Task 4: One session, one row — merge with uploaded files

**Files:**
- Modify: `services/session_processors/usage.py`, `src/repositories/client_sessions_pg.py` (`find_by_client_session_id(client, client_session_id)` exists as `find`; add `delete_hashed_usage_in(conn, session_id)`), `src/session_telemetry/ingest.py` (file-first adoption), `src/repositories/usage_pg.py` (`session_file_for_session_id(session_id, user_id) -> str | None`)
- Test: `tests/db_pg/test_session_projection_merge.py`

Cases (spec):
1. **Telemetry first, file later.** `UsageProcessor.process_session` looks the file's session up in the store (`client` from `turn_surface(turns)`, id from the first `sessionId`). When found with `has_telemetry`: write the file into the store with `events_from_transcript` + `append(source="file", replace_source="telemetry" if client == "codex" else None)`; for Claude Code, when the file brings usage rows and the session has telemetry `u:h:` rows (proxy sessions), delete those first (`delete_hashed_usage_in`) in the same transaction; set `legacy_key` to the existing value (do not change it); enqueue the projection; return `ProcessorResult(items_count=0)` without writing usage rows itself.
2. **File first, telemetry later.** In `ingest`, when a session is CREATED, look up `usage_repo().session_file_for_session_id(client_session_id, owner_user_id)` for a non-chat summary row; when found, `set_legacy_key(session_id, that_session_file)` and, if the file is on disk (resolve with the same root/dir rules the processor uses), write it into the store as source `file`. The next projection then overwrites that summary row in place (same `session_file`).
3. **File only.** Unchanged.

A guard query in `ingest_status` (Part 2's `duplicate_summaries`) counts client session ids that have more than one non-chat summary row; it must stay 0.

- [ ] **Step 1: Failing tests** — one per case, ending with `sessions_count == 1` for that `session_id` and the summary equal to (case 1, Claude) telemetry including subagents, (case 1, Codex) the converted file, (case 2) the merged rows; plus `duplicate_summaries == 0`.
- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement** as described; keep the processor's file path for sessions not in the store byte-for-byte unchanged.
- [ ] **Step 4: Run** the new tests and `tests/test_usage_processor*.py`, `tests/db_pg/test_admin_sessions_copied_history.py`.
- [ ] **Step 5: Commit** `feat(session-telemetry): a session sent as telemetry and as a file is counted once`

---

### Task 5: Source, client and identity in the overviews

**Files:**
- Modify: `src/repositories/usage_pg.py` (`_SESSION_COLS` + `origin`; `_sessions_where` source values; `sessions_facets` sources; a `subagent_tokens` subquery; `sessions_kpis` split `by_source`), `app/api/admin_sessions.py` (`source` param pattern `^(chat|cli|upload|telemetry)$`; `_decorate_rows` adds `source`, `client`, `identity`, `subagent_tokens`), `app/web/templates/admin_sessions.html`, `cli/commands/admin_sessions.py`, `docs/api-reference.md`
- Test: `tests/db_pg/test_admin_sessions_source.py`, `tests/test_cli_admin_sessions*.py` (existing)

Definitions:
- `source`: `chat` (the existing chat predicate), `telemetry` (`origin = 'telemetry'`), `telemetry+upload` (`origin = 'telemetry+upload'`), else `upload`.
- Filter values: `chat`, `cli` (unchanged meaning: not chat), `upload` (not chat and `origin` null), `telemetry` (`origin` not null).
- `client`: `chat` for chat; `codex` when the session's turns are `surface = 'codex'` (or the session file is a Codex rollout); else `claude_code`.
- `identity`: from the store session's `owner_source` (`token`/`upload` → `verified`, `management`/`client` → `claimed`, `admin` → `assigned`, null → `unassigned`); `verified` for upload-only and chat rows.
- `subagent_tokens`: sum of the four token columns over `usage_turns` with `agent is not null` for the row's `session_file`; null for upload-only rows, which the UI labels "does not include subagents".

UI (`admin_sessions.html`): extend `SOURCE_LABELS` to `{chat: 'Web chat', upload: 'Uploaded', telemetry: 'Telemetry', cli: 'All coding clients'}`, the URL-state whitelist at the `source` parse, the facet options, a "Source" column (badge per value, with "+ upload" when both), an identity badge for `claimed`/`unassigned`, and the subagent share under Tokens. CLI `list`: a `Source` column and the new `--source` values; `--json` unchanged apart from the new fields.

- [ ] **Step 1: Failing tests** — list rows for one chat, one upload-only, one telemetry, one telemetry+upload session carry the right `source`/`client`/`identity`/`subagent_tokens`; each filter value returns exactly its rows; KPIs `by_source` add up to the total.
- [ ] **Step 2: Run, see them fail.**
- [ ] **Step 3: Implement.** Measure the list page before and after with a local instance and the browser (screenshot both).
- [ ] **Step 4: Run** the new tests, `tests/db_pg/test_admin_sessions_*.py`, `tests/test_design_system_contract.py`, `tests/test_openapi_snapshot.py` (refresh with `make update-openapi-snapshot` if response models change).
- [ ] **Step 5: Commit** `feat(admin-sessions): show and filter by session source, client and identity`

---

### Task 6: Viewer fallback for sessions without a file

**Files:**
- Modify: `app/api/admin_sessions.py` (`transcript`, `download`, `search_sessions`), `app/web/router.py` (`/profile/sessions/{filename}` stays file-only; the self list's `download_url` stays null for telemetry-only rows)
- Test: `tests/db_pg/test_admin_sessions_store_fallback.py`

Hook points (verified): `transcript` re-raises the 404 from `_resolve_session_target` after the chat branch; insert: on 404, `store = client_sessions_repo().find_by_legacy_key(f"{username}/{session_file}")`; when found, `turns = legacy_turns(store.events(id), client_session_id=…, client=…)`, `session_dir = username`, and continue the existing code after `parse_jsonl_text` unchanged (same audit `session.transcript_view`). `download`: same lookup, stream `"\n".join(json.dumps(t) for t in turns)` as `application/x-ndjson`. `search_sessions`: a row whose `_search_path` is None but that has a store session is matched with a SQL `content ILIKE :q` over its events (bounded by the same candidate cap), not counted `unresolved`.

- [ ] **Step 1: Failing tests** — a telemetry-only session: transcript `200` with events, download `200` JSONL, search finds a word from its prompt; a missing session still `404`.
- [ ] **Step 2-4:** run, implement, run with `tests/db_pg/test_admin_sessions_search_pg.py`.
- [ ] **Step 5: Commit** `feat(admin-sessions): read telemetry sessions without a transcript file`

---

### Task 7: Documentation, glossary, live check, PR

- Modify `app/user_docs/admin-guide.md` (the "Analyst sessions" part: sources, claimed vs verified, unassigned identities and how to assign them, subagent share); `app/user_docs/privacy-and-your-data.md` (what session telemetry sends and who can read it: the owner and admins); `GLOSSARY.md` (`Session Source`); `docs/api-reference.md` rows for the changed list/KPI fields; changelog fragment:

```markdown
### Added

- Coding-agent sessions received over OpenTelemetry appear in the session list, KPIs and transcript viewer, marked by source (uploaded, telemetry, or both), client and owner status (verified, claimed, assigned, unassigned). A session sent both ways is counted once. Totals of telemetry sessions include subagent calls, shown separately.
```

- Live check: a real Claude Code session with a subagent and a real Codex session through a local instance with telemetry, then `agnes push` of the same sessions; the list shows one row each, numbers match the clients' own reports, the viewer shows both transcripts, KPIs by source add up. Screenshots in the PR body.
- Guards: `python3 scripts/verify_syncmap.py`; changelog/doc tests; draft PR; CI.

## Not in this part

- Session analysis (facets) for telemetry sessions: `record_from_turns(legacy_turns(...), thread_id=client_session_id)` writes the same `("analyst", thread_id)` row; coordinate with the corporate-memory work in keboola/agnes-the-ai-analyst#3367 before adding a second driver.
- Moving file-only sessions and chat onto the store (consolidation spec).
