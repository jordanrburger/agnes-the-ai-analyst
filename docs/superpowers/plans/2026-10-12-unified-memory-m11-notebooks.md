# M11 Notebooks into `memory_items` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move every Memory Note (a person's notebook and every named agent's notebook) from `agent_memories` into `memory_items`, with a Memory Scope. The notebook routes, the chat line, `/me/memories` and the CLI keep working unchanged. `agent_memories` and its frozen DuckDB pair are deleted.

**Architecture:**
- **Every note is one `memory_items` row** (decision U15, 2026-10-12): its own id, its own lifecycle (`pending`, `active`, `retired`, `suggested`), and its text and provenance on revisions.
- **Edits and replacements.** An edit adds a revision. A replacement is a new item that retires the one it replaces, linked by `replaces_item_id`, exactly as `agent_memories.replaces_id` works today.
- **No proposals for notebooks.** Personal and agent scopes do not use `improvement_proposals`; proposals stay the organisation's review object.
- **Code layout.**
  - A new Postgres-only repository, `memory_notes_pg.py`, holds the notebook operations and their lineage rules, over the same tables.
  - A per-user setting replaces the default agent's `memory_write_mode` as the "Remember things about me" consent.
  - The `/api/v1/agents/{agent_id}/memories*` routes keep their paths, actions and response shapes as a façade.

**Tech Stack:** Python 3.13, SQLAlchemy and Alembic (Postgres only), FastAPI, pytest with the `pg` marker.

**Spec:** [`docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md`](../specs/2026-10-12-unified-memory-scopes-design.md): §3 (scopes), §4 (store, migration, DuckDB pair, façade), §5.1 and §5.2 (`remember`, named agents), §6 (policy: hard erase), §7.1–§7.3 (readers, who sees what, admins), §14 (M11), §16 (vocabulary), decisions U3, U7 and U15.

## Global Constraints

- **Amendments of 2026-10-14** (this plan was written on 2026-10-12; these supersede anything below that contradicts them):
  - **After M9a.** M9a's router writes an agent's captured lesson as a pending `agent_memories` row with `shared_at` set. The §4.2 mapping already turns that into a pending item at `agent:<id>`, so the Task 2 migration needs no change for it. The router itself is re-pointed in the Task that re-points `write_memory`: `src/corporate_memory/agent_capture.py` replaces `agent_memories_repo().set_shared(note["id"], True)` with `memory_notes_repo().set_shared(note["id"], True, reader=MemoryReader.notebook_of_agent(agent["id"]))`, and its `_known` reads the agent's notes through `memory_notes_repo().list(reader=MemoryReader.notebook_of_agent(agent["id"]))` for every status instead of three `agent_memories_repo()` calls. Re-run `tests/db_pg/test_agent_capture_pg.py`; its assertions on `written_by_user_id`, `shared_at` and the empty session id hold unchanged through the façade.
  - **Deleting an agent erases its routed signals.** Wherever this plan's hard erase deletes an agent's notes, it also deletes that agent's `memory_signals` rows with `origin IN ('agent_capture', 'agent_decline')` and `agent_id = :agent`. Promoted signals (`explicit_capture` carrying the agent's id) stay: they belong to the organisation's review, as today.
  - **A default agent's notes reach a session only through the user-memory channel** (superseding the default-agent branch this block first planned here; [#4484](https://github.com/keboola/agnes-the-ai-analyst/pull/4484) commit `0ce86e4b90`). #4484's agent-notes path skips `is_default` agents, so `active_memories_for_readers` gets no default-agent branch: for a default agent it returns `[]`, exactly as #4484 left the render path, and `agent_run` (which admits no `user:*` note) is correct for every agent it does serve. The default agent's notebook reaches the model only as `agnes_memory.md`, through `kai._active_notes_in_budget`, which this plan re-points to `notebook_of_user(owner)` and which keeps every gate it has today: the feature switch, a session started without memory, the person's write mode `off` (now `personal_mode`), and the refusal of anything but a private conversation (a Slack channel thread among them). Native sessions gain that channel in M12, through the same gates. Cost if wrong: none new; native default-agent notes never reached the model before #4484 either.
  - **After #4484 (agents use their notes).** [#4484](https://github.com/keboola/agnes-the-ai-analyst/pull/4484) moved the agent notes to `.claude/rules/agent_memory.md`, fenced them in `<agent_notes>`, and added `shared_only` to `active_memories_for_readers`, `render_memories` and `materialize_memories`, set from `agent_profile.memory_audience_is_public(session)` (a Slack channel thread). Task 6's re-point keeps all three: `active_memories_for_readers(agent_row, reader_ids, *, shared_only=False)` reads with `MemoryReader.agent_shared(agent_row["id"])` when `shared_only` is true, and with `agent_run` otherwise, so a public-audience session gets the agent's own notes and no caller's. The fence, the path and the callers' `shared_only=` arguments stay as #4484 left them. `tests/db_pg/test_agent_memory_caller_scope_pg.py::test_a_shared_caller_gets_only_their_own_notes_until_the_owner_shares` passes unchanged, beside this plan's caller-note test.
  - **`create` takes `observed_at`.** `MemoryNotesPgRepository.create` gains `observed_at: datetime | None = None`, written to revision 1, and every read returns it. `write_memory` passes the turn's time for `remember`; M9's router passes the conversation's end; M9a's router passes the same. M12's renderer prints `observed_at`, falling back to `created_at` (spec §10).
  - **Cross-plan review of 2026-10-14:**
    - **M9's Task 8 is not built** (held with U5; spec §14 milestone M9b). `agent_memories` has no `captured_signal_id` or `auto_applied_at`. The Task 2 migration therefore fills the revision's `captured_signal_id` from `memory_signals` (`SELECT id FROM memory_signals WHERE origin = 'personal_capture' AND capture_id = m.id`, a scalar subquery in the revision insert), writes `memory_items.auto_applied_at` as NULL, and selects neither column from `agent_memories`. `write_memory` passes no `captured_signal_id` until M9b adds it; the row shape keeps both fields, null.
    - **The isolation sweep after the move.** M11 creates the sweep's owner allow-list, `OWNER_READS`: the owner's own read of `/api/v1/agents/{default_agent_id}/memories` returns their `user:*` notes, which is not a leak. It adds `READ_CALLS` entries for every `MemoryNotesPgRepository` read, and `/api/admin/users/{user_id}/memory` to the sweep's `PREFIXES`. M12 extends `OWNER_READS`; it does not create it.
    - **`observed_at` defaults to the creation time** when a caller passes none, so every note has one; M9a's router passes none and gets the creation time.
    - **The admin person page is React** (since 2026-10-14). M11 ships the admin summary and erase API and the CLI; the page's counts and **Erase personal memory** are M14's (its Ruling 6). Drop the Jinja `admin_user_detail.html` steps.
    - **Erase covers agent-capture signals.** `erase_user` also deletes `memory_signals` with `origin = 'agent_capture' AND user_id = :user` (the caller's own words in an agent's conversation), and erasing one note also deletes the `agent_capture` signal whose `capture_id` is that note's id.
    - **Migrations:** run `scripts/dev/renumber_migration.py` after writing each revision; tests take the previous revision from Alembic's script directory, never a hard-coded id.
  - **No reader admits an agent's routed signals to its owner.** The note already carries its conversation date in `reason`, so the owner never needs the signal, and a row-level reader cannot hide the signal's `user_id` or `evidence_quote` (spec §5.5, U18). Only the organisation's admin tools count them.

- **Order.** Build after M9 and M10 are merged, and after spec §14's go/no-go (B1 re-run on a pinned model, then B2 on the dev tier). This milestone moves code Zdenek owns (`agent_memories`, `write_memory`, the notebook routes, `/me/memories`); ask him for review.
- **Note model (U15).** One note is one item. Its id never changes: the chat line reuses a note's id for approve, revert, suggest, archive and delete, and stored transcripts carry ids from before the migration. A note keeps the id it had in `agent_memories`.
- **Façade compatibility is the acceptance test.** Every existing test of the notebook routes, the remember tool and the chat line passes **unchanged**, except where this plan names a deliberate behaviour change:
  - `tests/test_agent_memory_admin_api.py`
  - `tests/test_agent_memory_write_api.py`
  - `tests/test_remember_mcp_tool.py`
  - `tests/db_pg/test_chat_user_memory_pg.py`
  - `tests/db_pg/test_memory_organization_remember_route_pg.py`
  - `tests/test_agent_memory_provenance.py`
  - `tests/test_kai_workspace_user_memory.py`
