# M10 Memory Scope Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every memory item revision and proposal a Memory Scope (`all`, `group:<group_id>`, `user:<id>`, `agent:<id>`, `agent:<id>/user:<id>`), and make every repository read of memory take a `MemoryReader` that filters on it in SQL. The organisation pipeline then cannot read a personal or agent scope by construction, before any personal row exists.

**Architecture:**
- One module, `src/corporate_memory/scope.py`, owns the scope grammar (`Scope`) and the reader (`MemoryReader`), including the SQL clauses each table needs.
- One Alembic revision does the data change:
  - renames `memory_item_revisions.audience` to `scope`;
  - rewrites proposal payloads' `audience` key to `scope`;
  - rewrites any group name in a scope to its group id;
  - copies the current scope onto `memory_items` as indexed columns.
- Every read method on the memory repositories gains a required keyword-only `reader: MemoryReader`. A whole-surface guard fails CI when a public read lacks one.
- The API renames the field to `scope` and keeps `audience` for one release, on input and output.
- No personal or agent item is written yet. That is M11.

**Tech Stack:** Python 3.13, SQLAlchemy and Alembic (Postgres only), FastAPI, pydantic, React and TypeScript (the `/admin/improvement` pages), pytest with the `pg` marker.

**Spec:** [`docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md`](../specs/2026-10-12-unified-memory-scopes-design.md) §3 (Memory Scope), §4.1 (tables), §7 (isolation), §11 (surfaces), §14 (M10), §16 (vocabulary).

## Global Constraints

