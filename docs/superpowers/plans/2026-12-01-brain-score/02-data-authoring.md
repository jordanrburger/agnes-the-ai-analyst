# Brain Score Phase 2 — Data, Authoring REST and CLI, Kill Switch: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Read `00-overview.md` first: it fixes the names every phase shares.

**Goal:** Admins can create Brain Score sets, questions with plain-words expected answers per persona, and personas through REST and the CLI, stored in Postgres, with every content field hidden from admins who may not view as that persona, behind a default-on kill switch.

**Architecture:** One Alembic revision creates all seven Brain Score tables (runs and attempts included, so Phase 4 adds no schema). A Postgres-only repository behind `brain_score_repo()`, an access helper built on the existing view-as rule, an authoring service that derives checks with Phase 1's `derive_checks` on save, a thin admin router under `/api/admin/brain-score`, and a Typer group `agnes brain-score`.

**Tech Stack:** Python 3, FastAPI, SQLAlchemy 2 + Alembic on Postgres, Typer.

**Spec:** `docs/superpowers/specs/2026-12-01-brain-score-design.md` (Part 1 "What a set holds"; Part 2 §2, §7, §8). Shared contracts: `docs/superpowers/plans/2026-12-01-brain-score/00-overview.md`.

**Worktree and branch:** `.claude/worktrees/brain-score-data` on `mj/brain-score-data`, cut from `main`. Tasks 1–4 do not import Phase 1. Task 5 onward needs Phase 1 (`src/brain_score/types.py`, `src/brain_score/checks.py`) on `main`: before Task 5, `git fetch origin && git merge origin/main` and stop if `src/brain_score/checks.py` is absent.

## Contract issues

Resolved in the overview. This phase builds the overview's Phase 2 tables, repository, settings, access helper and authoring REST and CLI, including the additions decided there: the list envelope, FastAPI 422 field errors, `unarchive`, `GET /people`, `repeats`, `archived=` on `GET /sets`, the extra columns Phase 4 writes, and the four glossary terms. The repository keeps the class name `BrainScoreRepository`; every caller goes through `brain_score_repo()`.

## Global Constraints

- CLAUDE.md rules apply; most relevant: 2 (no comments in code), 3 (one `changelog.d/` fragment), 4 (Postgres-only, Alembic, `*_repo()` factory), 5 (settings are `instance.yaml` keys read per call, no env var), 7 (explicit authorization and audit posture per route), 8 (REST × CLI × MCP parity or a documented exemption), 13 (tests are the exception), 17 (glossary), 19 (kill switch), 21 (no blocking work on the event loop: every handler is a plain `def`).
- Names from the overview, verbatim: kill switch `brain_score` (`purpose="kill"`, default on); settings `brain_score.weights` default `{trusted: 1.0, sourced: 0.75, improvised: 0.5, wrong: 0.0}`, `brain_score.default_budget_usd` 15.0, `brain_score.parallel_attempts` 2 (range 1–4), `brain_score.attempt_timeout_s` 600; REST prefix `/api/admin/brain-score`; CLI group `brain-score`.
- Next free Alembic number is `0705` (head is `0704_schedule_tool_grants`, `migrations/HEAD`); re-check at build time. Phase 3 also adds a `0705` revision in parallel: whichever lands second renumbers with `python3 scripts/dev/renumber_migration.py`.
- Content fields (spec §7 "One content policy"): `expected_text`, `checks`, `checks_summary`, history rows. They are **omitted, not nulled**, when `visible_fields` is false, and the item carries `"content_hidden": true`.
- Fictional example data only; no customer names.
- Limits: title and label 200 characters, one line; question 2,000 and expected answer 4,000 characters, line breaks allowed; `repeats` 1–5; at most 20 active personas per set, 200 active questions per set, 500 sets per instance (so lists never need paging).
- Free text refuses control and bidi characters with the character class of `src/agent_flags.py:30` (`_CONTROL`), allowing `\n`, `\r`, `\t` only in question and expected answer.
- Error bodies, per the overview: a refusal tied to a field is FastAPI's 422 shape `{"detail": [{"loc": ["body", <field>, …], "msg": text, "type": code}]}` (a per-person answer is `loc: ["body", "per_persona", "<persona_id>"]`); every other refusal is `HTTPException(detail={"error": code, "message": text})`, plus `"persona_id"` where one persona is meant. No exception text in a body.

## Review Focus

1. **An admin without view-as rights** opens a set (REST or `agnes brain-score sets show`) where another persona's answer is a salary figure: no `expected_text` or `checks_summary` reaches them, the item says `content_hidden`, and the CLI says on stderr what was hidden. Test in Task 6; CLI verified by running in Task 9.
2. **Two admins edit the same expected answer** at once: the second save gets `409 expectation_changed` naming the persona, and nothing of that save is written (question and expectations in one transaction). `StaleExpectation` test in Task 2.
3. **Expected text with nothing checkable** ("see the finance sheet"): `422 no_checkable_claim` at the field that holds it, and the question is not saved (checks are derived before any write). Verified by running in Task 9; Phase 1 tests the derivation itself.
4. **The kill switch is turned off** while an admin is mid-edit: every route answers `404 brain_score_disabled`, and the CLI prints that readable error and exits 1. Test in Task 6.
5. **Adding a persona who is deactivated, a service account or a protected account** the admin may not view as: refused (`422 persona_inactive`, `422 persona_not_a_person`, `403 persona_not_permitted`), never stored. The 403 is tested in Task 6; the 422s are verified by running in Task 9.

---

### Task 1: Alembic revision and SQLAlchemy models

**Files:**
- Create: `migrations/versions/0705_brain_score.py`
- Create: `src/models/brain_score.py`
- Modify: `src/models/__init__.py` (import next to `src/models/__init__.py:262`, names in `__all__` at `:453`)
- Create (by script): `migrations/shipped/0705_brain_score`; Modify (by script): `migrations/HEAD`

**Interfaces:**
- Produces: tables below; models `BrainScoreSet`, `BrainScorePersona`, `BrainScoreQuestion`, `BrainScoreExpectation`, `BrainScoreExpectationHistory`, `BrainScoreRun`, `BrainScoreAttempt`.

Precedent for shape and style: `migrations/versions/0267_memory_checks.py` and `src/models/memory_checks.py` (`_NOW = sa.text("CURRENT_TIMESTAMP")`, string ids, `postgresql.JSONB`, named check constraints, `timezone=True`). Money columns are `sa.Numeric(12, 6)` so repository values are `Decimal`, matching `types.py`. No foreign key to `users` (precedent: `memory_checks.created_by`). Create in this order and drop in reverse in `downgrade()`.

