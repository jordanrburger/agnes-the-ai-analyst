# Session Telemetry, Part 3b: one session, one row (implementation plan)

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to carry out this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A session that reaches Agnes both as telemetry (OTLP, Parts 1 to 3a) and as an uploaded transcript file (`agnes push` into `UsageProcessor.process_session`) appears once in every overview, in either arrival order. Decisions of 2026-10-06 (binding): the file wins for the rows it has and telemetry fills what the file lacks (a Codex file replaces the telemetry rows entirely); a file that arrives first is adopted and completed by later telemetry; two different verified owners stay two rows and the duplicate counter shows it; any store problem while processing a file leaves today's processing exactly as it is.

**Architecture:** The processor hands a file to the session store only when it is that session's own file (Claude: `<sessionId>.jsonl`; Codex: `rollout-<ts>-<sessionId>.jsonl`), a store session for it already exists, the Postgres backend is active and the uploading user is resolved. The hand-off writes the file's events into the store (`source="file"`, owner `Owner(user_id, "upload")`; Claude drops the session's hashed telemetry usage rows, Codex uses `replace_source="telemetry"`), points the store session's `legacy_key` at the upload's own `session_key`, and runs the Part 3a projection inline (a queued job on any failure). From then on the projection owns that key and rebuilds the one summary row from the merged events, so the summary, turns and events of a merged session live under the upload key and every existing consumer (pending lists, file purge, summary lookup by key) keeps working. A file that is first, with telemetry arriving later, is adopted by the projection: when a store session has no `legacy_key` the projection looks for the session's own upload summary row, merges the file from disk and adopts its key. Anything that is not clearly the same session, owner or file is processed exactly as today, and the worst case is a visible duplicate. No schema change, no migration, no new setting.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy and Postgres, the worker job queue (`app/worker`), pytest (`tests/db_pg` integration fixtures).

**Spec:** `docs/superpowers/specs/2026-10-03-session-telemetry-ingest-design.md`, section "One session, one row" (and "Source, client and identity in the overviews" for the `telemetry+upload` value). Where this plan differs from the spec, the user decisions of 2026-10-06 apply: a hand-off also projects inline, adoption happens in the projection and in the hand-off (never in ingest), and the summary key of a merged session is the upload key.

**Executor note:** code blocks are the intended shape, written against the code as of 2026-10-06. Before applying one, read the target function and keep its real names/signatures; where a snippet and the code disagree on an existing name, the code wins and the intent of the snippet stays. All paths are relative to the worktree root; `≈` line numbers are approximate — find the named symbol.

---

## Global Constraints

- **The golden test stays untouched and green after every task:** `tests/db_pg/test_usage_file_path_golden_pg.py` and `tests/fixtures/sessions/usage_file_path_golden.json` are never edited. The same holds for `tests/test_session_processor_usage.py`, `tests/test_session_pipeline.py`, `tests/test_upload_realtime_processing.py`, `tests/test_admin_sessions_cost_and_source.py`, `tests/db_pg/test_usage_processor_turns_pg.py`, `tests/test_usage_processor_turns.py` and `tests/db_pg/test_session_projection_pg.py`.
- **The only edit on the file path** is one early return at the top of `UsageProcessor.process_session` (`services/session_processors/usage.py` ≈59): `hand_off_to_store(...)` returns a positive event count only when the file was merged; otherwise nothing after it changes.
- **Hand-off conditions (all must hold, otherwise today's path):** `repositories.use_pg()`; `user_id is not None`; own-file rule below; `client_sessions_repo().find(client, session_id)` returns a session; the file yields at least one event. Never raises; `SessionOwnerConflict` is logged at INFO, any other exception at WARNING with `exc_info=True`.
- **Own-file rule:** `sid` = first `sessionId` of the parsed (and Codex-converted) turns. Codex when any turn has `client == "codex"`: the file name starts with `rollout-` and ends with `-<sid>.jsonl`. Otherwise Claude: the file name is exactly `<sid>.jsonl`. A subagent transcript (`subagent-1.jsonl`), a resumed or copied-history file, a chat export (`chat-<id>.jsonl`) and a renamed copy are therefore never handed off.
- **Store write:** `append(events, source="file", owner=Owner(user_id, "upload"), received_at=now, replace_source="telemetry" if codex else None, drop_hashed_usage=not codex)`. `drop_hashed_usage` deletes, inside the same transaction and only when the batch holds a `usage` event, the session's rows with `source = 'telemetry'`, `kind = 'usage'` and `starts_with(event_key, 'u:h:')`.
- **Key adoption:** `adopt_legacy_key(session_id, upload_key)` rekeys only a `legacy_key` that is null or starts with `telemetry/`; an existing upload key wins (the second file merges its events but keeps the first key); a key held by another session returns `None`. On a rekey the old key's rows in `usage_turns`, `usage_events` and `usage_session_summary` are deleted, its `session_annotations` row moves to the new key when the new key has none, and `projected_revision` is set to null, all in one transaction under `FOR UPDATE` on the session row.
- **After a hand-off:** `project_session(store_session_id)` inline; on any exception `enqueue_projection(store_session_id)`; on a failure of that too, a WARNING. Never raises.
- **File-first adoption (in `project_session`, only when `legacy_key` is null):** candidates come from `UsagePgRepository.own_file_summaries(client, client_session_id)` (rows with `origin IS NULL` and a non-null `user_id`, ordered by `session_file COLLATE "C"`); a candidate is skipped when the store session has a verified owner (`token` or `upload`) other than the row's `user_id`, or when its file is not on disk (`uploaded_file_path`). Never raises.
- **`origin`:** `telemetry` for a store-only session, `telemetry+upload` when `client_sessions.has_file` is true. `source` in the overview rows takes the same two values; the `source` filter vocabulary is unchanged (`telemetry` matches both, `upload` matches only rows with a null `origin`).
- **Unchanged:** no Alembic revision, no `src/db.py` step, no new environment variable, setting, job kind or endpoint, no change to `ingest`, the OTLP route, the purge or retention code.
- No comments in added or changed lines. One changelog fragment, `changelog.d/session-telemetry-merge-uploads.md`. User docs and `GLOSSARY.md` change in the same PR.

## Review Focus

1. **The file path drifts for a session with no telemetry** (break nothing). Pinned in Task 1 (`test_a_duckdb_instance_never_touches_the_store`, `test_a_session_with_no_telemetry_takes_todays_path_and_writes_nothing_to_the_store`, `test_a_store_that_fails_leaves_todays_rows`, plus the untouched golden tests) and Task 3 (`test_any_store_failure_leaves_todays_row`).
2. **A session is counted twice.** Pinned in Task 3 (`test_telemetry_first_then_a_claude_file_is_one_row_and_keeps_subagent_tokens`, `test_telemetry_first_then_a_codex_file_replaces_the_telemetry_rows`, `test_proxy_hashed_usage_is_replaced_by_the_files_usage`) and Task 4 (`test_file_first_then_telemetry_adopts_the_upload_row`); `duplicate_summaries` is asserted 0 in each.
3. **Two people are mixed into one row.** Pinned in Task 3 (`test_two_verified_owners_keep_two_rows_and_the_counter_shows_it`, `test_a_file_without_a_resolved_user_is_not_handed_off`) and Task 4 (`test_file_first_with_a_different_verified_owner_is_not_adopted`).
4. **A file that is not the session's own is handed off.** Pinned in Task 3 (`test_own_session_rule`, `test_only_the_sessions_own_file_is_handed_off`) and Task 2 (`test_own_file_summaries_pick_the_sessions_own_upload_rows`).
5. **A merged session lingers, shows as pending, or loses data.** Pinned in Task 4 (`test_a_handed_off_file_is_not_pending`, `test_purging_the_owner_removes_a_merged_session_everywhere`, `test_a_reprocess_after_a_merge_rebuilds_the_same_single_row`, `test_file_first_whose_file_is_gone_is_projected_under_its_own_key`) and Task 2 (`test_adopting_a_key_clears_the_old_projection_and_moves_its_annotation`).

## File Structure

| File | Responsibility |
|---|---|
| `tests/test_usage_hand_off_guard.py`, `tests/db_pg/test_usage_hand_off_guard_pg.py` | (create) characterization tests that pin today's file path, green before any code change |
| `src/session_telemetry/transcript.py` | (modify) `events_from_transcript(lines, *, client=None)` accepts already converted lines |
| `src/repositories/client_sessions_pg.py` | (modify) `drop_hashed_usage` on `append`/`append_in`/`_append_session`; `adopt_legacy_key` |
| `src/repositories/usage_pg.py` | (modify) `own_file_summaries` |
| `services/session_processors/telemetry_merge.py` | (create) `own_session`, `uploaded_file_path`, `merge_file_into_store`, `hand_off_to_store`, `adopt_uploaded_file` |
| `services/session_processors/usage.py` | (modify) the early return |
| `src/session_telemetry/projection.py` | (modify) file-first adoption, `telemetry+upload` origin |
| `app/web/templates/admin_sessions.html` | (modify) label and chip for `telemetry+upload` |
| `app/user_docs/admin-guide.md`, `GLOSSARY.md`, `docs/api-reference.md`, `changelog.d/session-telemetry-merge-uploads.md` | docs |
| `tests/test_session_telemetry_transcript.py`, `tests/db_pg/test_client_sessions_pg.py`, `tests/db_pg/test_usage_projection_writes_pg.py`, `tests/test_telemetry_merge.py`, `tests/db_pg/test_session_file_merge_pg.py`, `tests/db_pg/test_session_file_first_pg.py`, `tests/db_pg/test_admin_sessions_sources_pg.py` | tests |

Order: 1 → 2 → 3 → 4 → 5.

---

### Task 1: Pin the file path for sessions that have no telemetry

**Files:**
- Create: `tests/test_usage_hand_off_guard.py`, `tests/db_pg/test_usage_hand_off_guard_pg.py`

**Interfaces:**
- Consumes: `UsageProcessor().process_session(path, username, session_key, conn, *, user_id)` (`services/session_processors/usage.py` ≈59); `usage_event_rows`, `compute_summary`, `iter_events`, `MarketplaceItemLookup` from `services.session_processors.usage_lib`; `parse_jsonl` from `services.session_pipeline.lib`; the golden module's `pg_instance` fixture (`tests/db_pg/test_usage_file_path_golden_pg.py`); `_fresh_db(tmp_path, monkeypatch)` (`tests/test_session_processor_usage.py`); `tests.session_telemetry_fixtures.fixture_dir`.
- Produces: tests only. Both files pass on the current code (they are characterization tests: they record what the file path does today and keep recording it while Tasks 2 to 4 change what surrounds it).

- [ ] **Step 1: Write the DuckDB guard** — `tests/test_usage_hand_off_guard.py`:

```python
from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_session_processor_usage import _fresh_db

FIXTURES = Path(__file__).parent / "fixtures" / "sessions" / "usage"
NAMES = ["simple_bash.jsonl", "subagent.jsonl", "mixed.jsonl", "tool_error.jsonl"]


def _store_must_not_be_touched(*args, **kwargs):
    raise AssertionError("the session store must not be touched on a DuckDB instance")


def _session_id(turns: list[dict], session_key: str) -> str:
    return next((t["sessionId"] for t in turns if t.get("sessionId")), session_key)


@pytest.mark.parametrize("name", NAMES)
def test_a_duckdb_instance_never_touches_the_store(name, tmp_path, monkeypatch):
    from services.session_pipeline.lib import parse_jsonl
    from services.session_processors.usage import UsageProcessor
    from services.session_processors.usage_lib import MarketplaceItemLookup, compute_summary, iter_events, usage_event_rows
    from src.repositories import usage_repo

    conn = _fresh_db(tmp_path, monkeypatch)
    monkeypatch.setattr("src.repositories.client_sessions_repo", _store_must_not_be_touched)
    path = FIXTURES / name
    key = f"u1/{name}"
    UsageProcessor().process_session(path, "alice@example.com", key, conn, user_id="u1")

    turns = parse_jsonl(path)
    rows = usage_event_rows(
        list(iter_events(turns)),
        session_id=_session_id(turns, key),
        session_file=key,
        username="alice@example.com",
        user_id="u1",
        lookup=MarketplaceItemLookup(),
    )
    expected = compute_summary(turns, rows)
    summary = usage_repo().get_session_summary(key)
    assert summary["tool_calls"] == expected["tool_calls"]
    assert summary["input_tokens"] == expected["input_tokens"]
    assert conn.execute("SELECT COUNT(*) FROM usage_events WHERE session_file = ?", [key]).fetchone()[0] == len(rows)
```

- [ ] **Step 2: Write the Postgres guard** — `tests/db_pg/test_usage_hand_off_guard_pg.py`:

```python
from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg.test_usage_file_path_golden_pg import GOLDEN, _count, _process_all, _snapshot, pg_instance  # noqa: F401
from tests.session_telemetry_fixtures import fixture_dir

pytestmark = pytest.mark.integration

CLAUDE_RICH = "e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7"


def _own_named_file(tmp_path: Path) -> tuple[Path, str]:
    directory = tmp_path / "user_sessions" / "u1"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{CLAUDE_RICH}.jsonl"
    target.write_text((fixture_dir("claude_rich") / "transcript.jsonl").read_text())
    return target, f"u1/{CLAUDE_RICH}.jsonl"


def _process(path: Path, key: str) -> None:
    from services.session_processors.usage import UsageProcessor

    UsageProcessor().process_session(path, "alice@example.com", key, None, user_id="u1")


def _expected(path: Path, key: str):
    from services.session_pipeline.lib import parse_jsonl
    from services.session_processors.usage_lib import MarketplaceItemLookup, compute_summary, iter_events, usage_event_rows

    turns = parse_jsonl(path)
    rows = usage_event_rows(
        list(iter_events(turns)),
        session_id=CLAUDE_RICH,
        session_file=key,
        username="alice@example.com",
        user_id="u1",
        lookup=MarketplaceItemLookup(),
    )
    return compute_summary(turns, rows), rows


def _assert_todays_rows(engine, path: Path, key: str) -> None:
    summary, rows = _expected(path, key)
    with engine.connect() as conn:
        stored = conn.execute(
            sa.text(
                "select tool_calls, input_tokens, output_tokens, assistant_messages, origin "
                "from usage_session_summary where session_file = :k"
            ),
            {"k": key},
        ).one()
        ids = set(conn.execute(sa.text("select id from usage_events where session_file = :k"), {"k": key}).scalars())
    assert tuple(stored) == (
        summary["tool_calls"],
        summary["input_tokens"],
        summary["output_tokens"],
        summary["assistant_messages"],
        None,
    )
    assert ids == {row["id"] for row in rows}
    assert _count(engine, "select count(*) from usage_turns where session_file = '" + key + "'") > 0


def test_a_session_with_no_telemetry_takes_todays_path_and_writes_nothing_to_the_store(pg_instance, tmp_path):
    path, key = _own_named_file(tmp_path)
    _process(path, key)
    _assert_todays_rows(pg_instance, path, key)
    assert _count(pg_instance, "select count(*) from client_sessions") == 0
    assert _count(pg_instance, "select count(*) from client_session_events") == 0
    assert _count(pg_instance, "select count(*) from jobs where kind = 'client-session-projection'") == 0


def test_a_store_that_fails_leaves_todays_rows(pg_instance, tmp_path, monkeypatch):
    def broken():
        raise RuntimeError("store down")

    monkeypatch.setattr("src.repositories.client_sessions_repo", broken)
    path, key = _own_named_file(tmp_path)
    _process(path, key)
    _assert_todays_rows(pg_instance, path, key)


def test_the_golden_rows_are_still_what_the_file_path_writes(pg_instance, tmp_path):
    import json

    _process_all(tmp_path)
    assert _snapshot(pg_instance) == json.loads(GOLDEN.read_text())
```

- [ ] **Step 3: Run on the unchanged code** → all PASS:

```bash
source .venv/bin/activate
.venv/bin/pytest tests/test_usage_hand_off_guard.py tests/db_pg/test_usage_hand_off_guard_pg.py \
  tests/db_pg/test_usage_file_path_golden_pg.py -q -n 2
```

If a fixture name in `NAMES` does not exist under `tests/fixtures/sessions/usage/`, substitute the closest existing one; if `jobs` has no `kind` column under that name, use the column the 3a test `_jobs` helper in `tests/db_pg/test_session_projection_pg.py` selects.

- [ ] **Step 4: Commit:** `test(usage): pin the file path for sessions that have no telemetry` (trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`).

---

### Task 2: Store and transcript building blocks

**Files:**
- Modify: `src/session_telemetry/transcript.py`, `src/repositories/client_sessions_pg.py`, `src/repositories/usage_pg.py`
- Test: `tests/test_session_telemetry_transcript.py`, `tests/db_pg/test_client_sessions_pg.py`, `tests/db_pg/test_usage_projection_writes_pg.py`

**Interfaces (produces):**
- `events_from_transcript(lines: list[Any], *, client: str | None = None) -> tuple[str, str, list[SessionEvent]]` (when `client` is given the lines are taken as already converted)
- `ClientSessionsPgRepository.append(..., *, replace_source=None, drop_hashed_usage: bool = False)`, the same keyword on `append_in`
- `ClientSessionsPgRepository.adopt_legacy_key(session_id: str, legacy_key: str) -> str | None`
- `UsagePgRepository.own_file_summaries(client: str, client_session_id: str) -> list[dict]` (`{"session_file", "user_id"}`)

**Breaks-nothing guard:** every existing test in `tests/test_session_telemetry_transcript.py`, `tests/db_pg/test_client_sessions_pg.py` and `tests/db_pg/test_usage_projection_writes_pg.py` passes unchanged.

Measured facts (fixtures, 2026-10-06): `events_from_transcript` over a Codex rollout converted by `parse_jsonl` and passed with `client="codex"` equals `events_from_transcript` over the raw lines, for `codex_basic` and `codex_multi`; the same holds for `claude_rich` and `claude_subagent_tool` with `client="claude_code"`.

- [ ] **Step 1: Failing tests.**

Append to `tests/test_session_telemetry_transcript.py` (add `import pytest` and extend the fixtures import to `from tests.session_telemetry_fixtures import fixture_dir, transcript_lines`):

```python
@pytest.mark.parametrize("name", ["codex_basic", "codex_multi"])
def test_a_converted_codex_rollout_reads_like_the_raw_one(name):
    from services.session_pipeline.lib import parse_jsonl

    converted = parse_jsonl(fixture_dir(name) / "rollout.jsonl")
    assert events_from_transcript(converted, client="codex") == events_from_transcript(transcript_lines(name))


@pytest.mark.parametrize("name", ["claude_rich", "claude_subagent_tool"])
def test_naming_the_client_changes_nothing_for_claude(name):
    from services.session_pipeline.lib import parse_jsonl

    parsed = parse_jsonl(fixture_dir(name) / "transcript.jsonl")
    assert events_from_transcript(parsed, client="claude_code") == events_from_transcript(transcript_lines(name))
```

Append to `tests/db_pg/test_client_sessions_pg.py` (uses `repo`, `T0`, `_turn`, `_projected`, `make_event`; add `_rows`):

```python
def _rows(engine, table: str, key: str) -> int:
    with engine.connect() as conn:
        return conn.execute(sa.text(f"select count(*) from {table} where session_file = :k"), {"k": key}).scalar_one()


def test_a_file_replaces_hashed_telemetry_usage_but_not_a_named_one(repo):
    repo.append(
        [
            make_event("claude_code", "s1", "u:h:" + "a" * 32, "usage", T0, model="m", input_tokens=5),
            make_event("claude_code", "s1", "u:sub1", "usage", T0, model="m", input_tokens=7, agent="general-purpose"),
        ],
        source="telemetry",
        received_at=T0,
    )
    [result] = repo.append(
        [make_event("claude_code", "s1", "u:req9", "usage", T0, model="m", input_tokens=5)],
        source="file",
        received_at=T0,
        drop_hashed_usage=True,
    )
    assert result.changed
    assert sorted(e["event_key"] for e in repo.events(result.session_id)) == ["u:req9", "u:sub1"]


def test_hashed_usage_stays_when_the_file_brings_none(repo):
    repo.append(
        [make_event("claude_code", "s1", "u:h:" + "b" * 32, "usage", T0, model="m", input_tokens=5)],
        source="telemetry",
        received_at=T0,
    )
    [result] = repo.append(
        [make_event("claude_code", "s1", "p:1", "prompt", T0, content="hi")],
        source="file",
        received_at=T0,
        drop_hashed_usage=True,
    )
    assert sorted(e["event_key"] for e in repo.events(result.session_id)) == ["p:1", "u:h:" + "b" * 32]


def test_a_files_own_hashed_usage_is_never_dropped(repo):
    key = "u:h:" + "c" * 32
    usage = [make_event("claude_code", "s1", key, "usage", T0, model="m", input_tokens=5)]
    repo.append(usage, source="file", received_at=T0)
    [result] = repo.append(usage, source="file", received_at=T0, drop_hashed_usage=True)
    assert [e["event_key"] for e in repo.events(result.session_id)] == [key]


def test_adopting_a_key_clears_the_old_projection_and_moves_its_annotation(repo, pg_engine_with_schema):
    repo.append(_turn("a1"), source="telemetry", received_at=T0)
    sid = repo.find("claude_code", "a1")["id"]
    repo.reserve_legacy_key(sid, "telemetry/a1.jsonl", "telemetry/x-a1.jsonl")
    _projected(pg_engine_with_schema, "telemetry/a1.jsonl")
    with pg_engine_with_schema.begin() as conn:
        repo.mark_projected_in(conn, sid, 1)
    assert repo.adopt_legacy_key(sid, "u1/a1.jsonl") == "u1/a1.jsonl"
    session = repo.get(sid)
    assert session["legacy_key"] == "u1/a1.jsonl" and session["projected_revision"] is None
    for table in ("usage_session_summary", "usage_turns", "usage_events"):
        assert _rows(pg_engine_with_schema, table, "telemetry/a1.jsonl") == 0
    assert _rows(pg_engine_with_schema, "session_annotations", "u1/a1.jsonl") == 1
    assert _rows(pg_engine_with_schema, "session_annotations", "telemetry/a1.jsonl") == 0


def test_adopting_a_key_on_an_unprojected_session_just_sets_it(repo):
    repo.append(_turn("a2"), source="telemetry", received_at=T0)
    sid = repo.find("claude_code", "a2")["id"]
    assert repo.adopt_legacy_key(sid, "u1/a2.jsonl") == "u1/a2.jsonl"
    assert repo.get(sid)["legacy_key"] == "u1/a2.jsonl"
    assert repo.adopt_legacy_key(sid, "u1/a2.jsonl") == "u1/a2.jsonl"


def test_an_adopted_upload_key_is_kept_by_a_second_file(repo):
    repo.append(_turn("a3"), source="telemetry", received_at=T0)
    sid = repo.find("claude_code", "a3")["id"]
    repo.adopt_legacy_key(sid, "u1/a3.jsonl")
    assert repo.adopt_legacy_key(sid, "u2/a3.jsonl") == "u1/a3.jsonl"
    assert repo.get(sid)["legacy_key"] == "u1/a3.jsonl"


def test_adopting_a_taken_key_changes_nothing(repo):
    repo.append(_turn("a4"), source="telemetry", received_at=T0)
    repo.append(_turn("a5"), source="telemetry", received_at=T0)
    one, two = repo.find("claude_code", "a4")["id"], repo.find("claude_code", "a5")["id"]
    repo.adopt_legacy_key(one, "u1/shared.jsonl")
    assert repo.adopt_legacy_key(two, "u1/shared.jsonl") is None
    assert repo.get(two)["legacy_key"] is None


def test_adopting_for_an_unknown_session_does_nothing(repo):
    assert repo.adopt_legacy_key("gone", "u1/x.jsonl") is None
```

Append to `tests/db_pg/test_usage_projection_writes_pg.py` (uses the `usage` fixture):

```python
def _upload(usage, key: str, session_id: str, *, user_id: str | None = "u1", origin: str | None = None) -> None:
    usage.upsert_summary(
        {"session_file": key, "session_id": session_id, "username": "a@x", "user_id": user_id, "origin": origin},
        processor_version=13,
    )


def test_own_file_summaries_pick_the_sessions_own_upload_rows(usage):
    sid = "7e57ed00-0000-4000-8000-000000000001"
    _upload(usage, f"u1/{sid}.jsonl", sid)
    _upload(usage, f"u2/{sid}.jsonl", sid, user_id="u2")
    _upload(usage, "u1/subagent-1.jsonl", sid)
    _upload(usage, "u1/resumed.jsonl", sid)
    _upload(usage, f"telemetry/{sid}.jsonl", sid, origin="telemetry")
    _upload(usage, f"u3/{sid}.jsonl", sid, user_id=None)
    assert usage.own_file_summaries("claude_code", sid) == [
        {"session_file": f"u1/{sid}.jsonl", "user_id": "u1"},
        {"session_file": f"u2/{sid}.jsonl", "user_id": "u2"},
    ]
    assert usage.own_file_summaries("codex", sid) == []


def test_a_codex_own_file_is_the_rollout_ending_in_the_session_id(usage):
    sid = "01a102ce-f1b0-7c61-ac9f-134cd38b388c"
    rollout = f"u1/rollout-2026-10-03T17-28-00-{sid}.jsonl"
    _upload(usage, rollout, sid)
    _upload(usage, f"u1/{sid}.jsonl", sid)
    assert [r["session_file"] for r in usage.own_file_summaries("codex", sid)] == [rollout]
```

- [ ] **Step 2: Run** → new tests FAIL (`TypeError` on `client=`, `drop_hashed_usage`, `AttributeError` on `adopt_legacy_key`, `own_file_summaries`):

```bash
.venv/bin/pytest tests/test_session_telemetry_transcript.py tests/db_pg/test_client_sessions_pg.py \
  tests/db_pg/test_usage_projection_writes_pg.py -q -n 2
```

- [ ] **Step 3: Implement.**

`src/session_telemetry/transcript.py`: change the head of `events_from_transcript` to

```python
def events_from_transcript(lines: list[Any], *, client: str | None = None) -> tuple[str, str, list[SessionEvent]]:
    if client is None:
        client = "claude_code"
        first = next((line for line in lines if isinstance(line, dict)), None)
        if is_codex_rollout(first):
            lines, client = convert(lines), "codex"
```

and leave the rest of the function unchanged.

`src/repositories/client_sessions_pg.py`: add a module constant next to `_PROJECTED_TABLES`

```python
_USAGE_ROW_TABLES = ("usage_turns", "usage_events", "usage_session_summary")
_PROJECTION_KEY_PREFIX = "telemetry/"
```

add the keyword `drop_hashed_usage: bool = False` after `replace_source` in `append` and `append_in` (pass it through, and as the last positional argument of `_append_session`), and in `_append_session` directly after the `if replace_source:` block:

```python
        if drop_hashed_usage and any(event.kind == "usage" for event in events):
            removed += conn.execute(
                sa.text(
                    "delete from client_session_events where part = :p and session_id = :sid "
                    "and source = 'telemetry' and kind = 'usage' and starts_with(event_key, 'u:h:')"
                ),
                {"p": part, "sid": sid},
            ).rowcount
```

Add the method next to `reserve_legacy_key`:

```python
    def adopt_legacy_key(self, session_id: str, legacy_key: str) -> str | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text("select legacy_key from client_sessions where id = :id for update"), {"id": session_id}
            ).first()
            if row is None:
                return None
            held = row.legacy_key
            if held == legacy_key or (held is not None and not held.startswith(_PROJECTION_KEY_PREFIX)):
                return held
            taken = conn.execute(
                sa.text("select 1 from client_sessions where legacy_key = :k and id <> :id"),
                {"k": legacy_key, "id": session_id},
            ).first()
            if taken is not None:
                return None
            conn.execute(
                sa.text("update client_sessions set legacy_key = :k, projected_revision = null where id = :id"),
                {"k": legacy_key, "id": session_id},
            )
            if held is not None:
                for table in _USAGE_ROW_TABLES:
                    conn.execute(
                        sa.text(f"delete from {quote_ident(table)} where session_file = :old"), {"old": held}
                    )
                conn.execute(
                    sa.text(
                        "update session_annotations set session_file = :new where session_file = :old "
                        "and not exists (select 1 from session_annotations where session_file = :new)"
                    ),
                    {"new": legacy_key, "old": held},
                )
        return legacy_key
```

`src/repositories/usage_pg.py`: add next to `session_ids_claimed_by_other_files`:

```python
    def own_file_summaries(self, client: str, client_session_id: str) -> list[dict]:
        base = "regexp_replace(session_file, '^.*/', '')"
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT session_file, user_id FROM usage_session_summary "
                        "WHERE session_id = :sid AND origin IS NULL AND user_id IS NOT NULL AND ("
                        f"(:client = 'claude_code' AND {base} = :name) OR "
                        f"(:client = 'codex' AND starts_with({base}, 'rollout-') "
                        f"AND right({base}, char_length(:suffix)) = :suffix)"
                        ') ORDER BY session_file COLLATE "C"'
                    ),
                    {
                        "sid": client_session_id,
                        "client": client,
                        "name": f"{client_session_id}.jsonl",
                        "suffix": f"-{client_session_id}.jsonl",
                    },
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]
```

`usage_session_summary` has no index on `session_id` (its key is `session_file`); the query runs once per session, on its first projection, so no index is added in this part.

- [ ] **Step 4: Run** → all PASS:

```bash
.venv/bin/pytest tests/test_session_telemetry_transcript.py tests/test_session_telemetry_legacy_turns.py \
  tests/test_session_telemetry_codex.py tests/db_pg/test_client_sessions_pg.py tests/db_pg/test_session_telemetry_ingest.py \
  tests/db_pg/test_usage_projection_writes_pg.py tests/db_pg/test_repo_method_parity.py \
  tests/db_pg/test_usage_file_path_golden_pg.py tests/db_pg/test_session_projection_pg.py -q -n 2