- **Amendments of 2026-10-14** (this plan was written on 2026-10-12; these supersede anything below that contradicts them):
  - **After M9a.** Build after M9a (spec §14): the organisation reader excludes signals by origin (`ROUTED_ORIGINS`), not by `owner_user_id IS NULL`, so a lesson an agent's owner promotes, which keeps its `agent_id`, still reaches the pipeline. The `signal_clause` and open-questions steps below carry the change.
  - **Channel scopes, if ruled.** If Jordan Burger rules #4465's R3 before M10 is built, the grammar gains `channel:<channel_id>` (`KIND_CHANNEL = "channel"`) and `agent:<agent_id>/channel:<channel_id>` (`KIND_AGENT_CHANNEL = "agent_channel"`), and the Task 2 migration adds a nullable `memory_items.scope_channel_id`, so the chat-channels work needs no second migration of the store. No M10 reader admits either kind: their readers (live channel membership) arrive with the channel's own delivery work. If R3 is not ruled by then, leave them out; adding a kind later is one more column.
  - **Agent readers follow #4484.** [#4484](https://github.com/keboola/agnes-the-ai-analyst/pull/4484) delivers an agent's notes at `.claude/rules/agent_memory.md` inside an `<agent_notes>` data fence, and gives a Slack channel thread (`Surface.SLACK_THREAD`, `app/chat/agent_profile.py::memory_audience_is_public`) the agent's shared notes only (`shared_only`). M10 adds no agent reader; the agent constructors are M11's, and M11 maps `shared_only` onto `MemoryReader.agent_shared(agent_id)`. No reader in this plan may widen what a public-audience session reads.
  - **The isolation sweep allows an owner's own reads.** The sweep forbids a reader from returning another person's or another agent's rows; it must not forbid an owner reader returning the owner's own notes, which `knowledge_search` over notes (M12, spec §8.3) and the bundle (§18 Q6) need. M10 has no owner readers yet, so write the sweep's assertion as "no row outside the reader's scopes", not "no personal row at all".
  - **Cross-plan review of 2026-10-14:**
    - **A reader for M9a's router.** `MemoryReader.agent_router(agent_id)` sets `agent_signals_of` (a new optional field beside `personal_signals_of`) and admits only that agent's `agent_capture` and `agent_decline` signals; `src/corporate_memory/agent_capture.py` is its only caller. Add M9a's reads (`unconsumed_agent_signals`, `agent_declined`) and writes (`record_agent_signals`, `mark_agent_routed`, `record_agent_decline`, `delete_stale_agent_signals`, `delete_agent_signal_for_note`) to the guard's read and write lists, as M9's personal ones are.
    - **The organisation clause keeps both conditions:** routed origin excluded **and** `owner_user_id IS NULL` (the `signal_clause` code below).
    - **The isolation sweep seeds the routed signals the way the routers write them:** `record_personal_signals` for the personal one and `record_agent_signals` for the agent one, never `replace_for_conversation` with an owner set.
    - **Migrations:** write the revision with any name, then run `scripts/dev/renumber_migration.py`; tests that upgrade to "the revision before this one" take it from `ScriptDirectory.from_config(cfg).get_revision(<this revision>).down_revision`, never a hard-coded id.
  - **Every proposal has a scope.** `proposal_clause` admits a proposal only by its payload's `scope`, so the Task 2 backfill gives `scope = 'all'` to every proposal without one, semantic and source-gap ones included (not only `target_kind = 'memory'`), and every writer of a proposal (`improvement_agent.py`, the semantic and source-gap paths, retarget) sets `scope` explicitly. Otherwise `MemoryReader.organisation()` would hide every non-memory proposal (found while planning M13).
  - **Metric owners as reviewers** (#4464). `metric_owner_scope(user)` in `src/corporate_memory/curation.py` decides who may **review** a semantic-model finding; it sits beside `MemoryReader`, not under it. M10 keeps the call and replaces only #4464's "a proposal with no scope is organisation" check in `sees_proposal` with `MemoryReader.organisation().proposal_clause`, so an agent- or channel-scoped finding never reaches a metric owner.

- **Order.** Build after M9 and M9a are merged, after M6 PR 4 (#4133, which adds reads to the same three repositories) is merged, and only after the **go/no-go** of spec §14. B1 must have been re-run on a pinned model (Opus 5.5) and B2 must have run on the dev tier. If B1 on the pinned model writes notes on its own and B2 adds little, the store move is re-argued before it is built.
- **The group-id fix may land first.** A separate task fixes group audiences reaching nobody: the review dialog writes `group:<id>` while delivery matches names. If it has landed, Task 2's name-to-id rewrite finds nothing to do; the rewrite is written so it is correct either way.
- **Scope grammar,** verbatim from spec §3: `all`, `group:<group_id>`, `user:<user_id>`, `agent:<agent_id>`, `agent:<agent_id>/user:<user_id>`. An id is any run of characters other than whitespace, `:` and `/`, at most 128 long (agent ids are dashed UUIDs, group ids 32-hex, user ids vary).
- **Domains stay a separate axis** (spec §2.2, U9). `domain_ids` and the domain checks in `admits` and `sees_proposal` are unchanged.
- **Readers in M10:**
  - `MemoryReader.organisation()` admits `all` and every `group:*`, and signals of no routed origin (`ROUTED_ORIGINS`: M9's personal and M9a's agent-capture origins; spec §5.5 point 2 — a promoted signal keeps its `agent_id` and is still admitted). It is used by the improvement agent, the check and re-check jobs, the reviewer and curator routes, the pipeline and impact views, the admin lists, and the open-questions reader.
  - `MemoryReader.member(group_ids)` admits `all` and the given groups. It is used by delivery, received items, knowledge search, the bundle and the sync manifest.
  - Personal and agent scopes are admitted by no reader until M11; spec §7.1's owner readers arrive with their rows.
- **No unscoped read.** Every public read method of `MemoryItemsPgRepository`, `ImprovementProposalsPgRepository`, `MemorySignalsPgRepository`, `MemoryChecksPgRepository`, `MemoryItemUsagePgRepository` and `MemoryOpenQuestionsPgRepository` takes `reader: MemoryReader` as a required keyword-only argument (spec §7.1).
- **API compatibility:**
  - `scope` is the field.
  - `audience` is still accepted on input and still returned on output, with the same value, for one release.
  - The `GET /api/memory/bundle` response keeps its shape and gains `scope`.
  - The OpenAPI snapshot and `web/src/api/schema.d.ts` move in the same diff (`make update-openapi-snapshot`).
- **Stored enum values stay.** The check reason `audience_not_checkable` keeps its string, because it is persisted in `memory_check_evaluations` and listed in `check_scoring.py`. Say so in the PR.
- **Vocabulary.** The UI label and CLI column are "Scope". The glossary term **Memory Scope** lands in `GLOSSARY.md` in this PR (spec §16; `agnes-domain-language`), and the Memory Item entry's "with an audience" becomes "with a Memory Scope".
- **CLI.** No flag is named `--scope` (CLAUDE.md reserves it for `auto|local|server`). The CLI only prints the scope; it sets none.
- **Postgres only:** one Alembic revision with a `migrations/shipped/<revision>` marker, taking the next free number; no `src/db.py` step.
- **No comments in code; tests only under the named exceptions,** and the PR description names each.
- **CHANGELOG:** one `changelog.d/` fragment, `### Changed`, noting the deprecated `audience` field.
- **Linear:** the PR carries `Refs #3258`, `Refs #3113` and `Refs TEAG-293`.

## Review Focus

1. **A scope string that does not parse,** whether stored, sent as an edit, or migrated from a hand-written value. It must be refused on write with 422 `invalid_scope`, and a stored one must be readable by no reader, never treated as `all`. Pinned in Task 1's test and Task 3's test.
2. **A group renamed after an item was approved for it.** Delivery must still reach the group's members, because the scope holds the id. Pinned in Task 3's test.
3. **A personal row reaching any route.** No `/api/memory*` route, knowledge search, the bundle or the sync manifest may return a `user:` or `agent:` scoped item, proposal or signal, to an admin or to anyone else. Pinned in Task 6's isolation sweep.
4. **A new repository read added without a reader** in a later PR. CI must fail. Pinned in Task 5's guard.
5. **An old client sending `audience`,** or reading it. It must keep working for one release, with the value mirrored into `scope`. Pinned in Task 4's test.

---

### Task 1: The scope grammar and the reader

**Files:**
- Create: `src/corporate_memory/scope.py`
- Test: `tests/corporate_memory/test_scope.py` (new; one test)

**Interfaces:**
- Produces:
  - `ALL = "all"`; kind constants `KIND_ALL`, `KIND_GROUP`, `KIND_USER`, `KIND_AGENT`, `KIND_AGENT_USER`
  - `class Scope` (frozen dataclass: `kind`, `group_id`, `user_id`, `agent_id`), with `Scope.parse(value: str) -> Scope` (raises `ValueError`), `str(scope)`, `scope.organisational -> bool`, and `scope.columns() -> dict[str, str | None]` (the four item columns)
  - `class MemoryReader` (frozen dataclass: `everyone: bool`, `group_ids: frozenset[str]`, `all_groups: bool`, `personal_signals_of: str | None`), with:
    - `MemoryReader.organisation()` and `MemoryReader.member(group_ids)`
    - `reader.admits(scope: str) -> bool`
    - `reader.item_clause(items: sa.Table) -> ColumnElement[bool]`
    - `reader.revision_clause(revisions: sa.Table) -> ColumnElement[bool]`
    - `reader.proposal_clause(proposals: sa.Table) -> ColumnElement[bool]`
    - `reader.signal_clause(signals: sa.Table) -> ColumnElement[bool]`

- [ ] **Step 1: Write the failing test** (exception 3: a parser; exception 2: what a reader admits)

```python
from __future__ import annotations

import pytest

from src.corporate_memory.scope import MemoryReader, Scope


def test_scopes_parse_strictly_and_each_reader_admits_only_its_own():
    for text in ("all", "group:g1", "user:u-1", "agent:2f1c-9a", "agent:2f1c-9a/user:u-1"):
        assert str(Scope.parse(text)) == text
    for bad in ("", "everyone", "group:", "group:a/b", "user: u1", "agent:a/user:", "group:Finance Team", "user:" + "x" * 129):
        with pytest.raises(ValueError):
            Scope.parse(bad)
    assert Scope.parse("group:g1").organisational and not Scope.parse("user:u1").organisational

    organisation = MemoryReader.organisation()
    member = MemoryReader.member({"g1"})
    assert organisation.admits("all") and organisation.admits("group:g9")
    assert member.admits("all") and member.admits("group:g1") and not member.admits("group:g9")
    for reader in (organisation, member):
        assert not reader.admits("user:u1")
        assert not reader.admits("agent:a1")
        assert not reader.admits("agent:a1/user:u1")
        assert not reader.admits("group:Finance Team")
```

- [ ] **Step 2: Run it to verify it fails**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/corporate_memory/test_scope.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.corporate_memory.scope'`.

- [ ] **Step 3: Implement**

`src/corporate_memory/scope.py`:

```python
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.sql.elements import ColumnElement

ALL = "all"

KIND_ALL = "all"
KIND_GROUP = "group"
KIND_USER = "user"
KIND_AGENT = "agent"
KIND_AGENT_USER = "agent_user"

ORGANISATIONAL_KINDS = frozenset({KIND_ALL, KIND_GROUP})

_ID = r"[^\s:/]{1,128}"

GROUP_SCOPE_SQL = r"^group:[^\s:/]{1,128}$"

_PATTERN = re.compile(
    rf"^(?:all|group:(?P<group>{_ID})|user:(?P<user>{_ID})|agent:(?P<agent>{_ID})(?:/user:(?P<agent_user>{_ID}))?)$"
)


@dataclass(frozen=True)
class Scope:
    kind: str
    group_id: str | None = None
    user_id: str | None = None
    agent_id: str | None = None

    @classmethod
    def parse(cls, value: str) -> Scope:
        match = _PATTERN.match(value or "")
        if match is None:
            raise ValueError(f"invalid memory scope: {value!r}")
        if match["group"]:
            return cls(KIND_GROUP, group_id=match["group"])
        if match["user"]:
            return cls(KIND_USER, user_id=match["user"])
        if match["agent_user"]:
            return cls(KIND_AGENT_USER, agent_id=match["agent"], user_id=match["agent_user"])
        if match["agent"]:
            return cls(KIND_AGENT, agent_id=match["agent"])
        return cls(KIND_ALL)

    def __str__(self) -> str:
        if self.kind == KIND_GROUP:
            return f"group:{self.group_id}"
        if self.kind == KIND_USER:
            return f"user:{self.user_id}"
        if self.kind == KIND_AGENT:
            return f"agent:{self.agent_id}"
        if self.kind == KIND_AGENT_USER:
            return f"agent:{self.agent_id}/user:{self.user_id}"
        return ALL

    @property
    def organisational(self) -> bool:
        return self.kind in ORGANISATIONAL_KINDS

    def columns(self) -> dict[str, str | None]:
        return {
            "scope_kind": self.kind,
            "scope_group_id": self.group_id,
            "scope_user_id": self.user_id,
            "scope_agent_id": self.agent_id,
        }


def _parse_or_none(value: str) -> Scope | None:
    try:
        return Scope.parse(value)
    except ValueError:
        return None


@dataclass(frozen=True)
class MemoryReader:
    everyone: bool
    group_ids: frozenset[str] = frozenset()
    all_groups: bool = False
    personal_signals_of: str | None = None
    agent_signals_of: str | None = None

    @classmethod
    def organisation(cls) -> MemoryReader:
        return cls(everyone=True, all_groups=True)

    @classmethod
    def agent_router(cls, agent_id: str) -> MemoryReader:
        return cls(everyone=False, agent_signals_of=agent_id)

    @classmethod
    def member(cls, group_ids: Iterable[str]) -> MemoryReader:
        return cls(everyone=True, group_ids=frozenset(group_ids))

    def admits(self, scope: str) -> bool:
        parsed = _parse_or_none(scope)
        if parsed is None:
            return False
        if parsed.kind == KIND_ALL:
            return self.everyone
        if parsed.kind == KIND_GROUP:
            return self.all_groups or parsed.group_id in self.group_ids
        return False

    def _string_clause(self, column: ColumnElement[str]) -> ColumnElement[bool]:
        clauses = []
        if self.everyone:
            clauses.append(column == ALL)
        if self.all_groups:
            clauses.append(column.op("~")(GROUP_SCOPE_SQL))
        elif self.group_ids:
            clauses.append(column.in_(sorted(f"group:{gid}" for gid in self.group_ids)))
        return sa.or_(*clauses) if clauses else sa.false()

    def item_clause(self, items: sa.Table) -> ColumnElement[bool]:
        clauses = []
        if self.everyone:
            clauses.append(items.c.scope_kind == KIND_ALL)
        if self.all_groups:
            clauses.append(sa.and_(items.c.scope_kind == KIND_GROUP, items.c.scope_group_id.isnot(None)))
        elif self.group_ids:
            clauses.append(sa.and_(items.c.scope_kind == KIND_GROUP, items.c.scope_group_id.in_(sorted(self.group_ids))))
        return sa.or_(*clauses) if clauses else sa.false()

    def revision_clause(self, revisions: sa.Table) -> ColumnElement[bool]:
        return self._string_clause(revisions.c.scope)

    def proposal_clause(self, proposals: sa.Table) -> ColumnElement[bool]:
        return self._string_clause(proposals.c.payload["scope"].astext)

    def signal_clause(self, signals: sa.Table) -> ColumnElement[bool]:
        from src.repositories.memory_signals_pg import ROUTED_ORIGINS

        if self.personal_signals_of is not None:
            return signals.c.owner_user_id == self.personal_signals_of
        if self.agent_signals_of is not None:
            return sa.and_(
                signals.c.origin.in_(("agent_capture", "agent_decline")), signals.c.agent_id == self.agent_signals_of
            )
        return sa.and_(signals.c.origin.notin_(ROUTED_ORIGINS), signals.c.owner_user_id.is_(None))
```

Each clause fails closed:
- **Strict group match.** The group match is the same regular expression `Scope.parse` uses, so a malformed stored value such as `group:` is admitted by no reader, in SQL as in Python.
- **No scope, no proposal.** A proposal with no `scope` key is admitted by none: there is no default to `all`. The migration gives every existing proposal its key, and `payload.py` always writes one.

- [ ] **Step 4: Run it to verify it passes**

Run: `.venv/bin/pytest tests/corporate_memory/test_scope.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/corporate_memory/scope.py tests/corporate_memory/test_scope.py
git commit -m "feat(memory): the Memory Scope grammar and MemoryReader"
```

### Task 2: The migration and the item store

**Files:**
- Create: `migrations/versions/<NNNN>_memory_scope.py`, `migrations/shipped/<NNNN>_memory_scope` (empty); update `migrations/HEAD`
- Modify: `src/models/memory_items.py` (`MemoryItemRevision.scope`; four columns and two indexes on `MemoryItem`)
- Modify: `src/repositories/memory_items_pg.py` (`create_item`, `add_revision`, `_insert_revision`, `_select_current`)
- Test: `tests/db_pg/test_memory_items_pg.py` (one new test)

**Interfaces:**
- Consumes: Task 1's `Scope`.
- Produces:
  - `create_item(*, item_id, title, statement, entities, scope: str, domain_ids, provenance, proposal_id, created_by, legacy_required=False, conn=None)`
  - `add_revision(item_id, *, title, statement, entities, scope: str, domain_ids, proposal_id, created_by, conn=None)`
  - Both raise `ValueError` for a scope `Scope.parse` refuses, and both write the four `memory_items.scope_*` columns in the same transaction.
  - Rows returned by `_select_current` carry `scope`, and still carry `audience` with the same value, for one release.

- [ ] **Step 1: Write the failing test** (exception 3: a migration and its data rewrite)

Append to `tests/db_pg/test_memory_items_pg.py`, following the file's existing fixture for a migrated engine. Use `migrate_to_head` from `tests/db_pg/_schema_replay.py`, exactly as `tests/db_pg/test_chat_user_memory_pg.py::migrated` does, so the migration runs:

```python
def test_the_scope_migration_renames_the_column_keys_groups_by_id_and_copies_the_current_scope(pg_engine, monkeypatch):
    import sqlalchemy as sa
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "<the revision before this one>")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO user_groups (id, name, is_system) VALUES ('g1', 'Finance', false)"))
        conn.execute(sa.text("INSERT INTO memory_items (id, status, current_revision, provenance) VALUES ('i1','active',1,'proposal'),('i2','active',1,'proposal'),('i3','active',1,'proposal')"))
        conn.execute(sa.text(
            "INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, audience) VALUES "
            "('r1','i1',1,'t','s','group:Finance'),('r2','i2',1,'t','s','group:g1'),('r3','i3',1,'t','s','all')"
        ))
        conn.execute(sa.text(
            "INSERT INTO improvement_proposals (id, target_kind, action, status, subject, payload) VALUES "
            "('p1','memory','create','drafted','x', '{\"audience\": \"group:Finance\", \"statement\": \"s\"}'::jsonb)"
        ))
    command.upgrade(cfg, "head")
    with pg_engine.connect() as conn:
        scopes = dict(conn.execute(sa.text("SELECT item_id, scope FROM memory_item_revisions")).all())
        items = {r.id: (r.scope_kind, r.scope_group_id) for r in conn.execute(sa.text("SELECT id, scope_kind, scope_group_id FROM memory_items"))}
        payload = conn.execute(sa.text("SELECT payload FROM improvement_proposals WHERE id = 'p1'")).scalar_one()
    assert scopes == {"i1": "group:g1", "i2": "group:g1", "i3": "all"}
    assert items == {"i1": ("group", "g1"), "i2": ("group", "g1"), "i3": ("all", None)}
    assert payload["scope"] == "group:g1" and "audience" not in payload
```

Fill in `<the revision before this one>` with `migrations/HEAD`'s value when you build it. Add the columns the inserts omit if the tables require them; the test only needs the columns above to round-trip. Define `REPO_ROOT` in the file if it is missing.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_memory_items_pg.py -q -m pg -k scope_migration`
Expected: FAIL. The column `scope` does not exist.

- [ ] **Step 3: The migration**

```python
def upgrade() -> None:
    op.alter_column("memory_item_revisions", "audience", new_column_name="scope")
    op.add_column("memory_items", sa.Column("scope_kind", sa.String(), nullable=False, server_default="all"))
    op.add_column("memory_items", sa.Column("scope_group_id", sa.String(), nullable=True))
    op.add_column("memory_items", sa.Column("scope_user_id", sa.String(), nullable=True))
    op.add_column("memory_items", sa.Column("scope_agent_id", sa.String(), nullable=True))
    op.execute(
        """
        UPDATE memory_item_revisions r
        SET scope = 'group:' || g.id
        FROM user_groups g
        WHERE r.scope = 'group:' || g.name
          AND NOT EXISTS (SELECT 1 FROM user_groups x WHERE 'group:' || x.id = r.scope)
        """
    )
    op.execute(
        """
        UPDATE improvement_proposals p
        SET payload = (p.payload - 'audience') || jsonb_build_object(
            'scope',
            COALESCE(
                (SELECT 'group:' || g.id FROM user_groups g
                 WHERE p.payload->>'audience' = 'group:' || g.name
                   AND NOT EXISTS (SELECT 1 FROM user_groups x WHERE 'group:' || x.id = p.payload->>'audience')),
                p.payload->>'audience',
                'all'
            )
        )
        WHERE p.payload ? 'audience'
        """
    )
    op.execute(
        "UPDATE improvement_proposals SET payload = payload || jsonb_build_object('scope', 'all') "
        "WHERE NOT payload ? 'scope'"
    )
    op.execute(
        """
        UPDATE memory_items i
        SET scope_kind = CASE WHEN r.scope ~ '^group:[^\s:/]{1,128}$' THEN 'group'
                              WHEN r.scope = 'all' THEN 'all' ELSE 'invalid' END,
            scope_group_id = CASE WHEN r.scope ~ '^group:[^\s:/]{1,128}$' THEN substr(r.scope, 7) END
        FROM memory_item_revisions r
        WHERE r.item_id = i.id AND r.revision = i.current_revision
        """
    )
    op.create_index("idx_memory_items_scope", "memory_items", ["scope_kind", "scope_group_id"])
    op.create_index(
        "idx_memory_items_scope_owner",
        "memory_items",
        ["scope_user_id", "scope_agent_id"],
        postgresql_where=sa.text("scope_kind NOT IN ('all', 'group')"),
    )


def downgrade() -> None:
    op.drop_index("idx_memory_items_scope_owner", table_name="memory_items")
    op.drop_index("idx_memory_items_scope", table_name="memory_items")
    for column in ("scope_agent_id", "scope_user_id", "scope_group_id", "scope_kind"):
        op.drop_column("memory_items", column)
    op.execute(
        "UPDATE improvement_proposals SET payload = (payload - 'scope') || jsonb_build_object('audience', payload->>'scope') "
        "WHERE payload ? 'scope'"
    )
    op.alter_column("memory_item_revisions", "scope", new_column_name="audience")
```

The upgrade copies a malformed stored scope to the item as `scope_kind = 'invalid'`, which no reader admits. The downgrade turns ids back into names, because the code before this change matches on names. A group renamed since the upgrade comes back under its current name:

```python
    op.execute(
        "UPDATE memory_item_revisions r SET scope = 'group:' || g.name FROM user_groups g WHERE r.scope = 'group:' || g.id"
    )
    op.execute(
        "UPDATE improvement_proposals p SET payload = jsonb_set(p.payload, '{scope}', to_jsonb('group:' || g.name)) "
        "FROM user_groups g WHERE p.payload->>'scope' = 'group:' || g.id"
    )
```

Put these two statements at the top of `downgrade()`, before the key and column renames. After merging `main`, check `alembic heads` prints one head. In the PR, list any stored scope `Scope.parse` refuses after the upgrade. Find them with:

```sql
SELECT item_id, scope FROM memory_item_revisions WHERE scope <> 'all' AND scope !~ '^group:[^\s:/]{1,128}$'
```

They deliver to nobody, today and after.

- [ ] **Step 4: The model and the repository**

`src/models/memory_items.py`:
- `MemoryItemRevision.audience` becomes `scope: Mapped[str] = mapped_column(String, nullable=False, server_default="all")`.
- `MemoryItem` gains `scope_kind` (`server_default="all"`, not null), `scope_group_id`, `scope_user_id` and `scope_agent_id` (nullable), plus the two indexes exactly as the migration names them, so the round-trip test agrees.

`src/repositories/memory_items_pg.py`:
- `create_item` and `add_revision` take `scope: str` in place of `audience`. Each starts with `parsed = Scope.parse(scope)`, which raises `ValueError`.
- `_insert_revision` writes `scope=str(parsed)`.
- Each updates `memory_items` with `**parsed.columns()` in the same statement or transaction that sets `current_revision`.
- `_select_current` selects `revisions.c.scope` and also `revisions.c.scope.label("audience")`, for the one-release field.

- [ ] **Step 5: Update the writers**

Rename the payload key from `audience` to `scope` at each writer:
- `src/corporate_memory/improvement_agent.py:160` (`"scope": "all"`);
- `src/corporate_memory/retarget.py:64`;
- `src/corporate_memory/withdrawal.py:46` (`"scope": "all"`) and `:70` (`revision["scope"]`);
- `src/corporate_memory/payload.py:5` (`_EDITABLE`), `:17` (`merged["scope"] = str(merged.get("scope") or merged.get("audience") or "all")`) and `:27`;
- `src/corporate_memory/review.py`, where `_apply` passes `scope=payload["scope"]` and `_validate` replaces the prefix check with `Scope.parse(payload["scope"])` inside `try`/`except ValueError`, raising `ReviewError("invalid_scope", 422)`; the `ALLOWED_AUDIENCE_PREFIX` constant is deleted;
- `src/corporate_memory/overlay.py:38,41,63` (`scope` keys);
- `src/corporate_memory/check_sessions.py:29-32` (`str(payload.get("scope") or ALL) != ALL`);
- `scripts/bench_memory/corpus_run.py:189` (`scope="all"`).

`review._validate` also refuses an organisational review of a non-organisational scope: a `user:` or `agent:` scope in a proposal decided through the reviewer routes is `ReviewError("invalid_scope", 422)` until M11 adds owner review.

- [ ] **Step 6: Run the store tests**

Run: `.venv/bin/pytest tests/db_pg/test_memory_items_pg.py tests/db_pg/test_memory_review_pg.py tests/db_pg/test_memory_withdrawal_pg.py tests/corporate_memory/test_overlay.py tests/db_pg/test_memory_check_sessions_pg.py tests/test_alembic_revision_ratchet.py -q`
Expected: PASS once the tests that pinned `audience=` keyword arguments or `"audience"` payload keys are updated to `scope` (the use case holds; the field is renamed). Run `tests/db_pg/test_alembic_roundtrip*.py` and the schema-parity guard by path.

- [ ] **Step 7: Commit**

```bash
git add migrations/ src/models/memory_items.py src/repositories/memory_items_pg.py src/corporate_memory/ scripts/bench_memory/corpus_run.py tests/
git commit -m "feat(memory): memory items carry a Memory Scope, groups by id"
```

### Task 3: Delivery reads through a reader

**Files:**
- Modify: `src/corporate_memory/delivery.py` (`DeliveryAudience`, `_audience_matches`, `admits`, `audience_for`, `select_items`, `bundle_item`, `domain_bundle_from`)
- Modify: `src/repositories/memory_items_pg.py` (`list_active_for_delivery(*, reader)`)
- Test: `tests/db_pg/test_memory_delivery_pg.py` (one new test; existing `group:<name>` fixtures move to ids)

**Interfaces:**
- Consumes: Task 1's `MemoryReader.member`; `user_group_members_repo().list_groups_for_user(user_id) -> list[str]` (group **ids**, `src/repositories/user_group_members_pg.py:20-26`).
- Produces:
  - `DeliveryAudience(reader: MemoryReader, domain_ids: frozenset[str] | None, restricted: bool = False, dismissed: frozenset[str] = frozenset())`; the `groups` field is removed, and `reader` replaces it.
  - `audience_for(subject) -> DeliveryAudience`, built on group ids.
  - `bundle_item` returns both `scope` and `audience` (same value).

- [ ] **Step 1: Write the failing test** (exception 1: the group-name bug; it pins that a rename does not break delivery)

Append to `tests/db_pg/test_memory_delivery_pg.py`, using its `memory_world` fixture (`tests/db_pg/_memory_delivery_util.py`):

```python
def test_a_group_scoped_item_reaches_its_members_by_id_and_survives_a_rename(memory_world):
    from src.corporate_memory.delivery import audience_for, select_items
    from src.repositories import user_groups_repo

    group = user_groups_repo().get_by_name("Finance")
    item = memory_world.approve(statement="Bench is the is_bench flag.", scope=f"group:{group['id']}")
    member, outsider = memory_world.member_of("Finance"), memory_world.outsider()
    assert item["id"] in {row["id"] for row in select_items(audience_for(member))}
    assert item["id"] not in {row["id"] for row in select_items(audience_for(outsider))}
    user_groups_repo().update(group["id"], name="Finance and Control")
    assert item["id"] in {row["id"] for row in select_items(audience_for(member))}
```

Name the fixture helpers after what `tests/db_pg/_memory_delivery_util.py` already provides. If `approve`, `member_of` or `outsider` do not exist under those names, use its equivalents rather than adding new helpers. Read the file first.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_memory_delivery_pg.py -q -m pg -k survives_a_rename`
Expected: FAIL. The member does not receive the item, because delivery matches names.

- [ ] **Step 3: Implement**

In `delivery.py`:
- `DeliveryAudience` carries `reader: MemoryReader` instead of `groups`.
- `audience_for` collects group **ids** with `list_groups_for_user` and builds `MemoryReader.member(...)`. For a principal it intersects the ids across `_people_behind(subject)`, exactly as it intersects names today.
- `admits` replaces `_audience_matches(audience, ...)` with `audience.reader.admits(str(item.get("scope") or ""))`. Delete `_audience_matches`, `GROUP_PREFIX` and `AUDIENCE_ALL`, or alias `AUDIENCE_ALL = ALL` if callers outside the module import it: grep before deleting.
- `select_items` and `domain_bundle_from` read `items.list_active_for_delivery(reader=audience.reader)`. The exception is a call that carries a candidate overlay. There the base read uses `MemoryReader.organisation()`, the overlay is applied, and only then does `admits` filter with the delivery reader. A candidate can change an item's scope (an `update` from `group:<id>` to `all`), so the SQL prefilter must not drop the target before the overlay replaces its revision. `MemoryReader.organisation()` still excludes every personal and agent row, so the wider base read exposes nothing.
- `bundle_item` returns `"scope": item.get("scope") or ALL, "audience": item.get("scope") or ALL`.

In `memory_items_pg.py`, add the reader's filter to the query:

```python
    def list_active_for_delivery(self, *, reader: MemoryReader) -> list[dict]:
        stmt = (
            self._select_current()
            .where(self._items.c.status == ITEM_ACTIVE, reader.item_clause(self._items))
            .order_by(self._items.c.id)
        )
        with self._engine.connect() as conn:
            return self._rows(conn, stmt)
```

`check_sessions.check_audience` builds `DeliveryAudience(reader=MemoryReader.member(()), domain_ids=frozenset(domain_ids))`: everyone's access, as row 21 of the rebuild spec decided.

In the same test file, add to the new test: a candidate overlay whose `update` widens a `group:<id>` item to `all` reaches the outsider, through `select_items(audience_for(outsider), overlay=...)`. Build the overlay the way `tests/db_pg/test_memory_overlay_delivery_pg.py` does.

Update the delivery tests' `group:<name>` fixtures to `group:<id>`: `tests/corporate_memory/test_delivery.py`, `tests/db_pg/test_memory_delivery_pg.py`, `test_memory_check_runner_pg.py`, `test_memory_check_sessions_pg.py`, `test_memory_delivery_contract_pg.py`, `test_memory_delivery_slice_pg.py`, `test_memory_received_api_pg.py`, `tests/fixtures/memory_delivery/regression_slice.yaml` and `tests/test_cli_memory_review.py`. The use case holds; only the key changes.

- [ ] **Step 4: Run the delivery tests**

Run: `.venv/bin/pytest tests/corporate_memory/test_delivery.py tests/db_pg/test_memory_delivery_pg.py tests/db_pg/test_memory_delivery_contract_pg.py tests/db_pg/test_memory_delivery_slice_pg.py tests/db_pg/test_memory_received_api_pg.py tests/db_pg/test_memory_overlay_delivery_pg.py tests/db_pg/test_memory_check_runner_pg.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/corporate_memory/delivery.py src/corporate_memory/check_sessions.py src/repositories/memory_items_pg.py tests/
git commit -m "fix(memory): group-scoped items reach their members by group id"
```

### Task 4: The API, web, CLI and docs say `scope`

**Files:**
- Modify: `app/api/memory_review.py:75-150,225-240,308,392-406` (out models, the decision body, `_summary`, `_item`/`_revision`)
- Modify: `app/api/memory_received.py:19-26,79`, `app/api/stack_views.py:46-52,341`
- Modify: `web/src/features/improvement/{DecisionDialog.tsx,item-columns.tsx,item-sections.tsx,proposal-sections.tsx,proposal-columns.tsx,testing/harness.tsx}`, `web/src/routes/admin/improvement/proposals/$proposal_id.tsx`, `web/src/routes/memory/items.test.tsx`
- Modify: `cli/commands/memory_admin.py:170-171`
- Modify: `docs/api-reference.md` (the memory sections: lines 7136, 7428, 7453, 7518-7537, 7629), `docs/corporate-memory-v2.md`, `app/user_docs/corporate-memory.md:72`, `GLOSSARY.md` (Memory Scope; the Memory Item entry)
- Regenerate: `tests/snapshots/openapi.json`, `web/src/api/schema.d.ts` (`make update-openapi-snapshot`)
- Test: `tests/db_pg/test_memory_review_api_pg.py` (one new test)

**Interfaces:**
- Produces: every memory out model has `scope: str` and `audience: str` (deprecated, the same value). `MemoryProposalDecisionIn` takes `scope: str | None`, and still takes `audience: str | None`, which is mirrored into `scope` when `scope` is absent.

- [ ] **Step 1: Write the failing test** (basic coverage of the renamed field, both ways)

Append to `tests/db_pg/test_memory_review_api_pg.py`, using its `api` fixture:

```python
def test_a_decision_accepts_scope_or_the_old_audience_and_returns_both(api):
    group_id = api.group_id("Finance curators")
    for body in ({"scope": f"group:{group_id}"}, {"audience": f"group:{group_id}"}):
        proposal_id = api.new_proposal()
        response = api.client.patch(f"/api/memory/proposals/{proposal_id}", headers=api.admin, json={"decision": "approve", **body})
        assert response.status_code == 200, response.text
        item = api.client.get(f"/api/memory/items/{response.json()['item_id']}", headers=api.admin).json()
        assert item["scope"] == item["audience"] == f"group:{group_id}"
    refused = api.client.patch(
        f"/api/memory/proposals/{api.new_proposal()}", headers=api.admin, json={"decision": "approve", "scope": "group:not a group"}
    )
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "invalid_scope"
```

Use the fixture's real helper names for creating a proposal and looking up a group id, and the response's real key for the applied item's id. Read `tests/db_pg/test_memory_review_api_pg.py:17-80` first. If the refusal body nests its code differently, assert on the shape the existing `invalid_audience` test asserts.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_memory_review_api_pg.py -q -m pg -k old_audience`
Expected: FAIL. `scope` is an unknown field (`extra="forbid"`).

- [ ] **Step 3: The models**

In `memory_review.py`, each out model replaces `audience: str` with:

```python
    scope: str
    audience: str = Field(description="Deprecated: the same value as scope; removed in the next release.")
```

`_summary` sets both from `payload.get("scope") or "all"`; `_item`/`_revision` read the row's `scope` and set `audience` from it. `MemoryProposalDecisionIn` gains `scope: str | None = Field(None, max_length=200)`, keeps `audience` with the same deprecation description, and gets:

```python
    @model_validator(mode="after")
    def _scope_from_audience(self) -> MemoryProposalDecisionIn:
        if self.scope is None and self.audience is not None:
            self.scope = self.audience
        self.audience = None
        return self
```

The edits dict at `:490` then carries `scope` only, so `edited_fields` records `scope`. Apply the same out-model change to `ReceivedItemOut` (`memory_received.py:26,79`) and `MemoryDomainItemSummary` (`stack_views.py:46-52,341`).

- [ ] **Step 4: Web, CLI, docs, glossary**

- **Web.** In the files listed, read and send `scope` instead of `audience`. The select's label becomes "Scope". `audienceLabel` becomes `scopeLabel`: `'all'` maps to `'Everyone'`, and `group:<id>` maps to the group's name from the targets list, or `'Group'` when the id is unknown. The raw id is never shown. Keep `audience_hint` as it is: it is the signal's hint, a different field. Run `pnpm --dir web check`.
- **CLI.** `memory_admin.py:171` prints `Scope: {row['scope']}`; `tests/test_cli_memory_review.py:153` follows.
- **Docs.** In `docs/api-reference.md`'s memory sections, name `scope` (with `audience` as deprecated), the grammar, and `group:<id>`. Update `docs/corporate-memory-v2.md`'s item model, its "who receives an item" text and its `DeliveryAudience` description. In `app/user_docs/corporate-memory.md:72`, "approved it for an audience that includes you" becomes "approved it for everyone, or for a group you are in".
- **Glossary**, through `agnes-domain-language`:
  - add **Memory Scope**, with spec §16's definition and _Avoid_ list, adjusted to what exists now: "Who a memory item is kept for and delivered to: everyone, a group, and, once personal and agent memory move into the same store, one person or an agent";
  - in the Memory Item entry, "with an audience" becomes "with a Memory Scope".

- [ ] **Step 5: Regenerate the snapshot and the types**

Run: `make update-openapi-snapshot`, then `pnpm --dir web check` and `.venv/bin/pytest tests/test_openapi_snapshot.py tests/test_api_docs_coverage.py -q`.
Expected: PASS, with `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` changed in the same diff.

- [ ] **Step 6: Run the API tests**

Run: `.venv/bin/pytest tests/db_pg/test_memory_review_api_pg.py tests/db_pg/test_memory_received_api_pg.py tests/test_cli_memory_review.py -q` and `pnpm --dir web test -- improvement memory`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add app/api/ web/ cli/commands/memory_admin.py docs/ app/user_docs/corporate-memory.md GLOSSARY.md tests/
git commit -m "feat(memory): the API, page, CLI and docs name the Memory Scope; audience stays for one release"
```

### Task 5: Every memory read takes a reader

**Files:**
- Modify: `src/repositories/memory_items_pg.py`, `improvement_proposals_pg.py`, `memory_signals_pg.py`, `memory_checks_pg.py`, `memory_item_usage_pg.py`, `memory_open_questions_pg.py` (read signatures and their `where` clauses)
- Modify: every caller listed in the table in Step 3
- Test: `tests/test_memory_reader_guard.py` (new; one whole-surface guard)

**Interfaces:**
- Consumes: Task 1's readers and clauses.
- Produces: the read signatures below, each with a required keyword-only `reader: MemoryReader`.

- [ ] **Step 1: Write the failing guard** (exception 5: a whole-surface guard that replaces one test per method)

`tests/test_memory_reader_guard.py`:

```python
from __future__ import annotations

import inspect

from src.corporate_memory.scope import MemoryReader
from src.repositories.improvement_proposals_pg import ImprovementProposalsPgRepository
from src.repositories.memory_checks_pg import MemoryChecksPgRepository
from src.repositories.memory_item_usage_pg import MemoryItemUsagePgRepository
from src.repositories.memory_items_pg import MemoryItemsPgRepository
from src.repositories.memory_open_questions_pg import MemoryOpenQuestionsPgRepository
from src.repositories.memory_signals_pg import MemorySignalsPgRepository

REPOSITORIES = (
    MemoryItemsPgRepository,
    ImprovementProposalsPgRepository,
    MemorySignalsPgRepository,
    MemoryChecksPgRepository,
    MemoryItemUsagePgRepository,
    MemoryOpenQuestionsPgRepository,
)

WRITES = {
    "transaction", "create_item", "add_revision", "retire", "dismiss", "restore",
    "create", "add_evidence", "withdraw_evidence_rows", "restore_evidence", "delete_evidence_for_threads",
    "mark_decided", "requeue_for_evaluation", "record", "replace_for_conversation", "record_incomplete",
    "record_direct", "record_direct_capped", "upsert_external", "suggest_note", "mark_consumed", "defer",
    "mark_direct_consumed", "release_direct", "delete_threads", "mark_personal_routed",
    "record_personal_decline", "personal_routing_lock", "decide", "delete",
}


def _public_methods(cls):
    return {
        name: member
        for name, member in inspect.getmembers(cls, predicate=inspect.isfunction)
        if not name.startswith("_") and member.__qualname__.split(".")[0] == cls.__name__
    }


def test_every_memory_read_takes_a_reader_and_every_method_is_classified():
    missing, unknown = [], []
    for cls in REPOSITORIES:
        for name, method in _public_methods(cls).items():
            if name in WRITES:
                continue
            parameter = inspect.signature(method).parameters.get("reader")
            if parameter is None or parameter.kind is not inspect.Parameter.KEYWORD_ONLY or parameter.default is not inspect.Parameter.empty:
                missing.append(f"{cls.__name__}.{name}")
            elif parameter.annotation not in (MemoryReader, "MemoryReader"):
                unknown.append(f"{cls.__name__}.{name}")
    assert not missing, f"a memory read without a required keyword-only reader: {missing}; add one, or list a write in WRITES"
    assert not unknown, f"reader is not annotated MemoryReader: {unknown}"
```

The signature guard proves every read *asks* for a reader, not that its SQL *uses* one. Task 6 adds the behavioural half: a sweep that calls every classified read with `MemoryReader.organisation()` against seeded personal and agent rows.

Start `WRITES` from the methods the repositories actually define. Run the guard once, read every name it reports, and move a reported method into `WRITES` only if it writes. If it reads, it gets a reader. The PR lists what `WRITES` holds.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_memory_reader_guard.py -q`
Expected: FAIL, listing every read method (about 40).

- [ ] **Step 3: Add the readers**

For each read method, add `*, reader: MemoryReader` (merge with an existing keyword-only list) and AND the matching clause into its `where`:
- **items:** `reader.item_clause(items)` on current-state reads;
- **revisions:** `reader.revision_clause(revisions)` on `list_revisions`, which gives per-revision visibility;
- **proposals:** `reader.proposal_clause(proposals)`;
- **signals:** `reader.signal_clause(signals)`, which replaces M9's and M9a's literal origin exclusions (`ROUTED_ORIGINS`, imported from `src/repositories/memory_signals_pg.py`);
- **evidence, checks, usage:** join or subquery their proposal or item and apply that table's clause;
- **open questions:** add `AND origin NOT IN ('personal_capture', 'personal_decline', 'agent_capture', 'agent_decline')` to `_SIGNALS`, by `reader.signal_clause` when you convert the raw SQL to a SQLAlchemy select. Otherwise pass the reader and add the literal clause only for `MemoryReader.organisation()`, refusing any other reader.

Aggregates that take ids (`support_counts`, `conversation_counts`, `recent_use_counts`, `existing_ids`, `domain_ids_for`) still take a reader, and filter the ids they are given through it. M9's personal-signal methods (`personal_signals_for_conversation`, `unconsumed_personal_signals`, `personal_declined`) take `reader` too, and refuse anything but `MemoryReader(..., personal_signals_of=owner)` for that owner. M9's router builds that reader.

The callers, and the reader each passes:

| Caller | Reader |
|---|---|
| `improvement_agent.py` (all reads), `retrieval.load_candidates`, `external_kb.py`, `withdrawal.py`, `retarget.py`, `review.py`, `check_runner.py`, `checks.py`, `check_sessions.py`, `open_questions.py`, `domain_items.py`, `item_reports.py`, `curation.py`, M6 PR 4's `recheck_runner.py`, `impact.py`, `loop_health.py` | `MemoryReader.organisation()` |
| `app/api/memory_review.py`, `memory_signals.py`, `memory_open_questions.py`, `memory.py` (`/admin/detection-runs`, `/pipeline`, `/impact`), `memory_domains.py`, `resource_types.py:504-510`, `services/data_packages_overview.py:161`, `app/web/spa.py:487-508` | `MemoryReader.organisation()` (admin and curator surfaces; domain filtering stays where it is) |
| `delivery.py`, `search.py`, `app/api/memory_received.py`, `memory.py` (`/bundle`, `/domains`), `knowledge_search.py`, `sync.py:2813-2825`, `stack_views.py:303-417`, `library_model.py:2254`, `services/agent_ingredients.py:148`, `app/web/router.py:4602` | the `DeliveryAudience.reader` from `audience_for`, or `MemoryReader.organisation()` where today's code passes `None` for an admin |
| `src/corporate_memory/personal_capture.py` (M9) | `MemoryReader(everyone=False, personal_signals_of=owner)` |
| `src/corporate_memory/agent_capture.py` (M9a) | `MemoryReader.agent_router(agent_id)` |
| `scripts/bench_memory/corpus_run.py`, `cbb_agnes.py`, `scripts/memory_proposal_probe.py` | `MemoryReader.organisation()` |

Find any caller the table misses with `git grep -nE "(memory_items|improvement_proposals|memory_signals|memory_checks|memory_item_usage|memory_open_questions)_repo\(\)\." -- src app services scripts cli`. Every hit passes a reader or calls a write.

- [ ] **Step 4: Run the guard and the memory suites**

Run: `.venv/bin/pytest tests/test_memory_reader_guard.py tests/corporate_memory/ tests/db_pg/ -q -m "pg or not pg" -k "memory or improvement or signal or check or proposal"`
Expected: PASS. Fix test call sites that call repository reads directly by passing `reader=MemoryReader.organisation()`; the use case holds.

- [ ] **Step 5: Commit**

```bash
git add src/ app/ services/ scripts/ tests/
git commit -m "feat(memory): every memory read takes a MemoryReader"
```

### Task 6: The isolation sweep

**Files:**
- Create: `tests/db_pg/test_memory_isolation_sweep_pg.py`

- [ ] **Step 1: Write the sweep** (exceptions 2 and 5: a security property, over the whole route surface)

```python
from __future__ import annotations

import re

import pytest
from fastapi.routing import APIRoute

pytestmark = pytest.mark.pg

SECRET = "zz-private-marker-7f3a"

PREFIXES = ("/api/memory", "/api/knowledge/search", "/api/sync", "/api/v1/agents/{agent_id}/memories")

EXEMPT = {
    "PATCH /api/memory/proposals/{proposal_id}": "a write; the sweep reads",
}


def _routes(app):
    return sorted(
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and route.path.startswith(PREFIXES)
        for method in route.methods & {"GET"}
    )


def test_no_memory_route_returns_a_personal_or_agent_scoped_row_to_anyone(isolation_world):
    client, seeded = isolation_world.client, isolation_world.ids
    reached = []
    for method, path in _routes(client.app):
        key = f"{method} {path}"
        if key in EXEMPT:
            continue
        url = re.sub(r"\{(\w+)\}", lambda m: seeded.get(m.group(1), "missing"), path)
        for headers in (isolation_world.admin, isolation_world.analyst):
            params = {"q": SECRET} if "search" in path else {}
            response = client.request(method, url, headers=headers, params=params)
            assert SECRET not in response.text, f"{key} returned a personal or agent row"
            reached.append(key)
    assert reached, "the sweep reached no route"
```

The fixture, in the same file. It builds on `tests/db_pg/_parity_sweep_util.py::build_seeded_client`, which seeds `admin1` and `analyst1` on Postgres and returns the client and the admin token:

```python
@pytest.fixture
def isolation_world(tmp_path, monkeypatch, pg_engine):
    from types import SimpleNamespace

    from app.auth.jwt import create_access_token
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import (
        agents_repo,
        improvement_proposals_repo,
        memory_items_repo,
        memory_signals_repo,
        user_groups_repo,
    )
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    agent = agents_repo().get_or_create_default("analyst1")
    closed = user_groups_repo().create("Closed group")
    statement = f"The analyst keeps {SECRET} private."
    items = memory_items_repo()
    for item_id, scope in (
        ("mi_personal", "user:analyst1"),
        ("mi_agent", f"agent:{agent['id']}/user:analyst1"),
        ("mi_closed", f"group:{closed['id']}"),
    ):
        items.create_item(
            item_id=item_id, title="t", statement=statement, entities=[], scope=scope,
            domain_ids=[], provenance="proposal", proposal_id=None, created_by="admin1",
        )
    proposal = improvement_proposals_repo().create(
        target_kind="memory", action="create", subject="s",
        payload={"statement": statement, "scope": "user:analyst1", "domain_ids": []}, created_by="admin1",
    )
    memory_signals_repo().replace_for_conversation(
        source="chat", thread_id="t-secret", conversation_end=None, prompt_version=4,
        rows=[{
            "signal_ordinal": 0, "user_id": "analyst1", "owner_user_id": "analyst1",
            "signal_kind": "user_stated_self", "subject": "s", "statement": statement,
            "evidence_quote": "kept private", "evidence_turn_ids": [0], "audience_hint": "personal",
            "entities": [], "pii_findings": [], "model": "m",
        }],
    )
    return SimpleNamespace(
        client=client,
        admin={"Authorization": f"Bearer {admin_token}"},
        analyst={"Authorization": f"Bearer {create_access_token('analyst1', 'analyst@test.com')}"},
        ids={"item_id": "mi_personal", "proposal_id": proposal["id"], "agent_id": agent["id"]},
    )
```

`create_item` must accept a non-organisational scope at the repository level: only `review._validate` refuses one. That is what lets the sweep seed rows no writer creates in M10. Check `improvement_proposals_repo().create`'s and `user_groups_repo().create`'s signatures, and the users' email addresses, against `build_seeded_client` and the repository before you rely on them.

What the fixture seeds, directly through the repositories:
- an item with scope `user:<analyst id>`, another with `agent:<an agent id>/user:<analyst id>`, and a group item for a group neither user is in, each with a statement containing `SECRET`;
- a proposal with `payload.scope = "user:<analyst id>"` and the same statement;
- a personal signal (M9's `owner_user_id`) with the same statement.

`ids` maps every path parameter the memory routes use (`item_id`, `proposal_id`, `check_id`, `question_id`, `agent_id`, `slug`, …) to the seeded row's id. A route whose parameter the fixture cannot fill goes into `EXEMPT` with a reason, and the PR lists the entries. The analyst is a member of no seeded group and is the personal rows' owner. Even the owner must not get them back through an organisation route in M10, because no route serves personal rows until M11.

- [ ] **Step 2: The repository half of the sweep**

In the same file, add a second test over the repositories rather than the routes. For every public read method that Task 5's guard classifies as a read, call it with `reader=MemoryReader.organisation()` and the seeded ids, and assert `SECRET` is absent from `repr(result)`.

The arguments come from a table, `READ_CALLS = {"MemoryItemsPgRepository.get": {"item_id": "mi_personal"}, ...}`, with one entry per read method. The test fails on:
- a read the table does not list, so a new read cannot be added unswept;
- a table entry that names no method, so the table cannot go stale.

A read whose arguments cannot be built from seeded rows goes into an `EXEMPT_READS` dict with a reason, which the PR lists. This is what turns "every read takes a reader" into "every read filters by it".

- [ ] **Step 3: Run it**

Run: `.venv/bin/pytest tests/db_pg/test_memory_isolation_sweep_pg.py -q -m pg`
Expected: PASS. A failure names the route that leaked; fix the route's read, never the sweep.

- [ ] **Step 4: Commit**

```bash
git add tests/db_pg/test_memory_isolation_sweep_pg.py
git commit -m "test(memory): no memory route returns a personal or agent scoped row"
```

### Task 7: CHANGELOG and verification

**Files:**
- Create: `changelog.d/memory-scope.md`

- [ ] **Step 1: The fragment**

```markdown
### Changed
- **Memory items and proposals carry a Memory Scope.** The field `audience` is renamed `scope`
  (`all` or `group:<group id>` today); `audience` is still accepted and returned, with the same value,
  for one more release. A group scope is now matched by the group's id, so an item approved for a
  group from the improvement page reaches its members, and keeps reaching them after the group is
  renamed. Existing `group:<name>` values are rewritten to ids.
```

- [ ] **Step 2: The lanes and the cheap guards**

```bash
source .venv/bin/activate
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_openapi_snapshot.py tests/test_api_docs_coverage.py -q
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
pnpm --dir web check
```

Expected: all clean. If the impacted lane refuses because the diff touches a merge magnet, run the memory suites by path, as in Task 5 Step 4.

- [ ] **Step 3: The company-brain benchmark slice (gated)**

The rebuild spec's criterion 12 requires every delivery change to run the CBB regression slice and score no lower. **Gated on Jordan Burger approving the spend and a working bench key.** Without both, record the deferral and keep the PR in draft: a delivery change does not merge unmeasured.

- [ ] **Step 4: Commit, push, open the PR**

```bash
git add changelog.d/memory-scope.md
git commit -m "docs(memory): changelog for the Memory Scope"
git push -u origin HEAD
```

Open the PR with "Refs #3258", "Refs #3113" and "Refs TEAG-293". The body lists:
- each test's exception (Task 1: 2 and 3; Task 2: 3; Task 3: 1; Task 4: basic coverage; Task 5: 5; Task 6: 2 and 5);
- the `WRITES` classification;
- the sweep's `EXEMPT` entries;
- any unparseable stored scope the migration found;
- the kept `audience_not_checkable` value;
- the CBB result or its deferral.

Arm the CI monitor; arm auto-merge only after the CBB slice is in.

## Self-review

- **Spec coverage.**
  - §3 grammar and per-revision visibility: Tasks 1, 2 and 5 (`revision_clause` on `list_revisions`).
  - §4.1 `memory_item_revisions.scope`, the item scope columns and `payload.scope`: Task 2. The columns are four, not three: `scope_group_id` joins them so a group filter never parses the scope string; amend §4.1 in this PR.
  - §7.1 `MemoryReader` and "no unscoped list method": Task 5's guard.
  - §7.4 the whole-surface sweep: Task 6.
  - §11 API, CLI and web naming: Task 4.
  - §16 Memory Scope into `GLOSSARY.md`: Task 4.
  - §14's M10 row ("no personal rows yet"): no writer creates a personal or agent scope; `review._validate` refuses one.
- **Not in M10:** owner readers and owner review (M11), personal delivery (M12), `rescope` (M13).
- **Type consistency.**
  - `Scope.parse`, `Scope.columns()`, `MemoryReader.organisation()` and `.member()` are defined in Task 1, used in Tasks 2, 3 and 5.
  - `DeliveryAudience(reader, domain_ids, restricted, dismissed)` is defined in Task 3, used by Task 5's delivery callers.
  - `list_active_for_delivery(*, reader)` is defined in Task 3; Task 5 makes every other read match it.