| Table | Columns (all `id` columns are `String` primary keys) | Constraints and indexes |
|---|---|---|
| `brain_score_sets` | `title` String not null; `description` Text null; `created_by` String not null; `created_at`, `updated_at` timestamptz default now; `archived_at` timestamptz null; `pinned` Boolean not null default `false` | partial unique index `uq_brain_score_sets_pinned` on `(pinned)` `WHERE pinned` |
| `brain_score_personas` | `set_id` FK sets CASCADE; `user_id` String not null; `label` String not null; `reach_note` Text null; `created_by`; `created_at`; `archived_at` null | unique `uq_brain_score_personas_set_user (set_id, user_id)` |
| `brain_score_questions` | `set_id` FK sets CASCADE; `position` Integer not null; `question` Text not null; `severity` String null; `repeats` Integer not null default 1; `trusted_path` JSONB null; `tags` JSONB not null default `'[]'`; `created_by`; `created_at`, `updated_at`; `archived_at` null | check `repeats BETWEEN 1 AND 5`; index `(set_id, position)` |
| `brain_score_expectations` | `question_id` FK questions CASCADE; `persona_id` FK personas CASCADE; `expected_text` Text not null; `checks` JSONB not null; `checks_summary` Text not null; `version` Integer not null default 1; `updated_by`; `updated_at` | unique `uq_brain_score_expectations_pair (question_id, persona_id)`; index `persona_id` |
| `brain_score_runs` | `set_id` FK sets CASCADE; `started_by` String not null; `started_by_token_kind` String not null; `agnes_version` String not null; `status` String not null default `'queued'`; `plan` JSONB not null; `plan_hash` String not null; `estimate_usd`, `budget_usd` Numeric not null; `reserved_usd`, `cost_usd` Numeric not null default 0; `score` Integer null; `coverage` JSONB null (`{done, planned}`, answers); `breakdown` JSONB null; `idempotency_key` String null; `job_id` String null; `stop_reason` String null; `started_at` default now; `finished_at` null | check status in (`queued`, `running`, `finished`, `incomplete`, `stopped_budget`, `cancelled`, `stopped_authority`); unique `uq_brain_score_runs_idempotency (set_id, idempotency_key)`; index `(set_id, started_at)` |
| `brain_score_attempts` | `run_id` FK runs CASCADE; `question_id` FK questions CASCADE; `persona_id` FK personas CASCADE; `repeat_index` Integer not null; `slot_order` Integer not null; `status` String not null default `'pending'`; `chat_id`, `answer` Text, `answer_grade`, `original_answer_grade`, `path_grade` String null; `points` Float null; `leak` Boolean not null default false; `steps` Integer null; `cost_usd` Numeric not null default 0; `tools`, `diagnosis`, `drift`, `answer_detail` JSONB null; `drift_state`, `drift_decided_by` String null; `drift_decided_at` timestamptz null; `review_proposal_id` String null; `error` Text null; `started_at` (claim time), `finished_at` null | unique `uq_brain_score_attempts_slot (run_id, question_id, persona_id, repeat_index)`; check status in (`pending`, `running`, `done`, `error`, `skipped`); check `drift_state IS NULL OR drift_state IN ('open', 'confirmed', 'rejected')`; index `ix_brain_score_attempts_claim (run_id, persona_id, status, slot_order)`; index `(question_id, persona_id)`; partial index `ix_brain_score_attempts_open_drift (run_id) WHERE drift_state = 'open'` |
| `brain_score_expectation_history` | `expectation_id` FK expectations CASCADE; `expected_text` Text; `checks` JSONB; `checks_summary` Text; `version` Integer; `changed_by` String; `changed_at` default now; `reason` String not null; `evidence_attempt_id` FK attempts SET NULL, null | check reason in (`edited`, `confirmed_drift`); unique `(expectation_id, version)` |

All tables are new and empty, so no large-table index rule applies (`docs/migrations.md:905`).