```

- [ ] **Step 5: Commit:** `feat(session-telemetry): store support for merging an uploaded file into a telemetry session`

---

### Task 3: The hand-off from the usage processor (telemetry first, then the file)

**Files:**
- Create: `services/session_processors/telemetry_merge.py`, `tests/test_telemetry_merge.py`, `tests/db_pg/test_session_file_merge_pg.py`
- Modify: `services/session_processors/usage.py`

**Interfaces:**
- Consumes: Task 2 `events_from_transcript(..., client=)`, `append(..., drop_hashed_usage=)`, `adopt_legacy_key`; existing `client_sessions_repo().find(client, client_session_id)`, `Owner`, `SessionOwnerConflict`, `VERIFIED_SOURCES` (`src/repositories/client_sessions_pg.py`); `project_session` (`src/session_telemetry/projection.py`); `enqueue_projection` (`app/worker/kinds_client_session_projection.py`); `session_roots` (`src/session_purge.py`); `parse_jsonl`.
- Produces in `telemetry_merge`: `own_session(file_name: str, turns: Sequence[Mapping[str, Any]]) -> tuple[str, str] | None`; `uploaded_file_path(session_key: str) -> Path | None`; `merge_file_into_store(session_key: str, file_name: str, user_id: str | None, turns: list[dict]) -> Merged | None` with `Merged(session_id: str, events: int)`; `hand_off_to_store(session_key: str, file_name: str, user_id: str | None, turns: list[dict]) -> int` (events merged, `0` when not handled; never raises); `adopt_uploaded_file(session: Mapping[str, Any]) -> bool` (Task 4 uses it).

**Breaks-nothing guard:** Task 1's tests, the golden test and `tests/db_pg/test_session_projection_pg.py` pass unchanged. The module reaches the store through `repositories.client_sessions_repo()` and `repositories.use_pg()` (module attribute access, `from src import repositories`), so Task 1's monkeypatch of `src.repositories.client_sessions_repo` keeps working.

- [ ] **Step 1: Failing tests.**

`tests/test_telemetry_merge.py`:

```python
from __future__ import annotations