- **Façade quirks kept on purpose** (found on `main`, kept so no client breaks):
  - an unfiltered list includes `suggested` notes, and `?status=` passes through unvalidated;
  - `archive` and `share` have no status guard;
  - an approve with no content on a non-pending note is a 200 no-op;
  - DELETE works on a `suggested` note;
  - `in_budget` is computed over every active note of the notebook;
  - revert brings back exactly the notes its approval retired, matched by timestamp.
- **Behaviour changes, each one deliberate:**
  - **Admins stop reading private notes** (U3, revised 2026-10-12). For a person's default agent (`user:*`) and for callers' notes (`agent:<id>/user:*`), the list route admits the owner only. Admins keep reading an agent's **shared** notes (`agent:<id>`) on every agent, for governance (directive flags). `docs/RBAC.md` names the withheld part as the first content exemption from the Admin short-circuit (Task 9).
  - **An agent owner's runs stop receiving callers' unshared notes** (spec §7.2, open question 11). The owner still lists and shares them.
  - **The consent moves to a per-user setting.** It is migrated from the default agent's `memory_write_mode`, and `PUT /api/v1/agents/{default_id}` with `memory_write_mode` mirrors into it.
  - **U5-1 (ruled 2026-10-15): one Ask/Auto setting, default Auto.** `user_memory_settings` stores `ask`, `auto` or `off`, with no row meaning "never chose", which reads as Auto. The migration writes a row only for a person whose default agent's `memory_write_mode` is not the column default (`propose` → `ask`, `off` → `off`, `auto` → `auto`), so a person who never chose gets the new default. Before their first chat under it, they see one notice: "Agnes now saves what you tell it to remember. Change this on What Agnes remembers." Vašek Nosek's #4517 adds the choice to the page and the in-chat "Remembered: X" with Undo and Edit; whichever lands first, the other follows the same values.
  - **A person with personal memory `off` can still suggest an organisation fact** from the chat line (spec §5.1).
- **Hard erase** (spec §6). Deleting a note deletes the item, its revisions, its domains, usage and dismissal rows, and the personal signals linked to it. An admin can erase one user's personal memory, audited, and a hard account delete erases it too.
- **DuckDB.** Delete the code of the frozen pair the way #3838 deleted `knowledge_items`'s:
  - the module, the `_REGISTRY` entry, the factory, the ratchet pins and the migrator entries all go;
  - the table joins `DUCKDB_ONLY_TABLES`;
  - `src/db.py` is untouched, so the DuckDB table stays as orphaned schema.

  On DuckDB, the notebook routes answer the typed `501 requires_postgres_backend`.
- **Postgres only.** Two Alembic revisions, each with a `migrations/shipped/<revision>` marker, at the next free numbers: one moves the data, and one drops `agent_memories`. They are separate so the move can be checked before the drop. No `src/db.py` step.
- **No comments in code; tests only under the named exceptions.** The PR description names each test's exception.
- **CHANGELOG:** a `changelog.d/` fragment that marks the admin-read removal and the owner's-runs change as **BREAKING**.
- **Vocabulary:** spec §16's Memory section intro, Memory Item, Memory Note and Memory Notebook land in `GLOSSARY.md` in this PR, through `agnes-domain-language`.
- **Linear:** the PR carries `Refs #3258`, `Refs #3113` and `Refs TEAG-293`.

## Review Focus

1. **A transcript stored before the migration.** Its remember-tool result holds an `agent_memories` id. GET, PATCH and DELETE on that id must still find the note. Pinned in Task 2's migration test: ids are copied verbatim.
2. **Revert after a replacement.** Approving a replacement retires the old note. Reverting it must bring back exactly that note and no other, including a note the person archived by hand. Pinned in Task 3's lineage test, ported from today's repository tests.
3. **A caller's note in a shared agent.** A colleague's `auto` note must reach the colleague's runs, not the owner's, nor a co-session with someone else. Pinned in Task 6's test.
4. **An admin opening someone's notebook.** Someone's personal notebook must be refused. A named agent's list must show the admin its shared notes and none of its callers' notes. Pinned in Task 5's test.
5. **An erase that leaves traces.** No revision, usage row, dismissal or personal signal of an erased note or user may remain. Pinned in Task 7's test.

---

### Task 1: Notebook readers