- [ ] **Step 1:** Write `src/models/brain_score.py` mirroring the table above and add the seven classes to `src/models/__init__.py`.
- [ ] **Step 2:** Write `migrations/versions/0705_brain_score.py` with `revision = "0705_brain_score"`, `down_revision = "0704_schedule_tool_grants"`, `op.execute("SET LOCAL lock_timeout = '5s'")` first, as in `0704_schedule_tool_grants.py:24`, and an exact `downgrade()`.
- [ ] **Step 3:** Run `python3 scripts/dev/renumber_migration.py`. Expected: `migrations/shipped/0705_brain_score` exists and `migrations/HEAD` reads `0705_brain_score` (or the next free number, if Phase 3's revision landed first).
- [ ] **Step 4:** Run `.venv/bin/pytest tests/db_pg/test_alembic_roundtrip.py tests/test_alembic_revision_ratchet.py tests/test_db_schema_version_frozen.py -q`. Expected: pass, including `test_no_model_migration_drift` and `test_pairwise_roundtrip`.
- [ ] **Step 5:** Commit `feat(brain-score): add Brain Score tables`.

### Task 2: Repository and factory

**Files:**
- Create: `src/repositories/brain_score_pg.py`
- Modify: `src/repositories/__init__.py` (`__all__` near `:254`, `_REGISTRY` near `:1143`, factory near `:2412`)
- Test: `tests/db_pg/test_brain_score_repo_pg.py`; `tests/suite_cpu_exceptions/tests-db_pg-test_brain_score_repo_pg.json`

**Interfaces:**
- Consumes: Task 1 tables.
- Produces: `brain_score_repo() -> BrainScoreRepository`; `class StaleExpectation(Exception)` with attribute `persona_id: str`; every method in the overview's "Phase 2: tables and repository" list with those exact parameters, except the ones marked "Phase 4 adds". Two of them need more than their signature:
  - `save_question(set_id: str, question_id: str | None, fields: dict, expectations: list[dict], removed_persona_ids: list[str], changed_by: str) -> dict`: one transaction; inserts (when `question_id` is None) or updates the question, then for each item `{persona_id, expected_text, checks, checks_summary, expected_version}` does what `upsert_expectation` does, then deletes the expectations of `removed_persona_ids`. Any `StaleExpectation` rolls the whole call back.
  - `month_cost_usd() -> Decimal`: sum of `cost_usd` of runs started in the current UTC month, all sets.
- Return shapes: rows as plain dicts (`dict(row._mapping)`); `list_sets()` rows add `question_count`, `persona_count`, `open_drifts` (attempts of the set with `drift_state = 'open'`) and `last_run` (`{id, status, score, breakdown, cost_usd, started_at, finished_at}` of the newest run by `started_at`, or `None`).

Behaviour the signatures do not fix:
- Ids: `f"{prefix}_{secrets.token_hex(8)}"` with prefixes `bss`, `bsp`, `bsq`, `bse`, `bsh`, `bsr`, `bsa` (as `memory_checks_pg.py:39`). Reads under `engine.connect()`, writes under `engine.begin()`, `sa.text` with named binds (`repo-parity.md` step 1).
- `list_sets(archived=False)` returns active sets, `archived=True` only archived ones; `list_questions` and `list_personas` leave archived rows out. `list_runs(set_id, limit, cursor)` returns runs newest first, older than the run named by `cursor`. `list_questions` orders by `position`; `add_question(position=None)` appends at `max(position) + 1`, starting at 1. `reorder_questions` raises `ValueError` unless `ordered_ids` is exactly the set's active question ids, then writes positions 1..n.
- `pinned_set()` returns the pinned non-archived set, else the oldest non-archived set, else `None`. `pin_set` takes `pg_advisory_xact_lock` on a fixed key (as `memory_checks_pg.py:51` `_advisory_key`), clears the current pin and sets the new one in one transaction; raises `ValueError` for an archived set. `archive_set` sets `archived_at` and `pinned = false`; archiving an archived set changes nothing. `unarchive_set` clears `archived_at` (the pin stays off); unarchiving an active set changes nothing.
- `add_persona` on a `(set_id, user_id)` pair that exists archived clears `archived_at` and updates `label` and `reach_note`; on an active pair raises `ValueError("persona_exists")`. `remove_persona` sets `archived_at`.
- `upsert_expectation(..., expected_version=None)` inserts version 1 and raises `StaleExpectation` if the pair exists; with an int it updates only `WHERE version = :expected_version`, sets `version + 1`, and raises `StaleExpectation` when no row matched. Every successful write inserts one history row holding the new version's `expected_text`, `checks`, `checks_summary`, `version`, `reason`.
- `create_run(...)`: `INSERT ... ON CONFLICT (set_id, idempotency_key) DO NOTHING RETURNING`; when nothing returned, select and return `(existing, False)`. `reserve`: one `UPDATE ... SET reserved_usd = reserved_usd + :usd WHERE id = :id AND cost_usd + reserved_usd + :usd <= budget_usd RETURNING id`. `settle`: `reserved_usd = reserved_usd - :reserved, cost_usd = cost_usd + :actual`. `create_slots` writes `slot_order` from list order with `ON CONFLICT DO NOTHING`. `claim_next_slot`: `UPDATE ... SET status = 'running', started_at = now() WHERE id = (SELECT id ... WHERE run_id = :r AND persona_id = :p AND status = 'pending' ORDER BY slot_order LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *`. `last_right_attempt` returns the newest `answer_grade = 'right'` attempt of the pair. There is no unconditional drift setter: Phase 4 adds the conditional `decide_drift` and the other race-safe methods the overview lists.

Tests (allowed: basic coverage of a new feature, and exception 3 for the version check, the partial unique index and the reservation's atomicity). Fixture `repo` follows `tests/db_pg/test_memory_checks_repo_pg.py:13-24` (`pg_engine_with_schema`, `AGNES_DB_URL`, `db_pg.dispose()`), `pytestmark = pytest.mark.pg`.

- [ ] **Step 1: Write the tests**

```python
def test_authoring_round_trip_and_stale_expectation(repo):
    s = repo.create_set("Finance month-end", "admin1")
    q1 = repo.add_question(s["id"], "Salaries of my reports?", None)
    q2 = repo.add_question(s["id"], "Revenue total?", {"metric_id": "revenue"})
    eva = repo.add_persona(s["id"], "u_eva", "Eva", None)
    checks = {"outcome": "answer", "kind": "number", "values": [], "known_wrong": [], "forbidden": [], "statements": []}
    e = repo.upsert_expectation(q1["id"], eva["id"], "386,500 CZK", checks, "Says 386,500 CZK.", "admin1", "edited", None)
    assert e["version"] == 1
    assert repo.upsert_expectation(q1["id"], eva["id"], "386,600 CZK", checks, "Says 386,600 CZK.", "admin1", "edited", 1)["version"] == 2
    with pytest.raises(StaleExpectation):
        repo.upsert_expectation(q1["id"], eva["id"], "x", checks, "x", "admin1", "edited", 1)
    with pytest.raises(StaleExpectation):
        repo.upsert_expectation(q1["id"], eva["id"], "x", checks, "x", "admin1", "edited", None)
    assert [h["version"] for h in repo.expectation_history(e["id"])] == [1, 2]
    assert [(x["expected_text"], x["checks"]) for x in repo.list_expectations(s["id"])] == [("386,600 CZK", checks)]
    repo.reorder_questions(s["id"], [q2["id"], q1["id"]])
    assert [q["id"] for q in repo.list_questions(s["id"])] == [q2["id"], q1["id"]]
    repo.archive_question(q2["id"])
    assert [q["id"] for q in repo.list_questions(s["id"])] == [q1["id"]]


def test_at_most_one_set_is_pinned(repo, pg_engine_with_schema):
    a, b = repo.create_set("A", "admin1"), repo.create_set("B", "admin1")
    assert repo.pinned_set()["id"] == a["id"]
    repo.pin_set(b["id"])
    assert repo.pinned_set()["id"] == b["id"] and repo.get_set(a["id"])["pinned"] is False
    with pytest.raises(sa.exc.IntegrityError), pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("UPDATE brain_score_sets SET pinned = true WHERE id = :id"), {"id": a["id"]})
    repo.archive_set(b["id"])
    assert repo.pinned_set()["id"] == a["id"]


def test_run_idempotency_reservation_and_slot_claims(repo):
    s = repo.create_set("A", "admin1")
    q = repo.add_question(s["id"], "Q?", None)
    p = repo.add_persona(s["id"], "u_eva", "Eva", None)
    args = dict(started_by="admin1", started_by_token_kind="session", plan={}, plan_hash="h",
                estimate_usd=Decimal("4"), budget_usd=Decimal("10"), idempotency_key="k1", agnes_version="test")
    run, created = repo.create_run(s["id"], **args)
    again, created_again = repo.create_run(s["id"], **args)
    assert (created, created_again, again["id"]) == (True, False, run["id"])
    assert repo.reserve(run["id"], Decimal("6")) is True
    assert repo.reserve(run["id"], Decimal("5")) is False
    repo.settle(run["id"], Decimal("6"), Decimal("2.5"))
    assert (repo.get_run(run["id"])["reserved_usd"], repo.get_run(run["id"])["cost_usd"]) == (Decimal("0"), Decimal("2.5"))
    repo.create_slots(run["id"], [(q["id"], p["id"], 0), (q["id"], p["id"], 1)])
    repo.create_slots(run["id"], [(q["id"], p["id"], 0)])
    assert [repo.claim_next_slot(run["id"], p["id"])["repeat_index"] for _ in range(2)] == [0, 1]
    assert repo.claim_next_slot(run["id"], p["id"]) is None
```

Compare `Decimal` values with `.normalize()` or `==` on `Decimal`; `Numeric(12, 6)` returns `Decimal("2.500000")`, which equals `Decimal("2.5")`.

- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_brain_score_repo_pg.py -q`. Expected: FAIL, `brain_score_repo` not importable.
- [ ] **Step 3:** Implement `BrainScoreRepository(engine: Engine)` and `StaleExpectation` in `src/repositories/brain_score_pg.py`; register `"brain_score": {PG: ("src.repositories.brain_score_pg", "BrainScoreRepository")}` in `_REGISTRY`, add `"brain_score_repo"` to `__all__`, and `def brain_score_repo() -> Any: return _build("brain_score")`.
- [ ] **Step 4:** Add `tests/suite_cpu_exceptions/tests-db_pg-test_brain_score_repo_pg.json` = `{"file": "tests/db_pg/test_brain_score_repo_pg.py", "exception": "new_feature"}`.
- [ ] **Step 5:** Run the test file plus `.venv/bin/pytest tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_backend_split_guard.py -q`. Expected: pass.
- [ ] **Step 6:** Commit `feat(brain-score): add the Brain Score repository`.

### Task 3: Kill switch and settings

**Files:**
- Modify: `app/switches.py` (append to `SWITCHES`, `:137`; model the entry on `adoption_usage_export`, `:1451`)
- Modify: `docs/feature-flags.md` (row in "Current flags", `:303`)
- Modify: `tests/remote/test_admin_config.py` (`SWEEP`, next to `:300`)
- Modify: `app/instance_config.py` (bounds next to `:4621`, resolver near `get_memory_config`, `:4712`)
- Modify: `app/api/admin.py` (`_bounded_number_rules` `:2437`, `_STATIC_EDITABLE_SECTIONS` `:5652`, `_SECTION_BASELINE_EFFECT` `:6068`, `_KNOWN_FIELDS` `:6410`)
- Modify: `app/api/server_config_layout.py` (`FIELDS`; area `knowledge`, group `Brain Score`)
- Modify: `docs/CONFIGURATION.md` (new `### Brain Score` under "Per-instance knob reference", after "Corporate memory", `:1064`); `config/instance.yaml.example` (commented `brain_score:` block next to `corporate_memory_v2:`, `:571`)

**Interfaces:**
- Produces: `switch_value("brain_score") -> bool`; `get_brain_score_settings() -> BrainScoreSettings` in `app/instance_config.py`, a frozen dataclass `BrainScoreSettings(weights: dict[str, float], default_budget_usd: float, parallel_attempts: int, attempt_timeout_s: int)`, read on every call. Bounds constants `BRAIN_SCORE_BUDGET_BOUNDS = (15.0, 0.0, 1000.0)`, `BRAIN_SCORE_PARALLEL_BOUNDS = (2, 1, 4)`, `BRAIN_SCORE_TIMEOUT_BOUNDS = (600, 60, 3600)`, `BRAIN_SCORE_WEIGHT_DEFAULTS = {"trusted": 1.0, "sourced": 0.75, "improvised": 0.5, "wrong": 0.0}` each clamped 0.0–1.0, via `clamped_int` (`app/instance_config.py:4373`) and `_clamped_float` (`:4635`).

- [ ] **Step 1:** Add `Switch(name="brain_score", purpose="kill", config_keys=("features", "brain_score"), env_var="", kind="bool", default=True, effect="live", category="product", editable=True, description=...)`. Description, operator-facing, no issue numbers, stating only what this phase ships: Brain Score sets, questions and personas; on by default; off answers `404 brain_score_disabled` on every `/api/admin/brain-score` route and so in the `agnes brain-score` commands; stored sets are kept. Read per request. Phases 4 and 5 extend the description and the `docs/feature-flags.md` row with runs and the Brain menu line.
- [ ] **Step 2:** `docs/feature-flags.md` row: `| \`brain_score\` | \`features.brain_score\` | — (no environment override; the overlay and \`instance.yaml\` are its only sources) | \`true\` | yes | Kill switch. <same contract as the description>. Live, read per request. Postgres only. |`.
- [ ] **Step 3:** `SWEEP["brain_score"] = SweptFlag(("features", "brain_score"), (StatusProbe("admin", "/api/admin/brain-score/sets", (404,), (200,), off_code="brain_score_disabled"),))`.
- [ ] **Step 4:** Settings: `_KNOWN_FIELDS["brain_score"]` with `weights` as `{"kind": "object", "fields": {trusted|sourced|improvised|wrong: {"kind": "float", "default": ...}}}` (shape of `app/api/admin.py:6487`), `default_budget_usd` float, `parallel_attempts` int, `attempt_timeout_s` int, each with a one-sentence hint naming its range; `"brain_score"` in `_STATIC_EDITABLE_SECTIONS`; `_SECTION_BASELINE_EFFECT["brain_score"] = "live"`; `_bounded_number_rules` entries `("brain_score", key)` and `("brain_score", "weights", key)` from the bounds constants; `FIELDS` entries for `features.brain_score` and every `brain_score.*` leaf (labels in plain words: "Brain Score", "Points for a right answer by a trusted path", "Run budget", "People asked at once", "Time limit per question").
- [ ] **Step 5:** `get_brain_score_settings()` reads `get_value("brain_score", key, default=...)` inside the function.
- [ ] **Step 6:** Docs: `### Brain Score` table in `docs/CONFIGURATION.md` (knob, path, default and range, resolver `get_brain_score_settings()`), and the commented block in `config/instance.yaml.example`.
- [ ] **Step 7:** Run `.venv/bin/pytest tests/test_switches.py tests/test_server_config_layout.py tests/test_admin_configure_api.py tests/test_feature_flags.py -q`. Expected: pass, including `test_every_registry_leaf_has_a_layout_entry`.
- [ ] **Step 8:** Commit `feat(brain-score): add the brain_score kill switch and settings`.

### Task 4: Access helper

**Files:**
- Create: `src/brain_score/access.py` (create `src/brain_score/__init__.py` empty only if Phase 1 has not landed; an identical empty file merges cleanly)

**Interfaces:**
- Consumes: `is_user_admin(user_id, conn=None)` (`app/auth/access.py:255`), `viewer_still_permitted(viewer_user_id, target_user_id, conn=None)` (`app/auth/view_as.py:282`; it already requires Transcript access through `can_read_transcripts`, `app/auth/super_admin.py:185`, and a super admin for a protected account, `:219`), `users_repo().get_by_id`, `is_person(user)` (`src/service_accounts.py:83`).
- Produces:
  - `may_use_persona(caller_user_id: str, persona_user_id: str) -> bool`: true only when the caller is admin (`is_user_admin`), `viewer_still_permitted(caller, persona)`, and the persona's user row exists, is active and `is_person`. The same conditions as live view-as (`app/auth/dependencies.py:474-523`, `_maybe_view_as`), except that the caller may be the persona.
  - `visible_fields(caller_user_id: str, persona_user_id: str) -> bool`: the same answer as `may_use_persona`.
- The human-credential check is the existing `require_human_credential(request, user=Depends(get_current_user))` in `app/auth/dependencies.py:1000`; this module defines no second one.

No test of its own: it composes existing checks, and Task 6's API test proves the refusal end to end (exception 2, security).

- [ ] **Step 1:** Implement the two functions.
- [ ] **Step 2:** Run `.venv/bin/ruff check src/brain_score/access.py` and `.venv/bin/mypy src/brain_score/access.py`. Expected: clean.
- [ ] **Step 3:** Commit `feat(brain-score): add the persona access rule`.

### Task 5: Authoring service

Needs Phase 1 on `main` (see the header). Merge `origin/main` first.

**Files:**
- Create: `src/brain_score/service.py`

**Interfaces:**
- Consumes: `brain_score_repo()` and `StaleExpectation` (Task 2); `may_use_persona`, `visible_fields` (Task 4); `get_brain_score_settings()` (Task 3); Phase 1 `derive_checks(question: str, expected_text: str) -> DerivedChecks` and `NoCheckableClaim(message: str)` from `src/brain_score/checks.py`, `DerivedChecks.checks.to_json()`; `certified_queries_repo().get(id)` (`src/repositories/certified_queries_pg.py:97`, active rows only), `metric_repo().get(id)`; `user_group_members_repo().list_groups_with_meta_for_user(user_id)` and `holds_full_data_access(user_id)` (`app/auth/super_admin.py:193`).
- Produces (every function takes the caller's user dict first and raises `BrainScoreRefusal` for every refusal):
  - `class BrainScoreRefusal(Exception)`: `__init__(self, status: int, code: str, message: str, *, field: str | None = None, persona_id: str | None = None)`.
  - `create_set(caller: dict, title: str) -> dict`; `rename_set(caller, set_id, title) -> dict`; `archive_set(caller, set_id) -> dict`; `unarchive_set(caller, set_id) -> dict`; `pin_set(caller, set_id) -> dict`.
  - `list_sets(caller, *, archived: bool = False) -> list[dict]` (rows of `GET /sets`); `summary(caller) -> dict | None`; `set_detail(caller, set_id) -> dict` (body of `GET /sets/{id}`).
  - `add_question(caller, set_id, *, question: str, expected_text: str | None, per_persona: dict[str, str], persona_ids: list[str], trusted_path: dict | None, repeats: int = 1) -> dict`.
  - `edit_question(caller, question_id, *, question, expected_text, per_persona, persona_ids, trusted_path, repeats: int | None, versions: dict[str, int]) -> dict`.
  - `remove_question(caller, question_id) -> None`; `reorder_questions(caller, set_id, ids: list[str]) -> None`.
  - `add_persona(caller, set_id, user_id: str, label: str | None) -> dict`; `remove_persona(caller, persona_id) -> None`.
  - `find_people(caller, q: str) -> list[dict]`: active person accounts whose name or email contains `q` (case-insensitive, at most 50 read), kept only when `may_use_persona(caller_id, user_id)`, first 20 by name, each `{user_id, name, email}`.

Rules the signatures do not fix:
- **Refusal order** (endpoint-rbac.md "Request and response models"): resolve the set, question or persona (404 `set_not_found`, `question_not_found`, `persona_not_found`, `user_not_found`) before any state check (409 `set_archived`, `persona_exists`, `too_many_sets`, `too_many_questions`, `too_many_personas`).
- **Text:** validate every free-text field against the Global Constraints limits and control-character rule before anything else; 422 `invalid_text` with `field`.
- **Who asks a question:** `persona_ids` (1–20) must be active personas of the set, else 422 `unknown_persona`, `field: "persona_ids"`. Each listed persona needs text: `per_persona[pid]`, else `expected_text`, else 422 `missing_expected_text` at `expected_text`. A `per_persona` key outside `persona_ids` is 422 `unknown_persona` at `per_persona`.
- **Content belongs to its persona:** in `add_question`, naming a persona in `persona_ids` or `per_persona` for which `may_use_persona(caller, persona.user_id)` is false is 403 `persona_not_permitted` with `persona_id`. In `edit_question`, a persona the caller may not view as that already asks the question stays in `persona_ids` and its expectation is left exactly as it is: never written from `expected_text`, never counted as removed (also when the body leaves it out); naming it in `per_persona`, or adding a new one, is 403.
- **Derive before write:** call `derive_checks(question, text)` once per distinct text, in order, before any write. `NoCheckableClaim` → 422 `no_checkable_claim`, `field` = `expected_text` or `per_persona.<persona_id>`, `message` = the exception's message. Any other exception → 503 `checks_unavailable`, message "Agnes could not read the expected answer right now. Nothing was saved; try again.", logged with `logger.warning(..., exc_info=True)`.
- **Archived sets:** every write to an archived set or its questions and personas, and pinning it, is 409 `set_archived`. Reading it works.
- **Edit semantics:** an existing persona whose text is unchanged is skipped (no derive, no version bump). A changed existing persona needs `versions[pid]`, else 422 `version_required` at `versions`. A persona dropped from `persona_ids` (and visible to the caller) is removed. All writes go through one `save_question` call; `StaleExpectation` → 409 `expectation_changed` with `persona_id`.
- **Trusted path:** input `{kind, id}`; `certified_query` must resolve with `certified_queries_repo().get`, `metric` with `metric_repo().get`, else 422 `unknown_definition` at `trusted_path`. Stored as `{"certified_query_id": id}` or `{"metric_id": id}`. Output `{kind, id, name}`, `name` = the query's `title` or the metric's `display_name` or `name`, falling back to `id` when the definition is gone.
- **Personas:** `add_persona` refuses an unknown user (404 `user_not_found`), an inactive one (422 `persona_inactive`), a non-person (422 `persona_not_a_person`), then `may_use_persona` false (403 `persona_not_permitted`). `label` defaults to the user's `name`, else email. `reach_note` = "Full data access" when `holds_full_data_access(user_id)` under super admin mode, else "Groups: " + the user's group names joined by ", ". `remove_persona` also requires `may_use_persona` (403).
- **Pin and archive:** pinning an archived set is 409 `set_archived`; archiving or unarchiving twice succeeds and changes nothing.
- **Visibility in `set_detail`:** compute `visible_fields(caller_id, persona.user_id)` once per persona. Each persona row carries `may_view` and `run_blocked_reason: None` (Phase 4 fills it). Each expectation item is `{persona_id, version}` plus `expected_text` and `checks_summary` when visible, else `content_hidden: True`. `checks` is never returned by this phase.
- **Derived list values** (`list_sets`, `summary`): `score` from the newest run when its status is `finished`, else `None`; `complete` = newest run `finished`; `change` = `breakdown["change"]`; `access` = `breakdown["access"]` when its total is above 0, else `None`; `needs_attention` = `{leaks: breakdown["leaks"] or 0, open_drifts, incomplete: newest run exists and is not finished}`; `last_run_at` = its `started_at`; `last_run_cost_usd` = its `cost_usd`. `set_detail.runs` are the overview's `BrainScoreRunOut` rows: `change`, `leaks` from the breakdown, `open_drifts` per run, `coverage` from the run row (`{done: 0, planned: 0}` when null), `started_by_name` = the user's `name`, else email. `set_detail.cost` = `{next_estimate_usd: None, next_answers: None, per_answer_usd: None, budget_usd: settings.default_budget_usd, last_run_usd, month_usd: repo.month_cost_usd()}` (Phase 4 fills the three nulls). `summary` uses `pinned_set()` and returns `None` without a set.

No unit test: the logic is exercised through Task 6's API tests and Task 9's run; mocking `derive_checks` would be a mock of the repository's own code, which CONTRIBUTING.md bans.

- [ ] **Step 1:** Implement the service.
- [ ] **Step 2:** Run ruff and mypy on the file. Expected: clean.
- [ ] **Step 3:** Commit `feat(brain-score): add the authoring service`.

### Task 6: REST router, audit posture and API tests

**Files:**
- Create: `app/api/brain_score.py`
- Modify: `app/main.py` (import next to `:824`, `app.include_router(brain_score_router)` next to `:4468`)
- Modify: `app/api/certified_queries.py` (extract the visibility filter of `list_certified_queries`, `:635-655`, into `readable_certified_queries(user, conn, *, q: str | None, state: str) -> list[tuple[dict, dict]]` returning `(query, summary)` pairs; the route calls it unchanged in behaviour)
- Modify: `src/audit_events.py` (`CATALOG`), `src/audit_posture.py` (`POSTURE` `:57`, `READ_POSTURE` `:1720`)
- Modify: `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`, `:1771`), `tests/db_pg/test_get_status_parity_sweep.py` and `tests/db_pg/test_mutation_status_parity_sweep.py` (`_PG_ONLY_ROUTE_EXEMPTIONS`), `docs/api-reference.md`, `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` (generated)
- Test: `tests/db_pg/test_brain_score_api_pg.py`; extend `tests/db_pg/test_endpoints_smoke.py` with `class TestBrainScoreSmoke`; `tests/suite_cpu_exceptions/tests-db_pg-test_brain_score_api_pg.json` = `{"file": "tests/db_pg/test_brain_score_api_pg.py", "exception": "security"}`

**Interfaces:**
- Consumes: Task 5 service, `require_human_credential` (`app/auth/dependencies.py:1000`), `switch_value("brain_score")`, `build_catalog(request, user, conn, ...)` (`app/api/metric_catalog.py:159`), `readable_certified_queries` (this task), `get_metric_governance_enabled()` (`app/instance_config.py:3097`), `_get_db` (`app/auth/dependencies.py:146`).
- Produces: the routes below, exactly the overview's authoring REST contract. The router module exports `_require_brain_score` and `_require_postgres`, which Phase 4's run router reuses.

Router: `router = APIRouter(prefix="/api/admin/brain-score", tags=["brain-score"], dependencies=[Depends(require_admin), Depends(_require_brain_score), Depends(_require_postgres)])`. Every handler is a plain `def` and takes `admin: dict = Depends(require_admin)` (FastAPI reuses the cached result). `_require_brain_score()` raises `HTTPException(404, detail={"error": "brain_score_disabled", "message": "Brain Score is switched off on this instance."})` when `switch_value("brain_score")` is false (as `app/api/admin_adoption.py:737-741`). `_require_postgres()` calls `brain_score_repo()` so a DuckDB instance answers the typed 501 before the body is validated (as `app/api/admin_route_compare.py:26-31`). `BrainScoreRefusal` with a `field` maps to `HTTPException(422, detail=[{"loc": ["body", *field.split(".")], "msg": message, "type": code}])`; without one to `HTTPException(status, detail={"error", "message", "persona_id"?})`. Request models use `ConfigDict(extra="forbid")` and the Global Constraints `max_length`s. Every route has a `response_model` (`scripts/list_untyped_api_routes.py` ratchet), each named `BrainScore…Out` so the OpenAPI component names stay unique; 204 routes return no body.

| Route | Handler | Status | Response model | Audit |
|---|---|---|---|---|
| `GET /summary` | `get_summary` | 200 | `BrainScoreSummaryOut \| None` | `exempt:ui_support` |
| `GET /sets?archived=false` | `list_sets` | 200 | `BrainScoreSetListOut` = `{data: list[BrainScoreSetRowOut], has_more: False, next_cursor: None}` | `exempt:ui_support` |
| `POST /sets` `{title}` | `create_set` | 201 | `BrainScoreSetOut` | `brain_score_set.create` (handler `log_safe`, resource `brain_score_set:<id>`) |
| `GET /sets/{set_id}` | `get_set` | 200 | `BrainScoreSetDetailOut` (questions `BrainScoreQuestionOut`, personas `BrainScorePersonaOut`, cost `BrainScoreCostOut`, runs `BrainScoreRunOut`) | `brain_score_set.read` |
| `PATCH /sets/{set_id}` `{title?}` | `rename_set` | 200 | `BrainScoreSetOut` | `brain_score_set.update` |
| `POST /sets/{set_id}/archive` | `archive_set` | 200 | `BrainScoreSetOut` | `brain_score_set.archive` |
| `POST /sets/{set_id}/unarchive` | `unarchive_set` | 200 | `BrainScoreSetOut` | `brain_score_set.unarchive` |
| `POST /sets/{set_id}/pin` | `pin_set` | 200 | `BrainScoreSetOut` | `brain_score_set.pin` |
| `POST /sets/{set_id}/questions` | `add_question` | 201 | `BrainScoreQuestionOut` | `brain_score_question.create` (handler `log_safe`: `{set_id, persona_count, trusted_path_kind}`) |
| `POST /sets/{set_id}/questions/reorder` `{ids}` | `reorder_questions` | 204 | — | `brain_score_question.reorder` |
| `PATCH /questions/{question_id}` | `edit_question` | 200 | `BrainScoreQuestionOut` | `brain_score_question.update` |
| `DELETE /questions/{question_id}` | `remove_question` | 204 | — | `brain_score_question.archive` |
| `POST /sets/{set_id}/personas` `{user_id, label?}` | `add_persona` (also `Depends(require_human_credential)`) | 201 | `BrainScorePersonaOut` | `brain_score_persona.add` (handler `log_safe`, resource `brain_score_persona:<id>`, params `{set_id}`) |
| `DELETE /personas/{persona_id}` | `remove_persona` | 204 | — | `brain_score_persona.remove` |
| `GET /people?q=` | `find_people` | 200 | `BrainScorePeopleListOut` = `{data: list[{user_id, name, email}], has_more, next_cursor: None}` | `exempt:ui_support` |
| `GET /definitions?q=` | `find_definitions` | 200 | `BrainScoreDefinitionListOut` = `{data: list[{kind, id, name}], has_more, next_cursor: None}` | `exempt:ui_support` |

`find_definitions(request, q: str = Query("", max_length=200), conn=Depends(_get_db))`: metrics from `build_catalog(request, admin, conn, category=None, view="summary", include=set(), q=q or None, domain=None, source=None, owner=None, state="approved", preset=None)["metrics"]` (with metric governance off `build_catalog` ignores `state` and keeps every readable metric), named `display_name or name`; certified queries from `readable_certified_queries(admin, conn, q=q or None, state="certified")` only when `get_metric_governance_enabled()`, named `title`. Merge, sort by name case-insensitively, keep 20, `has_more` true when more matched.

CATALOG entries (`AuditEvent(action, category, description)`, descriptions say what the row means): `brain_score_set.create|update|archive|unarchive|pin` and `brain_score_question.create|update|archive|reorder` and `brain_score_persona.add|remove` (category `mutation`), `brain_score_set.read` (category `read`, "An admin read a Brain Score set with the expected answers they may see."). Params never hold question or answer text.

Triple surface (`_EXEMPT`, keyed by path): one entry per path (13 paths). Reason for authoring paths: "Brain Score authoring; CLI surface `agnes brain-score ...` (name the command). No MCP tool: authoring and persona choice stay with people (spec §7)." For `/sets` and `/sets/{set_id}` add "the read-only MCP tool brain_score_sets_list arrives with the run surfaces". For `/summary`: "the Brain menu line; the CLI shows the same score in `sets list`". For `/definitions`: "the Should use picker; the CLI resolves `--should-use` through it". For `/people`: "the web persona picker; the CLI `personas add` takes an email or id".

PG-only sweeps: `"GET /api/admin/brain-score/summary"`, `"GET /api/admin/brain-score/sets"`, `"GET /api/admin/brain-score/people"`, `"GET /api/admin/brain-score/definitions"` in the GET sweep and `"POST /api/admin/brain-score/sets"` in the mutation sweep, each "brain_score_repo() is Postgres-only (0705_brain_score, A3 ratchet); the route is refused with the typed 501 on DuckDB, before the body is validated".

API reference: a `### /api/admin/brain-score — Brain Score authoring` section in `docs/api-reference.md` listing every path, the content-hiding rule, the 404 kill-switch refusal and the 501 on DuckDB.

- [ ] **Step 1: Write the API tests** (`pytestmark = pytest.mark.pg`; PG leg only, `if seeded_app_both["backend"] == "duckdb": pytest.skip(...)`; seed through `brain_score_repo()`, never through `derive_checks`)

```python
ROOT_ID, ROOT_EMAIL = "root1", "root@test.com"

def _seed():
    repo = brain_score_repo()
    s = repo.create_set("Finance month-end", "admin1")
    q = repo.add_question(s["id"], "Salaries of my reports?", None)
    p = repo.add_persona(s["id"], "analyst1", "Analyst", None)
    checks = {"outcome": "answer", "kind": "number", "values": [], "known_wrong": [], "forbidden": [], "statements": []}
    repo.upsert_expectation(q["id"], p["id"], "386,500 CZK a month", checks, "We check it says 386,500 CZK.", "admin1", "edited", None)
    return s


def test_admin_without_view_as_rights_sees_no_content_and_cannot_add_that_persona(seeded_app_both, super_admin_on):
    users_repo().create(id=ROOT_ID, email=ROOT_EMAIL, name="Root")
    s = _seed()
    super_admin_on([ROOT_EMAIL])
    c = seeded_app_both["client"]
    admin = _auth(seeded_app_both["admin_token"])
    root = _auth(create_access_token(ROOT_ID, ROOT_EMAIL))
    hidden = c.get(f"/api/admin/brain-score/sets/{s['id']}", headers=admin)
    assert hidden.status_code == 200
    item = hidden.json()["questions"][0]["expectations"][0]
    assert item["content_hidden"] is True and item["version"] == 1
    assert "expected_text" not in item and "checks_summary" not in item
    assert "386,500" not in hidden.text
    assert hidden.json()["personas"][0]["may_view"] is False
    shown = c.get(f"/api/admin/brain-score/sets/{s['id']}", headers=root).json()["questions"][0]["expectations"][0]
    assert shown["expected_text"] == "386,500 CZK a month" and "content_hidden" not in shown
    other = brain_score_repo().create_set("Second", "admin1")
    refused = c.post(f"/api/admin/brain-score/sets/{other['id']}/personas", json={"user_id": "analyst1"}, headers=admin)
    assert (refused.status_code, refused.json()["detail"]["error"]) == (403, "persona_not_permitted")
    assert c.post(f"/api/admin/brain-score/sets/{other['id']}/personas", json={"user_id": "analyst1"}, headers=root).status_code == 201


def test_kill_switch_off_refuses_every_route(seeded_app_both):
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    off = {"sections": {"features": {"brain_score": False}}}
    assert c.post("/api/admin/server-config", json=off, headers=admin).status_code == 200
    responses = [c.get("/api/admin/brain-score/sets", headers=admin),
                 c.post("/api/admin/brain-score/sets", json={"title": "A"}, headers=admin)]
    assert [(r.status_code, r.json()["detail"]["error"]) for r in responses] == [(404, "brain_score_disabled")] * 2
    off["sections"]["features"]["brain_score"] = True
    assert c.post("/api/admin/server-config", json=off, headers=admin).status_code == 200
    assert c.get("/api/admin/brain-score/sets", headers=admin).status_code == 200
```

Smoke class (extends the existing file; pattern `tests/db_pg/test_endpoints_smoke.py:1902-1931`):

```python
class TestBrainScoreSmoke:
    def test_every_route_answers_on_both_backends(self, seeded_app_both):
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        responses = [
            c.get("/api/admin/brain-score/summary", headers=h),
            c.get("/api/admin/brain-score/sets", headers=h),
            c.get("/api/admin/brain-score/definitions?q=rev", headers=h),
            c.post("/api/admin/brain-score/sets", json={"title": "Smoke"}, headers=h),
            c.get("/api/admin/brain-score/sets/bss_missing", headers=h),
            c.delete("/api/admin/brain-score/personas/bsp_missing", headers=h),
        ]
        if seeded_app_both["backend"] == "duckdb":
            assert [r.status_code for r in responses] == [501] * 6, [r.text for r in responses]
            assert {r.json()["error"] for r in responses} == {"requires_postgres_backend"}
            return
        assert [r.status_code for r in responses] == [200, 200, 200, 201, 404, 404], [r.text for r in responses]
        assert responses[0].json() is None
        assert responses[1].json() == {"data": [], "has_more": False, "next_cursor": None}

    def test_requires_an_admin(self, seeded_app_both):
        if seeded_app_both["backend"] == "duckdb":
            pytest.skip("the Brain Score API answers the typed 501 on DuckDB")
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        responses = [c.get("/api/admin/brain-score/sets", headers=h),
                     c.post("/api/admin/brain-score/sets", json={"title": "A"}, headers=h)]
        assert [r.status_code for r in responses] == [403, 403]
```

The `responses[0]` summary check runs before the POST, so it sees no set.

- [ ] **Step 2:** Run `.venv/bin/pytest tests/db_pg/test_brain_score_api_pg.py "tests/db_pg/test_endpoints_smoke.py::TestBrainScoreSmoke" -q`. Expected: FAIL (404 on every route).
- [ ] **Step 3:** Implement the router, register it, extract `readable_certified_queries`, add the CATALOG and posture entries, the triple-surface exemptions and the two sweep exemptions, and the API reference section.
- [ ] **Step 4:** Run `make update-openapi-snapshot` and `python scripts/list_untyped_api_routes.py --write`. Expected: the snapshot and `web/src/api/schema.d.ts` change; the untyped list does not grow.
- [ ] **Step 5:** Run the two new test targets, then `.venv/bin/pytest tests/test_route_auth_guard.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py tests/test_event_loop_offload_guard.py tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py -q`. Expected: pass. Also run the existing certified-query tests (`.venv/bin/pytest tests -q -k certified_quer`) to prove the extraction changed nothing.
- [ ] **Step 6:** Commit `feat(brain-score): add the Brain Score authoring API`.

### Task 7: CLI group `agnes brain-score`

**Files:**
- Create: `cli/commands/brain_score.py`
- Modify: `cli/main.py` (import with the other command imports; `app.add_typer(brain_score_app, name="brain-score", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)` next to `cli/main.py:637-645`)
- Modify: `.claude/skills/agnes-conventions/references/command-ux.md` (row in "Server-only reads": `agnes brain-score sets list|show`, "Brain Score sets live only on the server; text output ends with `source: server` and JSON labels `origin: server`.")

**Interfaces:**
- Consumes: the Task 6 routes via `api_get`, `api_post`, `api_patch`, `api_delete` (`cli/client.py:688-760`), `error_detail`, `encode_segment` (`cli/api_paths.py`), `resolve_user_id` (`cli/commands/admin_artifacts.py:93`), `read_user_text_or_stdin` (`cli/lib/user_input.py`).
- Produces: `brain_score_app` with sub-apps `sets` (`list [--archived]`, `show SET`, `create TITLE`, `rename SET TITLE`, `archive SET`, `unarchive SET`, `pin SET`), `questions` (`add SET QUESTION`, `edit SET QUESTION_ID`, `remove QUESTION_ID`, `reorder SET QUESTION_ID...`), `personas` (`add SET USER [--label]`, `remove PERSONA_ID`). Phase 4 adds `run`, `runs`, `compare`, `drift` to the same `brain_score_app`.

Behaviour:
- `SET` is a set id or an exact (case-insensitive) title, resolved through `GET /sets` (and `GET /sets?archived=true` for `unarchive`); no match or more than one exits 1 listing the candidates (command-ux "Error hints").
- `questions add|edit` options: `--expected TEXT` (or `-` for stdin), `--per-person PERSONA=TEXT` (repeatable; PERSONA is a persona label or id), `--asked-as PERSONA` (repeatable; default every persona of the set), `--should-use NAME` (resolved through `GET /definitions?q=NAME` to the one entry whose name equals NAME case-insensitively, else exit 1 listing the matches), `--repeats N` (1–5, default 1; the only way to set it in v1 besides the API). `edit` reads the set, sends `versions` of the current expectations it changes, and keeps unchanged fields. On a 422 it prints each `detail[].msg` with its field (the `loc` after `body`, joined with `.`).
- `questions reorder SET ID...` sends the full new order; reordering is API and CLI only in v1.
- After save, `questions add|edit` print each persona's `checks_summary` ("Eva: We'll check that ..."), so the admin sees what will be checked. `personas add` prints `run_blocked_reason` as a warning on stderr when the server returns one (Phase 4 fills it).
- `--json` prints the server body with `"origin": "server"` added; human output ends with `source: server`. `sets show` prints, on stderr, one line per persona whose content was hidden ("Answers for Eva are hidden: you may not view as this person.") and keeps `content_hidden` in `--json` (command-ux "Show what the server left out").
- Any non-2xx exits 1 with `Failed: <error_detail>`; a 404 `brain_score_disabled` adds "Brain Score is switched off on this server.".
- Help summaries: one line, at most 80 characters, ending with a period, no API paths ("List Brain Score sets.", "Add a question with its expected answer."). Server-only reasons go in a later help paragraph.

- [ ] **Step 1:** Implement and register the group.
- [ ] **Step 2:** Run `python scripts/cli_help_lint.py --group "agnes brain-score"` and `.venv/bin/pytest tests/test_cli_help_panels.py tests/test_cli_finite_numbers.py tests/test_documentation_api_triple_surface.py -q`. Expected: no violations, pass.
- [ ] **Step 3:** Commit `feat(brain-score): add the agnes brain-score authoring commands`.

### Task 8: Glossary, C4 and changelog fragment

**Files:**
- Modify: `GLOSSARY.md` (section `## Brain`, after **Needs Review**; use the `agnes-domain-language` skill). Four entries, each a definition and an `_Avoid_` line; Phase 5 adds **Answer changed**, **Leak** and **Asked back** after them:
  - **Brain Score**: a number from 0 to 100 for one run of a Brain Score set: the average over the answers each Persona should get, full for a right answer by a trusted path, less for a sourced or improvised one, none for a wrong one. Expected refusals count on their own Access line and leaks on their own, so neither moves it; a run that stopped early has none. _Avoid_: eval score, accuracy, benchmark.
  - **Brain Score set**: questions an admin keeps in Brain, each with an Expected answer per Persona, and the Personas who ask them. Every run is stored, so runs compare. _Avoid_: eval set, test set, dataset, question file.
  - **Persona** (scoring): a real person's account a Brain Score set answers as, with their groups, data packages and row rules and with admin powers off, the rule of View as them. Only an admin who may view as that person adds, runs or reads it; a run never shows in that person's history, memory or budget. _Avoid_: test user, impersonation.
  - **Expected answer**: what one Persona should get for a question, in plain words: the figure, where it comes from and what would be wrong, or that it should refuse. Agnes says back in one sentence what it will check. _Avoid_: ground truth, gold answer, expected value, answer type.
- Modify: `docs/c4/l3/api/components.dsl` (component `apiBrainScore` "Brain Score API" in group "Knowledge and memory", `:49`, with a relationship to app state in `docs/c4/l3/api/relationships.dsl`); run `python3 scripts/c4.py generate`
- Create: `changelog.d/brain-score-authoring.md`

```markdown
### Added
- **Brain Score sets, questions and personas.** Admins write sets of questions with the answer
  they expect in plain words, per person whose access a run will use, and Agnes says back what it
  will check. Expected answers are shown only to admins who may view as that person. Manage them
  with `agnes brain-score sets|questions|personas`; runs come in a later release. The
  `brain_score` switch (on by default) turns the whole feature off. Postgres only.
```

- [ ] **Step 1:** Write the three changes; run `python3 scripts/c4.py generate`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_changelog_integrity.py -q`. Expected: pass.
- [ ] **Step 3:** Commit `docs(brain-score): glossary, C4 and changelog for Brain Score authoring`.

### Task 9: Verify

- [ ] **Step 1:** Run `python3 scripts/verify_syncmap.py`. Expected: no BLOCKING finding; fix any warning about this diff.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`. Expected: pass.
- [ ] **Step 3:** Run it in the app with the `verify-agnes-app` skill (Postgres app state, super admin mode on with one super admin, a second admin without Transcript access, two ordinary users). With the worktree CLI as the super admin: `sets create`, `personas add` for both users, `questions add` with one shared answer, one with `--per-person`, one with `--should-use` a metric name, one whose expected text has nothing checkable (expect the 422 message at the field and nothing saved), `questions edit` twice from two shells with the same starting version (expect `expectation_changed` on the second), `sets show` as the second admin (expect hidden answers named on stderr), `questions edit` as the second admin with a new shared answer (expect the hidden persona's expectation unchanged), `questions reorder`, `sets archive` then `sets unarchive`, `personas add` of a deactivated user (expect `persona_inactive`), `curl /api/admin/brain-score/people?q=` as the second admin (expect no protected account), then the switch off (expect `brain_score_disabled`). Keep the outputs for the PR's validation section.

### Task 10: Open the PR

- [ ] **Step 1:** Push `mj/brain-score-data` and open a ready PR against `main` titled `Brain Score: data model, authoring API and CLI`. Body: what ships, the overview decisions this phase implements (REST and CLI gated on `brain_score` alone, archive reversible, reorder and `repeats` API and CLI only), the tests and the CONTRIBUTING.md exception each uses (repo file: new feature and exception 3; API file: exception 2, security; smoke class: basic coverage), the Task 9 outputs, `## Ticket` with "Ticket: TBD by the coordinator", and the Claude Code footer.
- [ ] **Step 2:** `gh pr merge <N> --merge --auto`, then run `python3 scripts/dev/pr_next_step.py <N>` after every push (CLAUDE.md → Landing a PR).