import pytest

SID = "e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7"
CODEX_SID = "01a102ce-f1b0-7c61-ac9f-134cd38b388c"
CLAUDE = [{"sessionId": SID, "type": "user"}]
CODEX = [{"sessionId": CODEX_SID, "type": "user", "client": "codex"}]


@pytest.mark.parametrize(
    ("file_name", "turns", "expected"),
    [
        (f"{SID}.jsonl", CLAUDE, ("claude_code", SID)),
        ("resumed.jsonl", CLAUDE, None),
        ("subagent-1.jsonl", CLAUDE, None),
        (f"chat-{SID}.jsonl", CLAUDE, None),
        (f"{SID}.jsonl.bak", CLAUDE, None),
        (f"rollout-2026-10-03T17-28-00-{CODEX_SID}.jsonl", CODEX, ("codex", CODEX_SID)),
        (f"{CODEX_SID}.jsonl", CODEX, None),
        ("rollout-2026-10-03T17-28-00-other.jsonl", CODEX, None),
        (f"rollout-2026-10-03T17-28-00-{CODEX_SID}.jsonl", CLAUDE, None),
        (f"{SID}.jsonl", [], None),
        (f"{SID}.jsonl", [{"type": "user"}], None),
    ],
)
def test_own_session_rule(file_name, turns, expected):
    from services.session_processors.telemetry_merge import own_session

    assert own_session(file_name, turns) == expected