**Files:**
- Modify: `src/corporate_memory/scope.py` (M10's module)
- Test: `tests/corporate_memory/test_scope.py` (one new test)

**Interfaces:**
- Consumes: M10's `Scope`, `MemoryReader` and its clauses.
- Produces: `MemoryReader` gains `user_id: str | None = None` and `agent_callers: tuple[tuple[str, frozenset[str] | None], ...] = ()` (an agent id, and the callers whose notes are admitted, `None` meaning all), and three constructors:
  - `MemoryReader.notebook_of_user(user_id)`: admits `user:<user_id>`;
  - `MemoryReader.notebook_of_agent(agent_id)`: the owner's curation reader; admits `agent:<agent_id>` and every `agent:<agent_id>/user:*`;
  - `MemoryReader.agent_run(agent_id, reader_ids)`: admits `agent:<agent_id>`, and `agent:<agent_id>/user:<x>` only when every reader of the run is `x`.

  `admits`, `item_clause` and `revision_clause` cover the new kinds. `organisation()` and `member()` still admit none of them.

- [ ] **Step 1: Write the failing test** (exception 2: what each reader admits)

Append to `tests/corporate_memory/test_scope.py`:

```python
def test_notebook_readers_admit_only_their_own_notes():
    me = MemoryReader.notebook_of_user("u1")
    assert me.admits("user:u1") and not me.admits("user:u2") and not me.admits("all")
    assert not me.admits("agent:a1/user:u1")

    curator = MemoryReader.notebook_of_agent("a1")
    assert curator.admits("agent:a1") and curator.admits("agent:a1/user:u2") and not curator.admits("agent:a2")

    solo = MemoryReader.agent_run("a1", ["u2"])
    assert solo.admits("agent:a1") and solo.admits("agent:a1/user:u2")
    assert not solo.admits("agent:a1/user:owner") and not solo.admits("user:u2")

    shared = MemoryReader.agent_run("a1", ["u2", "u3"])
    assert shared.admits("agent:a1") and not shared.admits("agent:a1/user:u2")

    for reader in (MemoryReader.organisation(), MemoryReader.member({"g1"})):
        assert not reader.admits("user:u1") and not reader.admits("agent:a1")
```

- [ ] **Step 2: Run it to verify it fails**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/corporate_memory/test_scope.py -q`
Expected: FAIL with `AttributeError: type object 'MemoryReader' has no attribute 'notebook_of_user'`.

- [ ] **Step 3: Implement**

Add the fields and constructors to `MemoryReader`:

```python
    user_id: str | None = None
    agent_callers: tuple[tuple[str, frozenset[str] | None], ...] = ()

    @classmethod
    def notebook_of_user(cls, user_id: str) -> MemoryReader:
        return cls(everyone=False, user_id=user_id)

    @classmethod
    def notebook_of_agent(cls, agent_id: str) -> MemoryReader:
        return cls(everyone=False, agent_callers=((agent_id, None),))

    @classmethod
    def agent_run(cls, agent_id: str, reader_ids: Iterable[str]) -> MemoryReader:
        readers = frozenset(reader_ids)
        callers = readers if len(readers) == 1 else frozenset()
        return cls(everyone=False, agent_callers=((agent_id, callers),))

    def _agent_admits(self, agent_id: str | None, caller: str | None) -> bool:
        for allowed_agent, callers in self.agent_callers:
            if allowed_agent != agent_id:
                continue
            if caller is None or callers is None:
                return True
            return caller in callers
        return False
```

`callers is None` means "every caller" (the curation reader). A run admits a caller's note only when that caller is the run's one reader, so a co-session gets only the agent's shared notes.

In `admits`, after the organisational branches:

```python
        if parsed.kind == KIND_USER:
            return self.user_id is not None and parsed.user_id == self.user_id
        if parsed.kind == KIND_AGENT:
            return self._agent_admits(parsed.agent_id, None)
        if parsed.kind == KIND_AGENT_USER:
            return self._agent_admits(parsed.agent_id, parsed.user_id)
        return False
```

In `item_clause`, append:

```python
        if self.user_id is not None:
            clauses.append(sa.and_(items.c.scope_kind == KIND_USER, items.c.scope_user_id == self.user_id))
        for agent_id, callers in self.agent_callers:
            clauses.append(sa.and_(items.c.scope_kind == KIND_AGENT, items.c.scope_agent_id == agent_id))
            on_agent = sa.and_(items.c.scope_kind == KIND_AGENT_USER, items.c.scope_agent_id == agent_id)
            if callers is None:
                clauses.append(on_agent)
            elif callers:
                clauses.append(sa.and_(on_agent, items.c.scope_user_id.in_(sorted(callers))))
```

`revision_clause` builds the same set on the `scope` string: `user:<id>`, `agent:<id>`, and either `like(f"agent:{agent_id}/user:%")` with the id escaped, or `in_` over the explicit `agent:<id>/user:<x>` strings. Give it the same fail-closed shape as M10's: a value that does not parse is admitted by no reader.

- [ ] **Step 4: Run it to verify it passes**

Run: `.venv/bin/pytest tests/corporate_memory/test_scope.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/corporate_memory/scope.py tests/corporate_memory/test_scope.py
git commit -m "feat(memory): notebook readers for a person, an agent's owner and an agent run"
```

### Task 2: The migration

**Files:**
- Create: `migrations/versions/<NNNN>_memory_notes.py` (the move), and `migrations/shipped/<NNNN>_memory_notes`
- Modify: `src/models/memory_items.py` (new columns); create `src/models/user_memory_settings.py`
- Update: `migrations/HEAD`
- Test: `tests/db_pg/test_memory_notes_migration_pg.py` (new; one test)

**Interfaces:**
- Produces, in the schema:
  - `memory_items` gains `replaces_item_id`, `activated_at`, `shared_at` and `auto_applied_at` (all nullable). `auto_applied_at` is M9's: set only when automatic capture wrote the note active, it drives the next-chat notice and the "Added automatically" mark. `status` gains the values `pending` and `suggested` for notebook scopes; `retired_at` is the note's archive time.
  - `memory_item_revisions` gains `origin`, `reason`, `observed_at`, `source_session_id`, `source_turn_id`, `source_message_id` and `captured_signal_id` (all nullable). `captured_signal_id` is M9's provenance column, copied from `agent_memories`; later revisions copy it like the other provenance columns.
  - `user_memory_settings(user_id PK, mode NOT NULL DEFAULT 'propose', updated_at)`.

- [ ] **Step 1: Write the failing test** (exception 3: a migration and its data mapping)

`tests/db_pg/test_memory_notes_migration_pg.py`. Upgrade to the revision before this one (`migrate_to_head` style, see `tests/db_pg/test_chat_user_memory_pg.py::migrated`, but `command.upgrade(cfg, "<previous>")`), seed, upgrade to head, and assert:

```python
def test_notes_move_into_memory_items_with_their_ids_scopes_lineage_and_the_consent(pg_engine):
    import sqlalchemy as sa
    from alembic import command

    cfg = _alembic_cfg(pg_engine)
    command.upgrade(cfg, PREVIOUS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO agents (id, owner_user_id, name, slug, is_default, memory_write_mode, status) VALUES "
            "('dflt','u1','Default','default-1',true,'off','ready'),('named','u1','Helper','helper',false,'auto','ready')"
        ))
        conn.execute(sa.text(
            "INSERT INTO agent_memories (id, agent_id, owner_user_id, content, status, created_at, activated_at, archived_at, "
            "replaces_id, written_by_user_id, shared_at, origin, reason, source_session_id) VALUES "
            "('m-old','dflt','u1','Litres.','archived','2026-10-01','2026-10-01','2026-10-02',NULL,'u1',NULL,'stated',NULL,'s1'),"
            "('m-new','dflt','u1','Hectolitres.','active','2026-10-02','2026-10-02',NULL,'m-old','u1',NULL,'stated',NULL,'s2'),"
            "('m-pend','dflt','u1','Czech.','pending','2026-10-03',NULL,NULL,NULL,'u1',NULL,'observed','asked twice',NULL),"
            "('m-sugg','dflt','u1','FY starts July.','suggested','2026-10-03',NULL,'2026-10-03',NULL,'u1',NULL,'stated',NULL,NULL),"
            "('a-shared','named','u1','Use EUR.','active','2026-10-04','2026-10-04',NULL,NULL,'u2','2026-10-05',NULL,NULL,NULL),"
            "('a-caller','named','u1','Call me Bo.','active','2026-10-04','2026-10-04',NULL,NULL,'u2',NULL,NULL,NULL,NULL),"
            "('a-orphan','named','u1','Old.','active','2026-10-04','2026-10-04',NULL,NULL,NULL,NULL,NULL,NULL,NULL)"
        ))
    command.upgrade(cfg, "head")
    with pg_engine.connect() as conn:
        items = {r.id: r for r in conn.execute(sa.text(
            "SELECT i.id, i.status, i.scope_kind, i.scope_user_id, i.scope_agent_id, i.replaces_item_id, i.shared_at, "
            "r.statement, r.created_by, r.origin, r.reason, r.source_session_id, r.scope "
            "FROM memory_items i JOIN memory_item_revisions r ON r.item_id = i.id AND r.revision = i.current_revision"
        ))}
        mode = conn.execute(sa.text("SELECT mode FROM user_memory_settings WHERE user_id = 'u1'")).scalar_one()
    assert {k: v.status for k, v in items.items()} == {
        "m-old": "retired", "m-new": "active", "m-pend": "pending", "m-sugg": "suggested",
        "a-shared": "active", "a-caller": "active", "a-orphan": "active",
    }
    assert items["m-new"].scope == "user:u1" and items["m-new"].replaces_item_id == "m-old"
    assert items["a-shared"].scope == "agent:named" and items["a-shared"].shared_at is not None
    assert items["a-caller"].scope == "agent:named/user:u2" and items["a-caller"].created_by == "u2"
    assert items["a-orphan"].scope == "agent:named/user:u1"
    assert (items["m-pend"].origin, items["m-pend"].reason) == ("observed", "asked twice")
    assert items["m-old"].source_session_id == "s1"
    assert mode == "off"
```

Define `_alembic_cfg` and `PREVIOUS` (the value of `migrations/HEAD` before this revision) at the top of the file. Add any `agents` column that is `NOT NULL` without a default to the insert; check `src/models/agents.py`.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_memory_notes_migration_pg.py -q -m pg`
Expected: FAIL. The column `replaces_item_id` does not exist.

- [ ] **Step 3: The migration**