def test_an_uploaded_file_path_is_contained_in_a_session_root(tmp_path, monkeypatch):
    from services.session_processors.telemetry_merge import uploaded_file_path

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    directory = tmp_path / "user_sessions" / "u1"
    directory.mkdir(parents=True)
    (directory / "a.jsonl").write_text("{}\n")
    assert uploaded_file_path("u1/a.jsonl") == (directory / "a.jsonl").resolve()
    assert uploaded_file_path("u1/missing.jsonl") is None
    assert uploaded_file_path("a.jsonl") is None
    assert uploaded_file_path("../u1/a.jsonl") is None
    assert uploaded_file_path("u1/../u1/a.jsonl") is None
```

`tests/db_pg/test_session_file_merge_pg.py`:

```python
from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from src.session_telemetry.transcript import events_from_transcript
from tests.session_telemetry_fixtures import batches, fixture_dir, transcript_lines

pytestmark = pytest.mark.integration

PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}
CLAUDE_RICH = "e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7"
SUBAGENT = "1ebb6a15-81a1-4d05-91af-2f48c14ed36d"
CODEX = "01a102ce-f1b0-7c61-ac9f-134cd38b388c"
CODEX_FILE = f"rollout-2026-10-03T17-28-00-{CODEX}.jsonl"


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
    users_repo().create("u-bob", "bob@example.com", "Bob")
    yield pg_engine_with_schema
    db_pg.dispose()


def _ids(engine) -> set[str]:
    with engine.connect() as conn:
        return set(conn.execute(sa.text("select id from client_sessions")).scalars())


def _ingest(engine, name: str, user: dict = PERSON) -> str:
    before = _ids(engine)
    for signal, body in batches(name):
        ingest(signal, body, token_user=user, token_id="tok")
    (sid,) = _ids(engine) - before
    return sid


def _all(engine, sql: str, **params) -> list:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql), params)]


def _upload(tmp_path: Path, user_id: str, name: str, fixture: str, file: str | None = None) -> Path:
    source = fixture_dir(fixture) / (file or ("rollout.jsonl" if fixture.startswith("codex") else "transcript.jsonl"))
    target = tmp_path / "user_sessions" / user_id / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source.read_text())
    return target


def _process(path: Path, user_id: str | None, email: str = "anna@example.com"):
    from services.session_processors.usage import UsageProcessor

    return UsageProcessor().process_session(path, email, f"{path.parent.name}/{path.name}", None, user_id=user_id)


def _store_usage(sid: str) -> int:
    from src.repositories import client_sessions_repo

    return sum(r["input_tokens"] or 0 for r in client_sessions_repo().events(sid) if r["kind"] == "usage")


def _file_usage(fixture: str) -> int:
    return sum(e.input_tokens or 0 for e in events_from_transcript(transcript_lines(fixture))[2] if e.kind == "usage")


def _duplicates() -> int:
    from src.repositories import client_sessions_repo

    return client_sessions_repo().ingest_status()["duplicate_summaries"]