```python
def upgrade() -> None:
    op.add_column("memory_items", sa.Column("replaces_item_id", sa.String(), nullable=True))
    op.add_column("memory_items", sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memory_items", sa.Column("shared_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memory_items", sa.Column("auto_applied_at", sa.DateTime(timezone=True), nullable=True))
    for name in ("origin", "reason", "source_session_id", "source_turn_id", "source_message_id", "captured_signal_id"):
        op.add_column("memory_item_revisions", sa.Column(name, sa.String(), nullable=True))
    op.add_column("memory_item_revisions", sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("idx_memory_items_replaces", "memory_items", ["replaces_item_id"])
    op.create_table(
        "user_memory_settings",
        sa.Column("user_id", sa.String(), primary_key=True),
        sa.Column("mode", sa.String(), nullable=False, server_default="propose"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.execute(
        """
        WITH notes AS (
            SELECT m.*, a.is_default,
                   CASE
                     WHEN a.is_default THEN 'user:' || m.owner_user_id
                     WHEN m.shared_at IS NOT NULL THEN 'agent:' || m.agent_id
                     ELSE 'agent:' || m.agent_id || '/user:' || COALESCE(m.written_by_user_id, m.owner_user_id)
                   END AS scope
            FROM agent_memories m JOIN agents a ON a.id = m.agent_id
        )
        INSERT INTO memory_items (id, status, current_revision, provenance, verification, legacy_required,
                                  created_at, updated_at, retired_at, activated_at, shared_at, replaces_item_id, auto_applied_at,
                                  scope_kind, scope_group_id, scope_user_id, scope_agent_id)
        SELECT id,
               CASE status WHEN 'archived' THEN 'retired' ELSE status END,
               1, 'note', 'unverified', false,
               created_at, COALESCE(activated_at, archived_at, created_at), archived_at, activated_at, shared_at, replaces_id, auto_applied_at,
               CASE WHEN is_default THEN 'user' WHEN shared_at IS NOT NULL THEN 'agent' ELSE 'agent_user' END,
               NULL,
               CASE WHEN is_default THEN owner_user_id WHEN shared_at IS NOT NULL THEN NULL
                    ELSE COALESCE(written_by_user_id, owner_user_id) END,
               CASE WHEN is_default THEN NULL ELSE agent_id END
        FROM notes
        """
    )
    op.execute(
        """
        INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, entities, scope, domain_ids,
                                           proposal_id, created_by, created_at, origin, reason, observed_at,
                                           source_session_id, source_turn_id, source_message_id, captured_signal_id)
        SELECT 'mir_' || m.id, m.id, 1, '', m.content, '[]'::json,
               CASE
                 WHEN a.is_default THEN 'user:' || m.owner_user_id
                 WHEN m.shared_at IS NOT NULL THEN 'agent:' || m.agent_id
                 ELSE 'agent:' || m.agent_id || '/user:' || COALESCE(m.written_by_user_id, m.owner_user_id)
               END,
               '[]'::jsonb, NULL, COALESCE(m.written_by_user_id, m.owner_user_id), m.created_at,
               m.origin, m.reason, m.created_at, m.source_session_id, m.source_turn_id, m.source_message_id,
               m.captured_signal_id
        FROM agent_memories m JOIN agents a ON a.id = m.agent_id
        """
    )
    op.execute(
        """
        INSERT INTO user_memory_settings (user_id, mode)
        SELECT owner_user_id, COALESCE(memory_write_mode, 'propose') FROM agents
        WHERE is_default AND deleted_at IS NULL
        ON CONFLICT (user_id) DO NOTHING
        """
    )
```

The downgrade deletes the rows with `provenance = 'note'` and their revisions, drops `user_memory_settings`, and drops the added columns and index. `agent_memories` still holds the originals until Task 8's drop migration, so nothing is lost by rolling back this one.

Before you rely on them, check three things against `src/models/memory_items.py` and the revision table's migration:
- the column names and types (`entities` JSON or JSONB, `domain_ids` JSONB);
- whether `title` is `NOT NULL`;
- whether a revision id has a required format.

Use `''` for `title` if it is required. A note whose agent no longer exists has no `agents` row and is not migrated. List the count in the PR; today such notes are already unreachable.

- [ ] **Step 4: The models**

Add the columns to `MemoryItem` and `MemoryItemRevision`, exactly as the migration names them, and create `src/models/user_memory_settings.py`:

```python
from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class UserMemorySetting(Base):
    __tablename__ = "user_memory_settings"

    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    mode: Mapped[str] = mapped_column(String, nullable=False, server_default="propose")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
```

Register it in `src/models/__init__.py` the way the other models are.

- [ ] **Step 5: Run it**