def test_telemetry_first_then_a_claude_file_is_one_row_and_keeps_subagent_tokens(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    assert _all(pg_factories, "select session_file from usage_session_summary") == [(f"telemetry/{SUBAGENT}.jsonl",)]
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    result = _process(path, "u-anna")
    key = f"u-anna/{SUBAGENT}.jsonl"
    merged = _store_usage(sid)
    assert merged > _file_usage("claude_subagent_tool") and result.items_count > 0
    assert _all(
        pg_factories, "select session_file, origin, username, user_id, input_tokens from usage_session_summary"
    ) == [(key, "telemetry+upload", "anna@example.com", "u-anna", merged)]
    session = client_sessions_repo().get(sid)
    assert (session["legacy_key"], session["has_file"], session["owner_source"]) == (key, True, "token")
    assert _all(pg_factories, "select count(*) from usage_turns where session_file = :k and agent is not null", k=key)[0][0] > 0
    assert _all(pg_factories, "select count(*) from usage_turns where session_file like 'telemetry/%'") == [(0,)]
    assert _all(pg_factories, "select count(*) from usage_events where session_file like 'telemetry/%'") == [(0,)]
    assert _duplicates() == 0


def test_telemetry_first_then_a_codex_file_replaces_the_telemetry_rows(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "codex_basic")
    project_session(sid)
    path = _upload(tmp_path, "u-anna", CODEX_FILE, "codex_basic")
    _process(path, "u-anna")
    key = f"u-anna/{CODEX_FILE}"
    assert {e["source"] for e in client_sessions_repo().events(sid)} == {"file"}
    assert _all(pg_factories, "select session_file, origin, input_tokens from usage_session_summary") == [
        (key, "telemetry+upload", _file_usage("codex_basic"))
    ]
    assert {r[0] for r in _all(pg_factories, "select surface from usage_turns where session_file = :k", k=key)} == {"codex"}
    assert _duplicates() == 0


def test_two_verified_owners_keep_two_rows_and_the_counter_shows_it(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    before = client_sessions_repo().get(sid)
    path = _upload(tmp_path, "u-bob", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    _process(path, "u-bob", "bob@example.com")
    after = client_sessions_repo().get(sid)
    assert (after["owner_user_id"], after["has_file"], after["revision"]) == ("u-anna", False, before["revision"])
    assert {e["source"] for e in client_sessions_repo().events(sid)} == {"telemetry"}
    assert _all(pg_factories, "select session_file, origin, username from usage_session_summary order by session_file") == [
        (f"telemetry/{CLAUDE_RICH}.jsonl", "telemetry", "anna@example.com"),
        (f"u-bob/{CLAUDE_RICH}.jsonl", None, "bob@example.com"),
    ]
    assert _duplicates() == 1


@pytest.mark.parametrize("failing", ["find", "append", "adopt_legacy_key"])
def test_any_store_failure_leaves_todays_row(pg_factories, tmp_path, monkeypatch, failing):
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)

    def broken(self, *args, **kwargs):
        raise RuntimeError("store down")

    monkeypatch.setattr(ClientSessionsPgRepository, failing, broken)
    path = _upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    result = _process(path, "u-anna")
    assert result.items_count > 0
    key = f"u-anna/{CLAUDE_RICH}.jsonl"
    assert _all(pg_factories, "select origin, input_tokens from usage_session_summary where session_file = :k", k=key) == [
        (None, _file_usage("claude_rich"))
    ]
    assert _all(pg_factories, "select count(*) from usage_session_summary where session_file = :k2", k2=f"telemetry/{CLAUDE_RICH}.jsonl") == [(1,)]
    assert _duplicates() == 1


@pytest.mark.parametrize(
    ("telemetry", "fixture", "file", "name"),
    [
        ("claude_subagent_tool", "claude_subagent_tool", "subagent-1.jsonl", "subagent-1.jsonl"),
        ("claude_rich", "claude_rich", "transcript.jsonl", "resumed.jsonl"),
        ("claude_rich", "claude_rich", "transcript.jsonl", f"chat-{CLAUDE_RICH}.jsonl"),
        ("codex_basic", "codex_basic", "rollout.jsonl", "copied-rollout.jsonl"),
    ],
)
def test_only_the_sessions_own_file_is_handed_off(pg_factories, tmp_path, telemetry, fixture, file, name):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, telemetry)
    project_session(sid)
    before = client_sessions_repo().get(sid)
    path = _upload(tmp_path, "u-anna", name, fixture, file)
    _process(path, "u-anna")
    after = client_sessions_repo().get(sid)
    assert (after["has_file"], after["revision"], after["legacy_key"]) == (False, before["revision"], before["legacy_key"])
    assert _all(pg_factories, "select origin from usage_session_summary where session_file = :k", k=f"u-anna/{name}") == [(None,)]


def test_a_file_without_a_resolved_user_is_not_handed_off(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    path = _upload(tmp_path, "orphan-dir", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    _process(path, None, "orphan-dir")
    assert client_sessions_repo().get(sid)["has_file"] is False
    assert _all(pg_factories, "select origin from usage_session_summary where session_file = :k", k=f"orphan-dir/{CLAUDE_RICH}.jsonl") == [(None,)]


def test_proxy_hashed_usage_is_replaced_by_the_files_usage(pg_factories, tmp_path):
    import json
    from datetime import UTC, datetime, timedelta

    from src.repositories import client_sessions_repo
    from src.repositories.client_sessions_pg import Owner
    from src.session_telemetry.events import make_event

    sid_text = "5e55ed00-0000-4000-8000-0000000000aa"
    at = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
    store = client_sessions_repo()
    store.append(
        [
            make_event("claude_code", sid_text, "p:telemetry-1", "prompt", at, content="hi"),
            make_event("claude_code", sid_text, "u:h:" + "d" * 32, "usage", at + timedelta(seconds=5), model="claude-opus-5", input_tokens=3, output_tokens=4),
        ],
        source="telemetry",
        owner=Owner("u-anna", "token"),
    )
    lines = [
        {"type": "user", "sessionId": sid_text, "uuid": "u1", "timestamp": "2026-10-04T08:00:00.000Z", "message": {"content": "hi"}},
        {
            "type": "assistant", "sessionId": sid_text, "uuid": "a1", "requestId": "req1",
            "timestamp": "2026-10-04T08:00:06.000Z",
            "message": {"id": "msg1", "model": "claude-opus-5", "usage": {"input_tokens": 3, "output_tokens": 4}, "content": [{"type": "text", "text": "fine"}]},
        },
    ]
    path = tmp_path / "user_sessions" / "u-anna" / f"{sid_text}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    _process(path, "u-anna")
    session = store.find("claude_code", sid_text)
    usage = [(e["event_key"], e["input_tokens"]) for e in store.events(session["id"]) if e["kind"] == "usage"]
    assert usage == [("u:req1", 3)]
    assert _all(pg_factories, "select input_tokens, output_tokens from usage_session_summary") == [(3, 4)]
    assert _duplicates() == 0


def test_a_failing_inline_projection_queues_a_job(pg_factories, tmp_path, monkeypatch):
    from src.repositories import client_sessions_repo
    from src.session_telemetry import projection

    sid = _ingest(pg_factories, "claude_rich")

    def broken(session_id):
        raise RuntimeError("projection failed")

    monkeypatch.setattr(projection, "project_session", broken)
    path = _upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    result = _process(path, "u-anna")
    assert result.items_count > 0 and client_sessions_repo().get(sid)["has_file"] is True
    assert _all(pg_factories, "select status from jobs where kind = 'client-session-projection'") == [("queued",)]


def test_processing_the_merged_file_again_changes_nothing(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    first = (client_sessions_repo().get(sid)["revision"], _all(pg_factories, "select * from usage_session_summary"))
    _process(path, "u-anna")
    assert (client_sessions_repo().get(sid)["revision"], _all(pg_factories, "select * from usage_session_summary")) == first
```

If `jobs` rows are filtered differently in this repo (see `_jobs` in `tests/db_pg/test_session_projection_pg.py`), use that helper's query.

- [ ] **Step 2: Run** → FAIL (`ModuleNotFoundError: services.session_processors.telemetry_merge`; the merge tests find two rows):

```bash
.venv/bin/pytest tests/test_telemetry_merge.py tests/db_pg/test_session_file_merge_pg.py -q -n 2
```

- [ ] **Step 3: Implement.** `services/session_processors/telemetry_merge.py`:

```python
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from services.session_pipeline.lib import parse_jsonl
from src import repositories
from src.repositories.client_sessions_pg import VERIFIED_SOURCES, Owner, SessionOwnerConflict
from src.session_purge import session_roots
from src.session_telemetry.transcript import events_from_transcript

logger = logging.getLogger(__name__)

_ROLLOUT_PREFIX = "rollout-"


@dataclass(frozen=True)
class Merged:
    session_id: str
    events: int


def own_session(file_name: str, turns: Sequence[Mapping[str, Any]]) -> tuple[str, str] | None:
    session_id = next(
        (t["sessionId"] for t in turns if isinstance(t, dict) and isinstance(t.get("sessionId"), str) and t["sessionId"]),
        None,
    )
    if session_id is None:
        return None
    if any(isinstance(t, dict) and t.get("client") == "codex" for t in turns):
        own = file_name.startswith(_ROLLOUT_PREFIX) and file_name.endswith(f"-{session_id}.jsonl")
        return ("codex", session_id) if own else None
    return ("claude_code", session_id) if file_name == f"{session_id}.jsonl" else None


def uploaded_file_path(session_key: str) -> Path | None:
    directory, _, name = session_key.rpartition("/")
    if not directory or "/" in directory or not name:
        return None
    for root in session_roots():
        candidate = (root / directory / name).resolve()
        if candidate.is_file() and candidate.is_relative_to(root):
            return candidate
    return None


def merge_file_into_store(session_key: str, file_name: str, user_id: str | None, turns: list[dict]) -> Merged | None:
    if user_id is None:
        return None
    own = own_session(file_name, turns)
    if own is None:
        return None
    client, session_id = own
    store = repositories.client_sessions_repo()
    if store.find(client, session_id) is None:
        return None
    _, _, events = events_from_transcript(turns, client=client)
    if not events:
        return None
    [result] = store.append(
        events,
        source="file",
        owner=Owner(user_id, "upload"),
        received_at=datetime.now(UTC),
        replace_source="telemetry" if client == "codex" else None,
        drop_hashed_usage=client != "codex",
    )
    if store.adopt_legacy_key(result.session_id, session_key) is None:
        return None
    return Merged(result.session_id, len(events))


def _project(session_id: str) -> None:
    from app.worker.kinds_client_session_projection import enqueue_projection
    from src.session_telemetry import projection

    try:
        projection.project_session(session_id)
    except Exception:
        logger.warning("session merge: inline projection of %s failed, queueing it", session_id, exc_info=True)
        try:
            enqueue_projection(session_id)
        except Exception:
            logger.warning("session merge: could not queue the projection of %s", session_id, exc_info=True)


def hand_off_to_store(session_key: str, file_name: str, user_id: str | None, turns: list[dict]) -> int:
    if user_id is None or not repositories.use_pg():
        return 0
    try:
        merged = merge_file_into_store(session_key, file_name, user_id, turns)
    except SessionOwnerConflict:
        logger.info("session merge: %s belongs to another verified owner than its telemetry session", session_key)
        return 0
    except Exception:
        logger.warning("session merge: could not hand %s to the session store", session_key, exc_info=True)
        return 0
    if merged is None:
        return 0
    _project(merged.session_id)
    return merged.events


def adopt_uploaded_file(session: Mapping[str, Any]) -> bool:
    if not repositories.use_pg():
        return False
    try:
        owner_source = session.get("owner_source")
        verified_owner = session.get("owner_user_id") if owner_source in VERIFIED_SOURCES else None
        candidates = repositories.usage_repo().own_file_summaries(session["client"], session["client_session_id"])
        for row in candidates:
            if verified_owner and verified_owner != row["user_id"]:
                continue
            path = uploaded_file_path(row["session_file"])
            if path is None:
                continue
            merged = merge_file_into_store(row["session_file"], path.name, row["user_id"], parse_jsonl(path))
            if merged is not None:
                return True
    except Exception:
        logger.warning("session merge: could not adopt an uploaded file for %s", session.get("id"), exc_info=True)
    return False
```

`services/session_processors/usage.py`: import `from services.session_processors.telemetry_merge import hand_off_to_store` next to the other imports and, directly after `turns = parse_jsonl(session_path)`:

```python
        handed_off = hand_off_to_store(session_key, session_path.name, user_id, turns)
        if handed_off:
            return ProcessorResult(items_count=handed_off)
```

Nothing else in `usage.py` changes.

- [ ] **Step 4: Run** → all PASS, including Task 1's guards and the untouched golden test:

```bash
.venv/bin/pytest tests/test_telemetry_merge.py tests/db_pg/test_session_file_merge_pg.py \
  tests/test_usage_hand_off_guard.py tests/db_pg/test_usage_hand_off_guard_pg.py tests/db_pg/test_usage_file_path_golden_pg.py \
  tests/test_session_processor_usage.py tests/test_session_pipeline.py tests/test_upload_realtime_processing.py \
  tests/test_usage_processor_turns.py tests/db_pg/test_usage_processor_turns_pg.py tests/db_pg/test_session_projection_pg.py -q -n 2
```

- [ ] **Step 5: Commit:** `feat(usage): merge an uploaded file into its telemetry session and project it as one row`

---

### Task 4: File first, then telemetry: adoption in the projection; `telemetry+upload`; pending lists and purge

**Files:**
- Modify: `src/session_telemetry/projection.py`
- Create: `tests/db_pg/test_session_file_first_pg.py`

**Interfaces:**
- Consumes: Task 3 `adopt_uploaded_file`; existing `project_session`, `build_projection`, `ORIGIN` in `src/session_telemetry/projection.py`; `usage_stats.pending_session_files(user_id, email_local, processed_basenames)` (`app/services/usage_stats.py` ≈387); `usage_repo().list_sessions_for_user_admin(user_id=, username=)`; `session_purge.purge_user(user_id, user_email, chat_ids)`.
- Produces: `project_session` adopts an upload when a session has no `legacy_key`; `build_projection` writes `origin="telemetry+upload"` when `session["has_file"]`.

**Breaks-nothing guard:** every existing test in `tests/db_pg/test_session_projection_pg.py` passes unchanged (they have no upload rows, so adoption finds no candidate and projects under `telemetry/<id>.jsonl` with origin `telemetry`).

- [ ] **Step 1: Failing tests** — `tests/db_pg/test_session_file_first_pg.py` (reuses the Task 3 module's fixture and helpers by import):

```python
from __future__ import annotations

import pytest

from tests.db_pg.test_session_file_merge_pg import (  # noqa: F401
    CLAUDE_RICH,
    CODEX,
    CODEX_FILE,
    PERSON,
    SUBAGENT,
    _all,
    _duplicates,
    _file_usage,
    _ingest,
    _process,
    _store_usage,
    _upload,
    pg_factories,
)

pytestmark = pytest.mark.integration


def test_file_first_then_telemetry_adopts_the_upload_row(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    key = f"u-anna/{SUBAGENT}.jsonl"
    assert _all(pg_factories, "select session_file, origin, input_tokens from usage_session_summary") == [
        (key, None, _file_usage("claude_subagent_tool"))
    ]
    sid = _ingest(pg_factories, "claude_subagent_tool")
    result = project_session(sid)
    assert result["session_file"] == key and result["skipped"] is None
    merged = _store_usage(sid)
    assert merged > _file_usage("claude_subagent_tool")
    assert _all(pg_factories, "select session_file, origin, username, input_tokens from usage_session_summary") == [
        (key, "telemetry+upload", "anna@example.com", merged)
    ]
    session = client_sessions_repo().get(sid)
    assert (session["legacy_key"], session["has_file"], session["owner_source"]) == (key, True, "token")
    assert {e["source"] for e in client_sessions_repo().events(sid)} == {"file", "telemetry"}
    assert _all(pg_factories, "select count(*) from usage_turns where session_file = :k and agent is not null", k=key)[0][0] > 0
    assert _all(pg_factories, "select count(*) from usage_session_summary where session_file like 'telemetry/%'") == [(0,)]
    assert _duplicates() == 0


def test_file_first_with_a_different_verified_owner_is_not_adopted(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    path = _upload(tmp_path, "u-bob", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    _process(path, "u-bob", "bob@example.com")
    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    session = client_sessions_repo().get(sid)
    assert (session["legacy_key"], session["has_file"], session["owner_user_id"]) == (
        f"telemetry/{CLAUDE_RICH}.jsonl",
        False,
        "u-anna",
    )
    assert _all(pg_factories, "select session_file, origin, username from usage_session_summary order by session_file") == [
        (f"telemetry/{CLAUDE_RICH}.jsonl", "telemetry", "anna@example.com"),
        (f"u-bob/{CLAUDE_RICH}.jsonl", None, "bob@example.com"),
    ]
    assert _duplicates() == 1


def test_file_first_whose_file_is_gone_is_projected_under_its_own_key(pg_factories, tmp_path):
    from src.session_telemetry.projection import project_session

    path = _upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    _process(path, "u-anna")
    path.unlink()
    sid = _ingest(pg_factories, "claude_rich")
    assert project_session(sid)["session_file"] == f"telemetry/{CLAUDE_RICH}.jsonl"
    assert _all(pg_factories, "select session_file, origin from usage_session_summary order by session_file") == [
        (f"telemetry/{CLAUDE_RICH}.jsonl", "telemetry"),
        (f"u-anna/{CLAUDE_RICH}.jsonl", None),
    ]
    assert _duplicates() == 1


def test_a_telemetry_only_session_keeps_its_telemetry_key_and_origin(pg_factories):
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    assert _all(pg_factories, "select session_file, origin from usage_session_summary") == [
        (f"telemetry/{CLAUDE_RICH}.jsonl", "telemetry")
    ]


@pytest.mark.parametrize(
    ("fixture", "name", "session"),
    [("claude_subagent_tool", f"{SUBAGENT}.jsonl", SUBAGENT), ("codex_basic", CODEX_FILE, CODEX)],
)
def test_a_handed_off_file_is_not_pending(pg_factories, tmp_path, fixture, name, session):
    from app.services.usage_stats import pending_session_files
    from src.repositories import usage_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, fixture)
    project_session(sid)
    path = _upload(tmp_path, "u-anna", name, fixture)
    assert [p["session_file"] for p in pending_session_files("u-anna", "anna", set())] == [name]
    _process(path, "u-anna")
    rows = usage_repo().list_sessions_for_user_admin(user_id="u-anna", username="anna@example.com")
    processed = {row["session_file"].rsplit("/", 1)[-1] for row in rows}
    assert processed == {name}
    assert pending_session_files("u-anna", "anna", processed) == []


def test_purging_the_owner_removes_a_merged_session_everywhere(pg_factories, tmp_path):
    from src import session_purge
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    assert _all(pg_factories, "select count(*) from usage_session_summary") == [(1,)]
    session_purge.purge_user("u-anna", "anna@example.com", [])
    for table in (
        "client_sessions",
        "client_session_events",
        "usage_session_summary",
        "usage_events",
        "usage_turns",
        "session_annotations",
    ):
        assert _all(pg_factories, f"select count(*) from {table}") == [(0,)], table
    assert not path.exists()


def test_a_reprocess_after_a_merge_rebuilds_the_same_single_row(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo, usage_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    key = f"u-anna/{SUBAGENT}.jsonl"
    expected = _all(pg_factories, "select session_file, origin, input_tokens from usage_session_summary")
    usage_repo().reset_all(clear_processors=["usage"])
    assert _all(pg_factories, "select count(*) from usage_session_summary") == [(0,)]
    assert client_sessions_repo().forget_projections() == [sid]
    project_session(sid)
    _process(path, "u-anna")
    assert _all(pg_factories, "select session_file, origin, input_tokens from usage_session_summary") == expected
    assert expected[0][0] == key
    assert _duplicates() == 0
```

- [ ] **Step 2: Run** → FAIL (file-first stays two rows; origin stays `telemetry` for a merged session):

```bash
.venv/bin/pytest tests/db_pg/test_session_file_first_pg.py -q -n 2
```

- [ ] **Step 3: Implement** in `src/session_telemetry/projection.py`. Add the import and constant:

```python
from services.session_processors.telemetry_merge import adopt_uploaded_file

MERGED_ORIGIN = "telemetry+upload"
```

in `build_projection` replace `origin=ORIGIN,` with

```python
        origin=MERGED_ORIGIN if session.get("has_file") else ORIGIN,
```

and at the start of `project_session`, before the attempts loop:

```python
    store = client_sessions_repo()
    first = store.get(session_id)
    if first is not None and first["legacy_key"] is None:
        adopt_uploaded_file(first)
    for _ in range(_ATTEMPTS):
```

(the existing `store = client_sessions_repo()` line moves above; keep the rest of the loop as is). `adopt_uploaded_file` never raises, merges the file into the store and sets `legacy_key` to the upload key, so the first loop pass reads the adopted key and overwrites the upload summary row in place.

- [ ] **Step 4: Run** → all PASS:

```bash
.venv/bin/pytest tests/db_pg/test_session_file_first_pg.py tests/db_pg/test_session_file_merge_pg.py \
  tests/db_pg/test_session_projection_pg.py tests/db_pg/test_client_sessions_pg.py tests/db_pg/test_session_purge_pg.py \
  tests/db_pg/test_usage_file_path_golden_pg.py tests/db_pg/test_usage_hand_off_guard_pg.py \
  tests/db_pg/test_unassigned_sessions_pg.py tests/db_pg/test_admin_sessions_store_fallback.py -q -n 2
```

- [ ] **Step 5: Commit:** `feat(session-telemetry): adopt an uploaded file when telemetry arrives later; label merged sessions telemetry+upload`

---

### Task 5: The sessions page, documentation, glossary, changelog

**Files:**
- Modify: `app/web/templates/admin_sessions.html`, `app/user_docs/admin-guide.md`, `docs/api-reference.md`, `GLOSSARY.md`, `tests/db_pg/test_admin_sessions_sources_pg.py`
- Create: `changelog.d/session-telemetry-merge-uploads.md`

- [ ] **Step 1: Failing test.** Append to `tests/db_pg/test_admin_sessions_sources_pg.py` (uses `populated`, `_get`, `_ingest_and_project`; `analyst1` is the seeded human):

```python
def test_a_merged_session_is_one_row_labelled_telemetry_plus_upload(populated):
    from src import db_pg
    from services.session_processors.telemetry_merge import merge_file_into_store
    from src.session_telemetry.projection import project_session
    from tests.session_telemetry_fixtures import transcript_lines

    engine = db_pg.get_engine()
    analyst = {"id": "analyst1", "email": "analyst@test.com", "kind": "human"}
    _ingest_and_project(engine, "claude_subagent_tool", analyst)
    sid = "1ebb6a15-81a1-4d05-91af-2f48c14ed36d"
    key = f"analyst1/{sid}.jsonl"
    with engine.connect() as conn:
        store_id = conn.execute(sa.text("select id from client_sessions where client_session_id = :s"), {"s": sid}).scalar_one()
    before = _get(populated, "list", limit=200)["total"]
    assert merge_file_into_store(key, f"{sid}.jsonl", "analyst1", transcript_lines("claude_subagent_tool")) is not None
    project_session(store_id)
    listing = _get(populated, "list", limit=200)
    row = {r["session_file"]: r for r in listing["rows"]}[key]
    assert listing["total"] == before
    assert (row["source"], row["client"], row["identity"]) == ("telemetry+upload", "claude_code", "verified")
    assert row["subagent_tokens"] > 0
    assert key in {r["session_file"] for r in _get(populated, "list", source="telemetry", limit=200)["rows"]}
    assert key not in {r["session_file"] for r in _get(populated, "list", source="upload", limit=200)["rows"]}
```

Run → PASS already for the row (Task 4 wrote the origin), so the failing part to drive the page change is the label: add to the same file a markup guard that fails first:

```python
def test_the_page_labels_a_merged_session():
    from pathlib import Path

    page = (Path(__file__).resolve().parents[2] / "app" / "web" / "templates" / "admin_sessions.html").read_text()
    assert "'telemetry+upload': 'Uploaded + telemetry'" in page
    assert "startsWith('telemetry')" in page
```

- [ ] **Step 2: Run** → the markup guard FAILS:

```bash
.venv/bin/pytest tests/db_pg/test_admin_sessions_sources_pg.py -q -n 2
```

- [ ] **Step 3: Implement.**

`app/web/templates/admin_sessions.html`: in `SOURCE_LABELS` add `'telemetry+upload': 'Uploaded + telemetry'`, and in `sourceCell` change the chip class condition to `(String(r.source || '').startsWith('telemetry') ? ' is-telemetry' : '')`.

`app/user_docs/admin-guide.md`, section "Where telemetry sessions appear": replace the bullet beginning "Totals of telemetry sessions include the model calls of subagents" with

```markdown
- Totals of telemetry sessions include the model calls of subagents; the
  Tokens tooltip shows their share. A session that was only uploaded as a
  Claude Code transcript does not include them, so the two are not directly
  comparable.
- A session that arrives both as telemetry and as an uploaded transcript is
  listed once, as **Uploaded + telemetry**, whichever comes first. The
  uploaded transcript wins for what it contains, and telemetry adds what the
  transcript lacks, such as subagent model calls; for Codex the uploaded
  transcript replaces the telemetry rows. When telemetry came through a
  proxy that hides request ids, the transcript's model calls replace the
  ones telemetry recorded for the same session.
- When the telemetry and the transcript of one session belong to two
  different verified accounts (a shared machine), they stay two rows. A
  transcript whose name is not its session's own, such as a resumed session
  or a subagent file, is also processed on its own. `agnes admin telemetry
  ingest-status` counts such sessions as duplicate summaries.
```

`docs/api-reference.md` (find the passages with `grep -n "telemetry" docs/api-reference.md`): `source` on `/api/admin/sessions` rows also takes `telemetry+upload` (one session that arrived as telemetry and as an uploaded file; `source=telemetry` matches it, `source=upload` does not); `duplicate_summaries` in `/api/admin/telemetry/ingest/status` counts sessions that still have a second summary row, never a merged session.

`GLOSSARY.md`, in "Session Telemetry" after **Unassigned Session**:

```markdown
**Merged Session**:
A session that reached the instance both as telemetry and as an uploaded transcript and is listed once. The transcript wins for what it contains; telemetry adds what it lacks.
_Avoid_: duplicate session, combined session
```

`changelog.d/session-telemetry-merge-uploads.md`:

```markdown
### Added

- A coding-agent session that arrives both as telemetry (OpenTelemetry) and as an uploaded transcript now appears once in the admin overviews, whichever arrives first, labelled "Uploaded + telemetry" (`source` value `telemetry+upload`). The uploaded transcript wins for the rows it has; telemetry keeps what the transcript lacks, such as subagent model calls, and a Codex transcript replaces the telemetry rows. Sessions whose telemetry and transcript belong to two different verified accounts stay two rows, and `duplicate_summaries` in the telemetry ingest status counts them. Requires the Postgres app-state backend; uploads for sessions without telemetry are processed exactly as before.

### Internal

- The usage processor hands a session's own transcript file to the session store when telemetry for the session already exists, and the session projection adopts an earlier uploaded file when telemetry arrives later.
```

- [ ] **Step 4: Guards** → PASS:

```bash
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/db_pg/test_admin_sessions_sources_pg.py tests/test_changelog_integrity.py tests/test_document_links.py \
  tests/test_user_docs.py tests/test_admin_sessions_cost_and_source.py -q -n 2
```

- [ ] **Step 5: Commit:** `docs(session-telemetry): one session, one row`

The live check and the PR are done by the controller. Open a draft PR after the first commit (`gh pr create --draft`), then watch CI (`gh pr checks <n> --watch`).

---

## Not in this part

- Facets (session analysis) for telemetry sessions; the client setup (`agnes telemetry enable`).
- An index on `usage_session_summary.session_id`: the file-first lookup scans once per session, on its first projection.
- Rendering the subagent calls of a merged session in the transcript viewer: the viewer reads the file when it is on disk, so a merged Claude session shows the file's own transcript there while its totals include the subagent calls.
- A periodic sweep that merges a file whose hand-off failed: the next processing of the file (its hash changes, a usage reprocess) retries it.
- Telemetry that arrives after a hand-off for calls the file already holds can re-insert hashed usage rows until the file is next processed; the end-of-session upload restores the single count.

## Corrections to the facts

- The facts say to check whether the pending lists compare the full key or the basename. They compare basenames (`pending_session_files` in `app/services/usage_stats.py` and `list_user_sessions` in `app/api/admin_user_sessions.py`) against the basenames of `usage_session_summary`, and never read `session_processor_state` (the runner already marks a handed-off file as processed there). Marking the file would not clear the Codex case, whose rollout basename differs from `telemetry/<id>.jsonl`; the plan makes the merged summary key equal the upload key instead (`adopt_legacy_key`).
- The facts place adoption only in the projection when `legacy_key` is null. A telemetry-first session may already hold `telemetry/<id>.jsonl`, so the hand-off also adopts (rekey with deletion of the old projection, in one transaction), and the projection adopts for the file-first case; neither runs in ingest.
- The facts name `turn_surface(turns)` as a way to detect Codex. It lives in `services/session_processors/usage.py`, which would import the new module and create a cycle, so `own_session` reads `turn["client"] == "codex"` on the converted turns directly.
- The spec's `origin = telemetry+upload` was listed as 3b work in the 3a plan; the facts do not mention it. The plan adds it as a fourth `source` value for merged rows while the filter vocabulary stays `chat | cli | upload | telemetry`.
- The spec says the hand-off "does nothing else for that session". The plan also projects inline right after the hand-off (a queued job on failure), so a file never shows as pending in the window between the hand-off and the next projection.
- An upload key under a collector directory literally named `telemetry/` would be treated as a projection key by `adopt_legacy_key` (the same namespace overlap Part 3a's projected key already has); the plan accepts it.