Run: `.venv/bin/pytest tests/db_pg/test_memory_notes_migration_pg.py tests/test_alembic_revision_ratchet.py -q`, plus the Alembic round-trip and schema-parity tests by path.
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add migrations/ src/models/ tests/db_pg/test_memory_notes_migration_pg.py
git commit -m "feat(memory): notes move into memory_items with their ids, scopes and lineage"
```

### Task 3: The notebook repository

**Files:**
- Create: `src/repositories/memory_notes_pg.py`
- Modify: `src/repositories/__init__.py` (a Postgres-only `_REGISTRY` entry `memory_notes` and a `memory_notes_repo()` factory)
- Test: port the lineage tests that exercise `agent_memories_pg` (`grep -ln "approve\|revert\|restore" tests/db_pg/*agent_memor*`) to `memory_notes_repo()`; add none

**Interfaces:**
- Consumes: Task 1's readers, and Task 2's columns.
- Produces: `MemoryNotesPgRepository` with:
  - `create(*, id: str, scope: str, content: str, status: str, created_by: str, origin: str | None, reason: str | None, replaces_id: str | None, source_session_id: str | None, source_turn_id: str | None, source_message_id: str | None, captured_signal_id: str | None = None, auto_applied_at: datetime | None = None) -> None`. `captured_signal_id` goes on revision 1 and `auto_applied_at` on the item, so a note captured after the move keeps its notice and mark exactly as a migrated one does. When `status == "active"` and `replaces_id` is set, it retires the replaced lineage under the notebook lock.
  - `get(id: str, *, reader: MemoryReader) -> dict | None`.
  - `list(*, reader: MemoryReader, status: str | None = None) -> list[dict]`, newest first.
  - `list_active(*, reader: MemoryReader) -> list[dict]`, newest first, `status = 'active'`.
  - `approve(id: str, *, reader: MemoryReader, content: str | None = None) -> None`.
  - `revert(id: str, *, reader: MemoryReader) -> None`.
  - `restore(id: str, *, reader: MemoryReader) -> bool`.
  - `archive(id: str, *, reader: MemoryReader) -> None`.
  - `update_content(id: str, content: str, *, reader: MemoryReader) -> bool`: a new revision; only an active note.
  - `set_shared(id: str, shared: bool, *, reader: MemoryReader) -> None`: a new revision whose scope is `agent:<id>` (share), or `agent:<id>/user:<writer>` (unshare). `shared_at` is kept on re-share and cleared on unshare.
  - `mark_suggested(id: str, *, reader: MemoryReader, content: str | None, conn) -> bool`: used by `suggest_note`.
  - `erase(id: str, *, reader: MemoryReader) -> None`: the hard erase (Task 7).
  - `count_recent(*, reader: MemoryReader, since: datetime) -> int` and `count_pending(*, reader: MemoryReader) -> int`.
  - `list_for_sessions(session_ids: list[str], *, reader: MemoryReader) -> dict[str, list[dict]]`: keyed by `source_session_id`, exactly the shape `agent_memories_pg.list_for_sessions` returns today (the export calls `.get(sid, [])` on it). Each row has `id`, `source_turn_id`, `status` and `content_length` only, for the conversation export.

  Every row a read returns is shaped like `agent_memories` rows, so the façade's serializer is unchanged:

  ```python
  {"id", "agent_id", "owner_user_id", "content", "status", "source_session_id", "source_turn_id", "source_message_id",
   "created_at", "activated_at", "archived_at", "origin", "reason", "replaces_id", "written_by_user_id", "shared_at",
   "captured_signal_id", "auto_applied_at"}
  ```

  `captured_signal_id` is the current revision's and `auto_applied_at` the item's, so M9's `added_automatically` field and `composer_state`'s `auto_noted` read the same values after the move. `status` `retired` reads as `archived`, `archived_at` is `retired_at`, `replaces_id` is `replaces_item_id`, and `written_by_user_id` is revision 1's `created_by`. `agent_id` and `owner_user_id` are resolved from the scope: for `user:<u>`, the user's default agent and `u`; for an agent scope, the agent and its owner. The resolution is one join on `agents`, done in the query.

- [ ] **Step 1: Port the lineage tests**

Change each existing lineage test's repository from `agent_memories_repo()` to `memory_notes_repo()`, and create its notes with `scope=` instead of `agent_id=`. Pass `reader=MemoryReader.notebook_of_user(...)` or `notebook_of_agent(...)` to each call. The assertions stay. These tests are the lineage contract (approve retires, revert un-retires exactly by timestamp, restore refuses when a descendant is active), and porting them is updating a test whose use case holds.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest <the ported files> -q -m pg`
Expected: FAIL with `ImportError: cannot import name 'memory_notes_repo'`.

- [ ] **Step 3: Implement the lineage SQL**

Port the recursive CTEs from `src/repositories/agent_memories_pg.py:125-349` onto `memory_items`:
- `replaces_id` becomes `replaces_item_id`;
- `'archived'` becomes `'retired'`;
- `archived_at` becomes `retired_at`;
- `agent_id = :agent_id` becomes "the same notebook", i.e. the same `scope_kind`, `scope_user_id` and `scope_agent_id` as the target. A user note's lineage stays in that user's scope, and an agent note's in that agent.

The notebook lock is `pg_advisory_xact_lock(hashtext('memory-notes:' || :notebook_key))`, where the key is `user:<id>` or `agent:<id>`. Every multi-row mutation takes it, as `_lock_agent_memories` does today. Each one takes its timestamp **after** acquiring the lock, as `agent_memories_pg` does: a chat that started during the wait must not load a note activated "before" it (#3352's race). The ported tests include that race test, if one exists; if none does, port the ordering exactly and say so in the PR.

The retire step, for one:

```sql
WITH RECURSIVE lineage(id) AS (
    SELECT CAST(:replaced AS TEXT)
    UNION
    SELECT i.id FROM memory_items i JOIN lineage l ON i.replaces_item_id = l.id
    WHERE i.scope_kind = :kind AND i.scope_user_id IS NOT DISTINCT FROM :user_id
      AND i.scope_agent_id IS NOT DISTINCT FROM :agent_id
)
UPDATE memory_items SET status = 'retired', retired_at = :now, updated_at = :now
WHERE status = 'active' AND id <> :keep_id AND id IN (SELECT id FROM lineage)
```

Because a lineage's notes share one scope kind, `scope_kind`, `scope_user_id` and `scope_agent_id` bound the walk. For an agent notebook, where a caller's notes and shared notes differ in kind, match on `scope_agent_id` alone, and take `kind` and `user_id` out of the predicate.

`update_content` and `set_shared` insert revision `current_revision + 1`, copying the current revision's provenance columns. They bump `current_revision` and, for `set_shared`, the item's scope columns, in the same transaction. Every read applies `reader.item_clause(memory_items)` and joins the current revision.

- [ ] **Step 4: Register the repository**

In `src/repositories/__init__.py`:

```python
    "memory_notes": {
        PG: ("src.repositories.memory_notes_pg", "MemoryNotesPgRepository"),
    },
```

Add a `memory_notes_repo()` factory next to `memory_items_repo()`, and add `"memory_notes_repo"` to `__all__` and to `tests/db_pg/test_repository_factory.py::_FACTORY_NAMES`. Add `MemoryNotesPgRepository` to M10's reader guard (`tests/test_memory_reader_guard.py::REPOSITORIES`), and its writes (`create`, `approve`, `revert`, `restore`, `archive`, `update_content`, `set_shared`, `mark_suggested`, `erase`) to `WRITES`. The reads (`get`, `list`, `list_active`, `count_recent`, `count_pending`, `list_for_sessions`) must take a reader, and the writes take one too, so a write can only act on a note its caller can read.

- [ ] **Step 5: Run the ported tests and the guards**

Run: `.venv/bin/pytest <the ported files> tests/test_memory_reader_guard.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repository_factory.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/repositories/ tests/
git commit -m "feat(memory): a notebook repository over memory_items, with today's lineage rules"
```

### Task 4: The per-user consent

**Files:**
- Create: `src/repositories/user_memory_settings_pg.py`; register `user_memory_settings` (Postgres only) and `user_memory_settings_repo()`
- Modify: `app/chat/user_memory.py` (`memory_on_for`, `composer_state`, and a new `personal_mode(user_id)`)
- Modify: `app/api/kai.py:1668` (the rule file's write mode)
- Modify: `app/api/agents_admin.py:607-612` (a `memory_write_mode` change on a default agent mirrors into the setting)
- Modify: `app/chat/agent_profile.py:831-840` (`_context_skill` reads the right mode)

**Interfaces:**
- Produces:
  - `user_memory_settings_repo().get_mode(user_id: str) -> str` (`"propose"` when there is no row);
  - `user_memory_settings_repo().set_mode(user_id: str, mode: str) -> None`;
  - `personal_mode(user_id: str) -> str` in `app/chat/user_memory.py`.

- [ ] **Step 1: Implement**

```python
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.models.user_memory_settings import UserMemorySetting

MODES = frozenset({"off", "propose", "auto"})


class UserMemorySettingsPgRepository:
    def __init__(self, engine):
        self._engine = engine
        self._table = UserMemorySetting.__table__

    def get_mode(self, user_id: str) -> str:
        with self._engine.connect() as conn:
            mode = conn.execute(sa.select(self._table.c.mode).where(self._table.c.user_id == user_id)).scalar()
        return mode if mode in MODES else "propose"

    def set_mode(self, user_id: str, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(mode)
        stmt = pg_insert(self._table).values(user_id=user_id, mode=mode)
        with self._engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_update(index_elements=["user_id"], set_={"mode": mode, "updated_at": sa.func.now()})
            )
```

Rewire the readers of the personal setting:
- `personal_mode(user_id)` returns `user_memory_settings_repo().get_mode(user_id)`.
- `memory_on_for(session, agent)` uses `personal_mode(agent["owner_user_id"])` when the agent is the default one, and the agent's own `memory_write_mode` otherwise.
- `composer_state` reads `personal_mode(user_id)`.
- `kai.py:1668` passes `write_mode=personal_mode(agent["owner_user_id"])`.
- `_context_skill` reads the agent's own mode, unchanged for named agents.
- `agents_admin.py`: when `PUT /api/v1/agents/{id}` changes `memory_write_mode` on a default agent, it also calls `set_mode(owner, mode)`. `/me/memories` changes the setting this way until M14 gives it its own route.

Grep for every remaining read of the default agent's mode (`git grep -n "memory_write_mode" -- app src`) and move each personal one to `personal_mode`.

- [ ] **Step 2: Run the consent tests**

Run: `.venv/bin/pytest tests/db_pg/test_chat_user_memory_pg.py tests/test_kai_workspace_user_memory.py tests/test_chat_user_memory.py -q`
Expected: PASS unchanged. These tests set the mode through `PUT /api/v1/agents/{id}`, which now mirrors into the setting.

- [ ] **Step 3: Commit**

```bash
git add src/repositories/ app/chat/ app/api/kai.py app/api/agents_admin.py
git commit -m "feat(memory): Remember things about me is a per-user setting"
```

### Task 5: Write path and the façade

**Files:**
- Modify: `app/api/agent_memory.py` (`write_memory`)
- Modify: `app/api/agents_admin.py:1655-1889` (the memory routes, `_load_agent_memory`, `_in_budget_ids`, the agent-delete cascade at `:1349-1351`)
- Modify: `src/repositories/memory_signals_pg.py:247-291` (`suggest_note` on `memory_items`)
- Modify: `src/corporate_memory/personal_capture.py` (M9's router: `_duplicate` and `default_agent_of` reads)
- Modify: `app/chat/user_memory.py` (`caller_may_remember`), `app/api/mcp/foundation_tools.py` (the `remember` description's personal-off sentence)
- Test: `tests/test_agent_memory_admin_api.py` (one new test; every existing test passes unchanged)

**Interfaces:**
- Consumes: Tasks 1, 3 and 4.
- Produces: `notebook_scope(agent: dict, caller_user_id: str) -> str` and `notebook_reader(agent: dict, caller_user_id: str) -> MemoryReader`, in a new `src/corporate_memory/notebook.py`:
  - a default agent gives `user:<owner>`, read by `notebook_of_user(owner)`;
  - for a named agent, its owner reads with `notebook_of_agent(agent_id)`, and any other caller with `agent_run(agent_id, [caller])`;
  - an admin who is not the owner, on any named agent, reads with `MemoryReader.agent_shared(agent_id)`: the agent's shared notes only, never a caller's (U3, revised 2026-10-12). On a person's default agent an admin gets nothing. Add the constructor in Task 1 as `cls(everyone=False, agent_callers=((agent_id, frozenset()),))`. An empty caller set admits `agent:<id>` and no `agent:<id>/user:*` note, so admin curation of a system agent never shows a person's private notes;
  - a named agent writes into `agent:<agent_id>/user:<caller>`.

- [ ] **Step 1: Write the failing test** (exception 2: the admin read removal)

Append to `tests/test_agent_memory_admin_api.py`, using the file's fixtures:

```python
def test_an_admin_sees_an_agents_shared_notes_and_nobodys_private_ones(client_with_owner_and_admin):
    world = client_with_owner_and_admin
    response = world.client.get(f"/api/v1/agents/{world.owner_default_agent_id}/memories", headers=world.admin_headers)
    assert response.status_code == 404
    assert world.client.get(f"/api/v1/agents/{world.owner_default_agent_id}/memories", headers=world.owner_headers).status_code == 200
    listed = world.client.get(f"/api/v1/agents/{world.named_agent_id}/memories", headers=world.admin_headers)
    assert listed.status_code == 200
    assert {note["id"] for note in listed.json()["data"]} == {world.shared_note_id}
```

Name the fixture after what the file provides. Check how it builds an owner and an admin, and whether a non-owner gets 404 (`agent_not_found`) or 403 (`agent_not_owned`); assert the code the route returns for a non-owner non-admin, so the admin is indistinguishable from any other non-owner.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_agent_memory_admin_api.py -q`
Expected: the new test FAILS (200 for the admin); every existing test PASSES.

- [ ] **Step 3: Re-point**

- **`write_memory`.**
  - Read the mode from `personal_mode(user_id)` for a default agent, and from `agent["memory_write_mode"]` otherwise.
  - Write through `memory_notes_repo().create(...)` with `scope=notebook_scope(agent, user_id)`, passing M9's `captured_signal_id` through and `auto_applied_at=now` only when `captured_signal_id` is set and the computed status is `active`, as `write_memory` does on `agent_memories` before the move. A pending captured note approved later keeps `auto_applied_at` empty.
  - `replaces` reads the target with `memory_notes_repo().get(replaces, reader=notebook_reader(agent, user_id))`; `may_replace` is unchanged.
  - `count_recent` and `count_pending` take the same reader.
  - Return the same dict.
  - Move the `off` refusal after the scope check, so `scope="organization"` with personal memory `off` still writes the line's pending draft (spec §5.1). The draft is a `pending` note in `user:<me>`; **Save for me** on it is refused (`memory_writes_disabled`) while the setting is `off`.
- **`caller_may_remember`** advertises the tool while personal memory is not `off` *or* `organization_capture_available()`. Add one sentence to the `remember` description: "When the user turned memory about themselves off, only `scope="organization"` works."
- **The routes.**
  - `_load_agent_memory` becomes `memory_notes_repo().get(memory_id, reader=notebook_reader(agent, user["id"]))`.
  - The list, create, PATCH and DELETE handlers call the Task 3 methods with that reader, and `_in_budget_ids` lists with it.
  - The GET list keeps admitting an admin (`_load_agent(..., require_owner=False, allow_grantee=False)`), but with `notebook_reader`. For another person's default agent, the route answers 404 explicitly, before it lists anything: `if agent.get("is_default") and str(agent["owner_user_id"]) != user["id"]: raise _err(404, "agent_not_found", "Agent not found")`. The empty reader alone would produce an empty 200, which tells an admin the person has no notes. For a named agent it admits only the shared notes. PATCH and DELETE stay owner-only, so an admin governs a shared note by reading its directive flags, not by editing it.
  - The serializer and every refusal code stay as they are. DELETE calls `erase` (Task 7).
- **The cascade.** Deleting an agent erases its notebook: every item with `scope_agent_id = <id>`, through `erase`.
- **`suggest_note`.** Read the note with `SELECT ... FROM memory_items i JOIN memory_item_revisions r ... WHERE i.id = :id AND i.status = 'pending' AND i.scope_user_id = :owner FOR UPDATE`, then call `memory_notes_repo().mark_suggested(..., conn=conn)` in the same transaction. The signal is written as today.
- **M9's router.** `_duplicate` lists with `notebook_of_user(owner)` from `memory_notes_repo()`; `route_personal` passes the user's default agent to `write_memory` exactly as before.

- [ ] **Step 4: Run the façade suites**

Run: `.venv/bin/pytest tests/test_agent_memory_admin_api.py tests/test_agent_memory_write_api.py tests/test_remember_mcp_tool.py tests/test_agent_memory_provenance.py tests/db_pg/test_chat_user_memory_pg.py tests/db_pg/test_memory_organization_remember_route_pg.py tests/db_pg/test_personal_capture_pg.py -q`
Expected: PASS, with no change to any existing assertion other than the ones naming a deliberate change: the admin read. Any other failure is a façade break: fix the code, not the test.

- [ ] **Step 5: Commit**

```bash
git add app/ src/ tests/test_agent_memory_admin_api.py
git commit -m "feat(memory): notes are written and served from memory_items; admins no longer read notebooks"
```

### Task 6: Materializers

**Files:**
- Modify: `app/chat/agent_profile.py:1117-1240` (`memory_visible_to` is deleted; `active_memories_for_readers` reads through `MemoryReader.agent_run`)
- Modify: `app/api/kai.py:1622-1637` (`_active_notes_in_budget`)
- Modify: `app/chat/user_memory.py:216-221` (the composer count)
- Modify: `src/conversation_export.py:723,795`, `app/api/conversations_export.py:72,87,177`, `app/worker/kinds_conversation_export.py:304,319,653` (`repo_bundle.memories` becomes `memory_notes_repo()`, read with an export reader)
- Modify: `scripts/bench_memory/agnes.py:118-164` (`reset_notebook`, `read_notebook`)
- Test: `tests/db_pg/test_chat_user_memory_pg.py` (one new test)

**Interfaces:**
- Consumes: Tasks 1, 3 and 5.

- [ ] **Step 1: Write the failing test** (exception 2: who receives an agent's notes)

Append to `tests/db_pg/test_chat_user_memory_pg.py`, reusing `memory_world` and a named agent owned by `u1` that `u2` may run:

```python
def test_a_callers_note_reaches_only_that_callers_runs(memory_world):
    from app.chat.agent_profile import active_memories_for_readers
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_notes_repo

    named = memory_world.named_agent(owner="u1", shared_with="u2")
    notes = memory_notes_repo()
    notes.create(id="n-shared", scope=f"agent:{named['id']}", content="Use EUR.", status="active", created_by="u1",
                 origin="stated", reason=None, replaces_id=None, source_session_id=None, source_turn_id=None, source_message_id=None)
    notes.create(id="n-caller", scope=f"agent:{named['id']}/user:u2", content="Call me Bo.", status="active", created_by="u2",
                 origin="stated", reason=None, replaces_id=None, source_session_id=None, source_turn_id=None, source_message_id=None)
    ids = lambda readers: {note["id"] for note in active_memories_for_readers(named, readers)}
    assert ids(["u2"]) == {"n-shared", "n-caller"}
    assert ids(["u1"]) == {"n-shared"}
    assert ids(["u1", "u2"]) == {"n-shared"}
    owner_view = {n["id"] for n in notes.list(reader=MemoryReader.notebook_of_agent(named["id"]))}
    assert owner_view == {"n-shared", "n-caller"}
```

Build `named_agent` from the fixture's existing helpers, or with `agents_repo().create(...)` and an agent grant, the way `tests/db_pg/test_agent_memory_provenance*` does.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_chat_user_memory_pg.py -q -m pg -k only_that_callers`
Expected: FAIL. `ids(["u1"])` includes `n-caller` while it reads `agent_memories`.

- [ ] **Step 3: Re-point**

- **`active_memories_for_readers(agent_row, reader_ids, *, shared_only=False)`** returns `memory_notes_repo().list_active(reader=MemoryReader.agent_shared(agent_row["id"]) if shared_only else MemoryReader.agent_run(agent_row["id"], reader_ids))`. An empty `reader_ids` returns `[]`, as today, whatever `shared_only` says. `memory_visible_to` is deleted; grep its callers first and re-point each.
- **`kai._active_notes_in_budget(agent, session)`** reads a default agent's notes with `notebook_of_user(owner)`, only when the session's readers are exactly `[owner]`. It keeps the `activated_at <= session.started_at` cutoff and the budget.
- **The composer count** uses `notebook_of_user(user_id)`.
- **The conversation export.**
  - **The reader.** It reads `memory_notes_repo().list_for_sessions(ids, reader=MemoryReader.export_metadata(ids))`. Add to Task 1's reader `export_sessions: frozenset[str] = frozenset()` and `export_only: bool = False`, and a constructor `export_metadata(session_ids)` that sets both.
  - **Who accepts it.** `list_for_sessions` accepts only an export reader, and only for ids inside `reader.export_sessions`; any other id raises `ValueError`. So the reader is bound to the sessions the export already selected, never global. Every other read refuses it (`if reader.export_only: raise ValueError` in `get`, `list` and `list_active`).
  - **The shape.** The result keeps today's `{session_id: [row, ...]}` shape. Rows carry `content_length` computed in SQL (`length(r.statement)`) instead of the text, so `src/conversation_export.py::_memory_entry` (`:502-511`) reads `row["content_length"]` where it computed `len(row["content"])`; it is the one line that changes there. The exported fields stay `memory_id`, `turn_id`, `status` and `content_length`.
- **The benchmark helpers** use `memory_notes_repo()` with `notebook_of_user(owner)`, and `erase` for the reset.

- [ ] **Step 4: Run the materializer suites**

Run: `.venv/bin/pytest tests/db_pg/test_chat_user_memory_pg.py tests/test_kai_workspace_user_memory.py tests/test_chat_user_memory.py tests/test_agent_profile*.py tests/test_conversation_export*.py tests/db_pg/test_agent_memory_provenance*.py -q`
Expected: PASS. A provenance test that asserted the owner's runs receive a caller's unshared note pins the behaviour this milestone changes; update its expectation and say so in the PR.

- [ ] **Step 5: Commit**

```bash
git add app/ src/ scripts/bench_memory/agnes.py tests/db_pg/test_chat_user_memory_pg.py
git commit -m "feat(memory): sessions read notes from memory_items through notebook readers"
```

### Task 7: Hard erase, admin counts and erase

**Files:**
- Modify: `src/repositories/memory_notes_pg.py` (`erase`, `erase_user`, `summary_for_user`)
- Create: `app/api/admin_user_memory.py` (`GET /api/admin/users/{user_id}/memory/summary`, `DELETE /api/admin/users/{user_id}/memory`), included in `app/main.py`
- Modify: `app/api/users.py:499-` (a hard account delete calls `erase_user`)
- Modify: `cli/commands/admin.py` area (an `agnes admin user memory summary|erase` command group)
- Modify: `src/audit_events.py`, `src/audit_posture.py`, `docs/api-reference.md`, `app/web/templates/admin_user_detail.html` (the counts and an **Erase personal memory** action), `app/api/mcp/...` exemptions (no MCP tool: vault-like admin erase is never MCP-exposed)
- Test: `tests/db_pg/test_admin_user_memory_pg.py` (new; one test)

**Interfaces:**
- Produces:
  - `erase(id, *, reader)`: deletes the item. Its revisions and domain rows go by FK cascade (check that `memory_item_revisions` and `memory_item_domains` cascade; add `DELETE` statements if not). It also deletes `memory_item_usage` and `memory_item_dismissals` rows for the item, and `memory_signals` rows with `capture_id = id` and `owner_user_id` set.
  - `erase_user(user_id) -> dict[str, int]`: erases every item with `scope_kind = 'user' AND scope_user_id = user_id`, and every `agent_user` item with `scope_user_id = user_id`. It also deletes the user's personal signals and declines (`owner_user_id = user_id`) and the `user_memory_settings` row. Notes the user wrote that an agent's owner shared (`agent:<id>`) belong to that agent and stay.
  - `summary_for_user(user_id) -> {"active": int, "waiting": int, "retired": int, "last_write": str | None}`: counts only, never text.

- [ ] **Step 1: Write the failing test** (basic coverage of the new routes: main use, refusal, boundary)

```python
def test_an_admin_sees_counts_and_erases_one_users_personal_memory_completely(admin_memory_world):
    world = admin_memory_world
    summary = world.client.get(f"/api/admin/users/{world.analyst_id}/memory/summary", headers=world.admin)
    assert summary.status_code == 200 and summary.json()["active"] == 2 and "content" not in summary.text
    assert world.client.get(f"/api/admin/users/{world.analyst_id}/memory/summary", headers=world.analyst).status_code == 403

    assert world.client.delete(f"/api/admin/users/{world.analyst_id}/memory", headers=world.admin).status_code == 204
    leftover = world.count_rows_mentioning(world.analyst_secret)
    assert leftover == {"memory_items": 0, "memory_item_revisions": 0, "memory_item_usage": 0, "memory_signals": 0}
    assert world.shared_agent_note_survives()
```

The `admin_memory_world` fixture builds on `tests/db_pg/_parity_sweep_util.py::build_seeded_client`, and seeds the analyst with:
- two personal notes containing `analyst_secret`, one with a usage row;
- a personal signal linked by `capture_id`;
- a caller note in an agent owned by the admin;
- a note the analyst wrote that the admin's agent shared.

`count_rows_mentioning` queries each table for rows whose text, or whose item id, belongs to the analyst's erased notes. Write it in the fixture with plain SQL.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_admin_user_memory_pg.py -q -m pg`
Expected: FAIL with 404 (no route).

- [ ] **Step 3: Implement**

The routes are `require_admin`, write audit rows through `log_safe`, and never return text:
- `memory.user_summary_read` is a read posture;
- `memory.user_erase` is an action, with the counts erased.

Register both in `src/audit_events.py` and `src/audit_posture.py`. In the API-coverage classification, the CLI is `agnes admin user memory summary <user>` and `agnes admin user memory erase <user> --yes`; MCP is `_EXEMPT`, with the reason "an admin erase of a person's memory is never an agent tool". Add the routes to `docs/api-reference.md`.

`app/api/users.py`'s hard-delete path calls `memory_notes_repo().erase_user(user_id)` before the user row goes, and adds the counts to its audit record.

The admin user page (Jinja, `admin_user_detail.html`, inside the existing "Credentials & activity" section) shows the three counts and an **Erase personal memory** button, behind the page's existing confirm pattern. It is a Jinja page with no React head, so it stays Jinja ([`docs/frontend-spa.md`](../../frontend-spa.md)).

- [ ] **Step 4: Run it and the audit guards**

Run: `.venv/bin/pytest tests/db_pg/test_admin_user_memory_pg.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_cli_api_parity.py tests/test_api_docs_coverage.py tests/test_documentation_api_triple_surface.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/ src/ cli/ docs/api-reference.md tests/db_pg/test_admin_user_memory_pg.py
git commit -m "feat(memory): hard erase of notes, and admin counts and erase for one person"
```

### Task 8: Drop `agent_memories` and its DuckDB pair

**Files:**
- Create: `migrations/versions/<NNNN>_drop_agent_memories.py` and its `migrations/shipped/` marker; update `migrations/HEAD`
- Delete: `src/repositories/agent_memories.py`, `src/repositories/agent_memories_pg.py`
- Modify:
  - `src/models/agents.py:228-256` (delete `AgentMemory`)
  - `src/repositories/__init__.py:200,768-770,1595-1596` (the `__all__` entry, the `_REGISTRY` entry, the factory)
  - `tests/test_repository_registry_pg_first_ratchet.py:31`, `tests/db_pg/test_repo_module_pg_first_ratchet.py:40`, `tests/db_pg/test_repository_factory.py` (the pins)
  - `tests/db_pg/test_schema_parity.py` (`DUCKDB_ONLY_TABLES` gains `agent_memories`)
  - `scripts/migrate_duckdb_to_pg/` (the `agent_memories` entries)
- Leave unchanged: `src/db.py`. The DuckDB table stays as orphaned schema, as `knowledge_items`'s did (#3838).

- [ ] **Step 1: The drop migration**

```python
def upgrade() -> None:
    op.drop_table("agent_memories")


def downgrade() -> None:
    op.create_table(
        "agent_memories",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source_session_id", sa.String(), nullable=True),
        sa.Column("source_turn_id", sa.String(), nullable=True),
        sa.Column("source_message_id", sa.String(), nullable=True),
        sa.Column("origin", sa.String(), nullable=True),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("replaces_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("written_by_user_id", sa.String(), nullable=True),
        sa.Column("shared_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        """
        INSERT INTO agent_memories (id, agent_id, owner_user_id, content, source_session_id, source_turn_id,
                                    source_message_id, origin, reason, replaces_id, status, created_at,
                                    activated_at, archived_at, written_by_user_id, shared_at)
        SELECT i.id,
               COALESCE(i.scope_agent_id, (SELECT a.id FROM agents a WHERE a.owner_user_id = i.scope_user_id AND a.is_default LIMIT 1)),
               COALESCE(i.scope_user_id, (SELECT a.owner_user_id FROM agents a WHERE a.id = i.scope_agent_id)),
               r.statement, f.source_session_id, f.source_turn_id, f.source_message_id, f.origin, f.reason,
               i.replaces_item_id, CASE i.status WHEN 'retired' THEN 'archived' ELSE i.status END,
               i.created_at, i.activated_at, i.retired_at, f.created_by, i.shared_at
        FROM memory_items i
        JOIN memory_item_revisions r ON r.item_id = i.id AND r.revision = i.current_revision
        JOIN memory_item_revisions f ON f.item_id = i.id AND f.revision = 1
        WHERE i.scope_kind IN ('user', 'agent', 'agent_user')
        """
    )
```

Check the column list against migrations `0050`, `0117`, `0196` and `0270` before relying on it; the downgrade must recreate exactly what they built.

- [ ] **Step 2: Delete the pair**

Delete both modules and the `AgentMemory` model. Remove the `_REGISTRY` entry, the factory and the `__all__` name. Remove the two ratchet pins and the factory-list name, and add `agent_memories` to `DUCKDB_ONLY_TABLES`. Remove the migrator's `_PK_COLUMNS` entry and any FK reference to `agent_memories` in `scripts/migrate_duckdb_to_pg/`.

`git grep -n "agent_memories" -- src app services scripts cli` must then find only migrations and `src/db.py`.

On DuckDB, every `memory_notes_repo()` call raises `RequiresPostgresBackend`, which `app/main.py` turns into the typed 501. Add `/api/v1/agents/{agent_id}/memories` to the status-parity sweep's `_PG_ONLY_ROUTE_EXEMPTIONS` if the sweep reaches it. It skips parameterised paths, so check before adding.

- [ ] **Step 3: Run the ratchets and parity**

Run: `.venv/bin/pytest tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/db_pg/test_repository_factory.py tests/db_pg/test_schema_parity.py tests/test_backend_split_guard.py tests/test_alembic_revision_ratchet.py -q`, and the Alembic round-trip tests by path.
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add -A migrations/ src/ scripts/migrate_duckdb_to_pg/ tests/
git commit -m "chore(memory): drop agent_memories and its frozen DuckDB pair"
```

### Task 9: Docs, glossary, CHANGELOG, verification

**Files:**
- Modify: `GLOSSARY.md` (the Memory section intro, Memory Item, Memory Note, Memory Notebook, from spec §16)
- Modify: `app/user_docs/chat-memory.md`, `app/user_docs/agents.md:329-366` (who sees an agent's notes; admins no longer read a notebook)
- Create: `changelog.d/memory-notes-in-memory-items.md`

- [ ] **Step 1: The glossary**

Through `agnes-domain-language`, replace the Memory section intro and the three entries with spec §16's text, adjusted to what M11 ships:
- Memory Notes are Memory Items in a person's or an agent's scope;
- a notebook has notes for every caller and notes for each caller;
- the owner of an agent sees both, and the owner's runs use only the shared ones and their own.

Keep the _Avoid_ lists.

In `docs/RBAC.md`, under the Admin short-circuit, add the exemption: "Admin does not read a person's personal Memory Notes (`user:*`) or the notes a caller's runs wrote in an agent (`agent:<id>/user:<caller>`); it sees counts and may erase them. It does read an agent's shared notes (`agent:<id>`), which every caller receives." Say it is deliberate, so nobody restores the short-circuit for them.

- [ ] **Step 2: The user guide**

- `app/user_docs/agents.md`: who gets which notes of a shared agent (the new rule), and that an admin cannot open someone's notebook.
- `app/user_docs/chat-memory.md`: with memory about yourself off, you can still suggest a fact for everyone.

- [ ] **Step 3: The fragment**

```markdown
### Changed
- **Memory notes are stored with the rest of Agnes's memory.** Notes move from the agent notebook
  table into the memory store, with the same ids, statuses and history; the notebook pages, the chat
  line, the `remember` tool and `agnes agent memory` work as before. "Remember things about me" is
  now a setting of the person, not of their default agent. With it off, a fact can still be
  suggested for everyone from the chat line.
- **BREAKING: admins can no longer read a person's own notes, or the notes a caller's runs wrote
  in an agent.** They still read an agent's shared notes, see counts per person, and can erase one
  person's personal memory (`agnes admin user memory summary|erase`); a hard account delete erases
  it too.
- **BREAKING: an agent owner's own runs no longer use notes a colleague's runs wrote** unless the
  owner shares them; the owner still sees them and can share them.

### Removed
- **The `agent_memories` table and its DuckDB repository.** On the DuckDB app-state backend the
  notebook routes answer `501 requires_postgres_backend`.
```

- [ ] **Step 4: The lanes**

```bash
source .venv/bin/activate
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py -q
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```

`src/repositories/__init__.py` is likely a merge magnet. If the impacted lane refuses, run every file named in Tasks 2–8 by path.

- [ ] **Step 5: A live check without model calls**

On a local Postgres instance with `chat_user_memory` on, walk the façade by hand with the CLI:
- `agnes agent memory add`, `list`, `edit`, `archive`, `restore` and `delete` on your default agent;
- the same on a named agent;
- `curl` the list route as an admin (refused);
- `agnes admin user memory summary` for a test user.

Paste the outputs into the PR.

- [ ] **Step 6: The company-brain benchmark slice (gated)**

The slice's "personal stays personal" gate covers this milestone. It is **gated on Jordan Burger approving the spend and a working bench key**. Without both, record the deferral and keep the PR in draft.

- [ ] **Step 7: Commit, push, open the PR**

```bash
git add GLOSSARY.md app/user_docs/ changelog.d/memory-notes-in-memory-items.md
git commit -m "docs(memory): glossary, guide and changelog for notes in the memory store"
git push -u origin HEAD
```

Open the PR with "Refs #3258", "Refs #3113" and "Refs TEAG-293", tag Zdenek Srotyr for review, and list in its body:
- each test's exception (Task 1: 2; Task 2: 3; Task 3: ported tests; Task 5: 2; Task 6: 2; Task 7: basic coverage);
- the façade quirks kept on purpose;
- the count of orphan notes the migration skipped;
- any provenance test whose expectation changed;
- the CBB result or its deferral.

Do not arm auto-merge until Zdenek approves.

## Self-review

- **Spec coverage.**
  - §4.1 tables: Task 2. `user_memory_settings` and the revision provenance columns are as specified; `replaces_item_id`, `activated_at` and `shared_at` on `memory_items` are added by U15.
  - §4.2 mapping: Task 2. Two changes from the spec's table follow U15: pending notes stay notes rather than proposals, and replacement chains stay separate items linked by `replaces_item_id` rather than revisions of one item.
  - §4.3 DuckDB pair: Task 8, following #3838's precedent (code removed, DuckDB schema left).
  - §4.4 façade: Task 5.
  - §5.1 (the off setting no longer hides organisation suggestions): Task 5.
  - §5.2 (named agents write into the caller's agent scope): Task 5 (`notebook_scope`).
  - §6 hard erase: Task 7.
  - §7.1 notebook readers: Task 1.
  - §7.2 (callers' notes reach only their runs; co-sessions get shared notes): Tasks 1 and 6.
  - §7.3 (no admin read; counts and erase; account erase): Tasks 5 and 7.
  - §16 glossary: Task 9.
- **Spec amendments this plan needs**, made in PR #4123 alongside it:
  - U15 recorded;
  - §3's "proposals" bullet and §4.1's `improvement_proposals` row say proposals are for organisation scopes;
  - §4.2's table rows for `pending` and `replaces_id` follow U15;
  - §5's write-path table says a personal `remember` writes a pending note, not a proposal.
- **Not in M11:** one allocator and personal delivery on any agent (M12); `rescope` beyond today's share (M13); `/api/me/memory/*` and the merged page (M14).
- **Type consistency.**
  - The readers `notebook_of_user`, `notebook_of_agent` and `agent_run` are defined in Task 1, used in Tasks 3, 5, 6 and 7; `export_metadata` and `export_only` are added to the same class in Task 6.
  - `memory_notes_repo()` and its methods are defined in Task 3 and extended in Task 7 (`erase_user`, `summary_for_user`).
  - `notebook_scope` and `notebook_reader` are defined in Task 5, used in Task 6.
  - `personal_mode` and `user_memory_settings_repo()` are defined in Task 4, used in Task 5.
