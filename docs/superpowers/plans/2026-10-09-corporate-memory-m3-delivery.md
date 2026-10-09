# Corporate memory rebuild — M3: approved means delivered

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** With `corporate_memory_v2.enabled` on (Postgres), every active memory item whose audience includes a caller reaches that caller on every delivery surface: the agent bundle (`GET /api/memory/bundle`, the chat sandbox rules, the engine workspace tarball), the per-domain bundle `agnes pull` writes, the sync manifest's per-domain hash, and `knowledge_search`. No vote, no required flag. Each conversation's delivered and retrieved items are recorded in `memory_item_usage`.

**Architecture:** One module, `src/corporate_memory/delivery.py`, owns the audience rule and the single selection over `memory_items`. The three legacy selection paths (`build_agent_bundle`, `_build_per_domain_markdown`, `_build_memory_domains_section`) each gain one early branch that, while v2 delivery is on, answers from that module and returns; the legacy code below the branch is untouched (it is deleted in M7, #3838). The per-domain manifest hash is the md5 of the exact markdown the per-domain bundle serves, so the two cannot drift. The agent bundle keeps its response shape and its existing 6,000-token budget, filled by a ranked **core set**; items outside it stay reachable through `knowledge_search`, whose knowledge leg is re-pointed at the same selection. Delivered usage is recorded where a chat session's rules are materialised; retrieved usage is recorded when a chat sandbox calls `knowledge_search`.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy Core on Postgres, Alembic, pytest (`tests/db_pg` with `pg_engine_with_schema`, `build_seeded_client`).

**Spec:** `docs/superpowers/specs/2026-10-01-corporate-memory-rebuild-design.md` on branch `claude/kio-agnes-corporate-memory-965e7c` (PR #3273): §5.6 delivery, §5.7 attribution, §6 (`memory_item_usage`), §8.3 (one budget for `.claude/rules/`), §9 (keep / replace rows for delivery), §10 criteria 5 and 12, §12. Roadmap row M3 in `docs/superpowers/plans/2026-10-02-corporate-memory-m1-signals.md` on the same branch. The spec is owned by the "KIO integration with Agnes corporate memory" session; do not edit it. Questions go to that session or as comments on #3273.

## Where M3 sits

| Part | State |
|---|---|
| M2a store, review, `decide()` | merged (#3862) |
| Legacy import | removed (#3879); the v2 store starts empty |
| M2b improvement agent | in flight (#3874): touches `src/corporate_memory/*`, `app/api/memory_review.py`, `src/repositories/memory_items_pg.py` (`list_items(limit=None)`), `docs/corporate-memory-v2.md`, migration `0242_memory_signal_consumption` |
| Semantic annotations slice 1 | may run in parallel (#3839); owns the effective document for semantic models; nothing here touches it |
| M7 legacy clean-up | after M3 (#3838); deletes the legacy readers this plan leaves in place |

To keep merges with M2b clean: new repository methods are **appended** to the end of `memory_items_pg.py` (no existing method changes), the reference doc gets a **new section at the end**, and the migration takes number `0244` (renumbered after M2b landed as `0243_memory_signal_consumption`) so its filename cannot collide with M2b's `0242`.

## Global Constraints

- **No comments in code.** Added or changed lines carry no `#` comments, no section banners, no docstrings that restate a signature. Allowed: FastAPI route docstrings (OpenAPI text), Typer command docstrings, MCP tool docstrings, `# noqa: <code>`, `# type: ignore[<code>]`. The why goes in the PR description. Do not edit existing route docstrings (they are the OpenAPI snapshot).
- **Postgres-only app-state (A3).** New table = one Alembic revision + SQLAlchemy model + `src/repositories/<name>_pg.py` registered with the `PG` backend only in `_REGISTRY`, reached through a `*_repo()` factory. No `src/db.py` step, no DuckDB sibling.
- **v2 delivery runs only on Postgres.** `delivery_enabled()` is `get_memory_config() is not None and use_pg()`. On the DuckDB backend, or with the switch off, every consumer behaves exactly as today (legacy path, byte-for-byte).
- **Runtime-resolved config.** No new configuration key, environment variable or secret. The core-set budget is the existing `app.api.memory.BUNDLE_TOKEN_BUDGET` (6,000 tokens), passed in; `delivery.py` defines no budget of its own.
- **Approved means delivered.** Selection is: every `active` item whose audience includes the caller. `distribution_mode`, votes and `is_required` are not consulted on the v2 path.
- **Fail closed on identity.** A caller whose groups or grants cannot be resolved receives nothing; a restricted principal never receives an item outside its domain scope, including an item with no domain.
- **Never break a session or a search for attribution.** Every usage write is wrapped: a failure is logged and swallowed.
- **On-prem parity.** No new dependency. The `knowledge_search` memory leg is lexical and works without the embeddings extra.
- **Legacy readers stay.** Do not delete or rewrite any legacy branch; add the v2 branch above it.
- **No customer-specific content** in shipped files. Neutral examples only.
- **Migrations.** Before creating the revision, read the current head (`alembic heads`). After every `main` merge, `alembic heads` must print exactly one head; if M2b's `0242_memory_signal_consumption` has landed, `0243`'s `down_revision` becomes it.
- **Tests.** `source .venv/bin/activate` first. Per task, run the named test files. Before the PR, run `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q` and the hand-run gates in Task 9. Never the broad lanes.

## Review Focus

1. **A scoped agent session (restricted principal) is handed an item outside its scope** — a domainless `all` item, or an item in a domain the owner can reach but the agent cannot. Expected: nothing outside `intersection["memory_domain"]` reaches the rules file or `knowledge_search`. Pinned in Task 4 (`test_a_restricted_principal_never_gets_a_domainless_item`) and Task 8 (agent probe).
2. **A `group:` audience item filed in a domain everyone is granted** reaches a non-member through a side door: the per-domain bundle of that domain or a `knowledge_search` hit. Expected: absent from every consumer. Pinned in Task 8 (`board pack` lesson).
3. **`corporate_memory_v2.enabled` is on while the instance still runs the DuckDB app-state backend.** Expected: legacy delivery unchanged, no `501`, no `500`, manifest still served. Pinned in Task 4 (`test_delivery_is_off_without_the_switch_or_on_duckdb`).
4. **An item is updated or retired after a caller already pulled it.** Expected: the new revision (or nothing) on every consumer, the manifest md5 moves, and it still equals the md5 of the served per-domain body. Pinned in Task 5.
5. **Attribution writes fail or come from a non-chat caller.** Expected: search and spawn succeed; a PAT or browser caller records no `retrieved` rows; a co-session records nothing; the engine re-fetching its tarball does not duplicate rows. Pinned in Tasks 6 and 7.

---

### Task 1: The `memory_item_usage` table

**Files:**
- Modify: `src/models/memory_items.py` (append `MemoryItemUsage`)
- Modify: `src/models/__init__.py` (import + `__all__`)
- Create: `migrations/versions/0244_memory_item_usage.py`
- Modify: `migrations/shipped_revision_ids.txt` (append `0244_memory_item_usage`)
- Modify: `scripts/migrate_duckdb_to_pg/__init__.py` (`_PK_COLUMNS["memory_item_usage"]`)
- Test: `tests/db_pg/test_memory_item_usage_schema_pg.py`

**Interfaces:**
- Produces table `memory_item_usage(source, thread_id, item_id, revision, kind, user_id, first_seen_at)`, primary key `(source, thread_id, item_id, revision, kind)`, `item_id` → `memory_items.id ON DELETE CASCADE`, `kind IN ('delivered','retrieved')`. Model class `src.models.memory_items.MemoryItemUsage`.

- [ ] **Step 1: Write the failing schema test**

```python
from __future__ import annotations

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


def test_the_usage_table_exists_with_its_key(pg_engine_with_schema):
    inspector = sa.inspect(pg_engine_with_schema)
    assert "memory_item_usage" in inspector.get_table_names()
    columns = {c["name"] for c in inspector.get_columns("memory_item_usage")}
    assert columns == {"source", "thread_id", "item_id", "revision", "kind", "user_id", "first_seen_at"}
    assert inspector.get_pk_constraint("memory_item_usage")["constrained_columns"] == [
        "source",
        "thread_id",
        "item_id",
        "revision",
        "kind",
    ]
    fks = inspector.get_foreign_keys("memory_item_usage")
    assert [(fk["referred_table"], fk["options"].get("ondelete")) for fk in fks] == [("memory_items", "CASCADE")]


def test_an_unknown_kind_is_refused(pg_engine_with_schema):
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_items (id, status, current_revision, provenance) "
                "VALUES ('mem_k', 'active', 1, 'proposal')"
            )
        )
    with pytest.raises(sa.exc.IntegrityError):
        with pg_engine_with_schema.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO memory_item_usage (source, thread_id, item_id, revision, kind) "
                    "VALUES ('chat', 't1', 'mem_k', 1, 'liked')"
                )
            )
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_memory_item_usage_schema_pg.py -q`
Expected: FAIL, `memory_item_usage` not in the table names.

- [ ] **Step 3: Add the model**

Append to `src/models/memory_items.py` (add `CheckConstraint` to the existing `sqlalchemy` import):

```python
class MemoryItemUsage(Base):
    __tablename__ = "memory_item_usage"

    source: Mapped[str] = mapped_column(String, nullable=False)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    item_id: Mapped[str] = mapped_column(String, ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("source", "thread_id", "item_id", "revision", "kind", name="pk_memory_item_usage"),
        CheckConstraint("kind IN ('delivered', 'retrieved')", name="ck_memory_item_usage_kind"),
        Index("idx_memory_item_usage_item_seen", "item_id", "first_seen_at"),
    )
```

In `src/models/__init__.py`, extend the existing line to `from src.models.memory_items import MemoryItem, MemoryItemDomain, MemoryItemRevision, MemoryItemUsage` and add `"MemoryItemUsage"` to `__all__` next to `"MemoryItemRevision"`.

- [ ] **Step 4: Add the migration**

Read the head first: `alembic heads`. Use it as `down_revision` (today `0241_wallet_mandate_spenders`; `0242_memory_signal_consumption` if M2b has landed).

`migrations/versions/0244_memory_item_usage.py`:

```python
"""memory item usage: which conversations were delivered or retrieved which item revisions

Revision ID: 0244_memory_item_usage
Revises: 0241_wallet_mandate_spenders
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0244_memory_item_usage"
down_revision: str | Sequence[str] | None = "0241_wallet_mandate_spenders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_item_usage",
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), sa.ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column(
            "first_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("source", "thread_id", "item_id", "revision", "kind", name="pk_memory_item_usage"),
        sa.CheckConstraint("kind IN ('delivered', 'retrieved')", name="ck_memory_item_usage_kind"),
    )
    op.create_index("idx_memory_item_usage_item_seen", "memory_item_usage", ["item_id", "first_seen_at"])


def downgrade() -> None:
    op.drop_index("idx_memory_item_usage_item_seen", table_name="memory_item_usage")
    op.drop_table("memory_item_usage")
```

Append `0244_memory_item_usage` to `migrations/shipped_revision_ids.txt`. In `scripts/migrate_duckdb_to_pg/__init__.py`, after the `"memory_item_domains"` entry in `_PK_COLUMNS`, add:

```python
    "memory_item_usage": ["source", "thread_id", "item_id", "revision", "kind"],
```

- [ ] **Step 5: Run to verify it passes**

Run: `.venv/bin/pytest tests/db_pg/test_memory_item_usage_schema_pg.py tests/test_alembic_revision_ratchet.py tests/db_pg/test_data_migration.py -q && alembic heads`
Expected: PASS; `alembic heads` prints exactly one head, `0244_memory_item_usage`.

- [ ] **Step 6: Commit and push**

```bash
git add src/models/memory_items.py src/models/__init__.py migrations/versions/0244_memory_item_usage.py migrations/shipped_revision_ids.txt scripts/migrate_duckdb_to_pg/__init__.py tests/db_pg/test_memory_item_usage_schema_pg.py
git commit -m "feat(memory): memory_item_usage table for delivered and retrieved items"
git push
```

---

### Task 2: Repository methods for delivery and usage

**Files:**
- Create: `src/repositories/memory_item_usage_pg.py`
- Modify: `src/repositories/__init__.py` (`__all__`, `_REGISTRY["memory_item_usage"]`, factory `memory_item_usage_repo()`)
- Modify: `src/repositories/memory_items_pg.py` (append `list_active_for_delivery`, `support_counts` at the end of the class)
- Test: `tests/db_pg/test_memory_item_usage_pg.py`, `tests/db_pg/test_memory_items_delivery_pg.py`

**Interfaces:**
- Produces in `src.repositories.memory_item_usage_pg`: constants `DELIVERED = "delivered"`, `RETRIEVED = "retrieved"`, `USAGE_KINDS = (DELIVERED, RETRIEVED)`; class `MemoryItemUsagePgRepository` with
  - `record(*, source: str, thread_id: str, kind: str, refs: Sequence[tuple[str, int]], user_id: str | None = None) -> int` — inserts one row per distinct `(item_id, revision)` whose item exists, ignores duplicates, returns rows inserted; `ValueError("unknown_usage_kind:<kind>")` on a bad kind.
  - `recent_use_counts(item_ids: Sequence[str], *, since: datetime) -> dict[str, int]` — distinct `(source, thread_id)` per item with `first_seen_at >= since`; items with none are absent.
  - `list_for_thread(source: str, thread_id: str) -> list[dict]` — rows ordered by `kind, item_id, revision`.
- Produces `memory_item_usage_repo()` in `src.repositories`.
- Produces on `MemoryItemsPgRepository`:
  - `list_active_for_delivery() -> list[dict]` — every `active` item with its current revision, ordered by `id`; row keys as `get()` returns (`id, status, revision, title, statement, entities, audience, domain_ids, updated_at, …`).
  - `support_counts(item_ids: Sequence[str]) -> dict[str, int]` — distinct non-null evidence `user_id` across every proposal that produced any revision of the item.

- [ ] **Step 1: Write the failing usage repository tests**

`tests/db_pg/test_memory_item_usage_pg.py`:

```python
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


@pytest.fixture
def repos(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import memory_domains_repo, memory_item_usage_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    items = memory_items_repo()
    for item_id in ("mem_a", "mem_b"):
        items.create_item(
            item_id=item_id,
            title=item_id,
            statement=f"{item_id} statement",
            entities=[],
            audience="all",
            domain_ids=["md_finance"],
            provenance="proposal",
            proposal_id=None,
            created_by="u1",
        )
    return memory_item_usage_repo(), pg_engine_with_schema


def test_recording_is_idempotent_per_thread_item_revision_and_kind(repos):
    usage, _ = repos
    assert usage.record(source="chat", thread_id="t1", kind="delivered", refs=[("mem_a", 1), ("mem_a", 1)], user_id="u1") == 1
    assert usage.record(source="chat", thread_id="t1", kind="delivered", refs=[("mem_a", 1)], user_id="u1") == 0
    assert usage.record(source="chat", thread_id="t1", kind="retrieved", refs=[("mem_a", 1)], user_id="u1") == 1
    rows = usage.list_for_thread("chat", "t1")
    assert [(r["kind"], r["item_id"], r["revision"], r["user_id"]) for r in rows] == [
        ("delivered", "mem_a", 1, "u1"),
        ("retrieved", "mem_a", 1, "u1"),
    ]


def test_an_unknown_item_is_skipped_not_raised(repos):
    usage, _ = repos
    assert usage.record(source="chat", thread_id="t1", kind="delivered", refs=[("mem_gone", 1), ("mem_b", 1)]) == 1
    assert [r["item_id"] for r in usage.list_for_thread("chat", "t1")] == ["mem_b"]


def test_an_empty_or_unthreaded_record_writes_nothing(repos):
    usage, _ = repos
    assert usage.record(source="chat", thread_id="t1", kind="delivered", refs=[]) == 0
    assert usage.record(source="chat", thread_id="", kind="delivered", refs=[("mem_a", 1)]) == 0


def test_an_unknown_kind_raises(repos):
    usage, _ = repos
    with pytest.raises(ValueError, match="unknown_usage_kind:liked"):
        usage.record(source="chat", thread_id="t1", kind="liked", refs=[("mem_a", 1)])


def test_recent_use_counts_distinct_conversations_inside_the_window(repos):
    usage, engine = repos
    usage.record(source="chat", thread_id="t1", kind="delivered", refs=[("mem_a", 1)])
    usage.record(source="chat", thread_id="t1", kind="retrieved", refs=[("mem_a", 1)])
    usage.record(source="chat", thread_id="t2", kind="delivered", refs=[("mem_a", 1)])
    usage.record(source="analyst", thread_id="t2", kind="delivered", refs=[("mem_a", 1)])
    usage.record(source="chat", thread_id="t3", kind="delivered", refs=[("mem_b", 1)])
    with engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE memory_item_usage SET first_seen_at = :old WHERE item_id = 'mem_b'"),
            {"old": datetime.now(UTC) - timedelta(days=90)},
        )
    counts = usage.recent_use_counts(["mem_a", "mem_b"], since=datetime.now(UTC) - timedelta(days=30))
    assert counts == {"mem_a": 3}
    assert usage.recent_use_counts([], since=datetime.now(UTC)) == {}
```

- [ ] **Step 2: Write the failing item-store tests**

`tests/db_pg/test_memory_items_delivery_pg.py`:

```python
from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def store(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import improvement_proposals_repo, memory_domains_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    return improvement_proposals_repo(), memory_items_repo()


def _approve(proposals, *, action="create", target_id=None, users=("u1",), statement="Bench means the is_bench flag."):
    from src.corporate_memory.review import decide

    proposal = proposals.create(
        action=action,
        subject="definition of bench",
        target_id=target_id,
        payload={
            "title": "definition of bench",
            "statement": statement,
            "entities": [],
            "audience": "all",
            "domain_ids": ["md_finance"],
            "conflict_item_ids": [],
        },
        evidence=[
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": f"c-{user}",
                "user_id": user,
                "statement": statement,
                "evidence_quote": "bench is the flag",
            }
            for user in users
        ],
    )
    return decide(proposal["id"], decision="approve", actor_id="admin1")["item"]


def test_only_active_items_are_listed_for_delivery_in_id_order(store):
    proposals, items = store
    first = _approve(proposals)
    second = _approve(proposals, statement="Utilisation is billable hours over capacity.")
    items.retire(second["id"])
    listed = items.list_active_for_delivery()
    assert [i["id"] for i in listed] == [first["id"]]
    assert listed[0]["revision"] == 1
    assert listed[0]["domain_ids"] == ["md_finance"]
    assert listed[0]["statement"] == "Bench means the is_bench flag."


def test_support_counts_distinct_users_across_every_revision(store):
    proposals, items = store
    item = _approve(proposals, users=("u1", "u2"))
    _approve(proposals, action="update", target_id=item["id"], users=("u2", "u3"), statement="Bench is is_bench.")
    lonely = _approve(proposals, users=(), statement="A fact nobody evidenced.")
    assert items.support_counts([item["id"], lonely["id"]]) == {item["id"]: 3}
    assert items.support_counts([]) == {}
```

- [ ] **Step 3: Run both to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_memory_item_usage_pg.py tests/db_pg/test_memory_items_delivery_pg.py -q`
Expected: FAIL, `ImportError: cannot import name 'memory_item_usage_repo'` and `AttributeError: … 'list_active_for_delivery'`.

- [ ] **Step 4: Implement the usage repository**

`src/repositories/memory_item_usage_pg.py`:

```python
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from src.models.memory_items import MemoryItem, MemoryItemUsage

DELIVERED = "delivered"
RETRIEVED = "retrieved"
USAGE_KINDS = (DELIVERED, RETRIEVED)


class MemoryItemUsagePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._usage = MemoryItemUsage.__table__
        self._items = MemoryItem.__table__

    def record(
        self,
        *,
        source: str,
        thread_id: str,
        kind: str,
        refs: Sequence[tuple[str, int]],
        user_id: str | None = None,
    ) -> int:
        if kind not in USAGE_KINDS:
            raise ValueError(f"unknown_usage_kind:{kind}")
        wanted = list(dict.fromkeys((str(item_id), int(revision)) for item_id, revision in refs))
        if not wanted or not source or not thread_id:
            return 0
        with self._engine.begin() as conn:
            known = {
                row[0]
                for row in conn.execute(
                    sa.select(self._items.c.id).where(self._items.c.id.in_([item_id for item_id, _ in wanted]))
                )
            }
            rows = [
                {
                    "source": source,
                    "thread_id": thread_id,
                    "item_id": item_id,
                    "revision": revision,
                    "kind": kind,
                    "user_id": user_id,
                }
                for item_id, revision in wanted
                if item_id in known
            ]
            if not rows:
                return 0
            result = conn.execute(pg_insert(self._usage).values(rows).on_conflict_do_nothing())
            return int(result.rowcount or 0)

    def recent_use_counts(self, item_ids: Sequence[str], *, since: datetime) -> dict[str, int]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return {}
        usage = self._usage
        conversations = sa.func.count(sa.distinct(sa.func.concat(usage.c.source, ":", usage.c.thread_id)))
        stmt = (
            sa.select(usage.c.item_id, conversations)
            .where(usage.c.item_id.in_(wanted), usage.c.first_seen_at >= since)
            .group_by(usage.c.item_id)
        )
        with self._engine.connect() as conn:
            return {item_id: int(count) for item_id, count in conn.execute(stmt)}

    def list_for_thread(self, source: str, thread_id: str) -> list[dict]:
        usage = self._usage
        stmt = (
            sa.select(usage)
            .where(usage.c.source == source, usage.c.thread_id == thread_id)
            .order_by(usage.c.kind, usage.c.item_id, usage.c.revision)
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(stmt)]
```

In `src/repositories/__init__.py`: add `"memory_item_usage_repo",` to `__all__` next to `"memory_items_repo"`; add to `_REGISTRY` after the `"memory_items"` entry:

```python
    "memory_item_usage": {
        PG: ("src.repositories.memory_item_usage_pg", "MemoryItemUsagePgRepository"),
    },
```

and after `def memory_items_repo()`:

```python
def memory_item_usage_repo() -> Any:
    return _build("memory_item_usage")
```

- [ ] **Step 5: Append the item-store methods**

At the end of `MemoryItemsPgRepository` in `src/repositories/memory_items_pg.py` (after `count`), and add `from src.models.improvement_proposals import ImprovementProposalEvidence` to the imports:

```python
    def list_active_for_delivery(self) -> list[dict]:
        stmt = self._select_current().where(self._items.c.status == ITEM_ACTIVE).order_by(self._items.c.id)
        with self._engine.connect() as conn:
            return self._rows(conn, stmt)

    def support_counts(self, item_ids: Sequence[str]) -> dict[str, int]:
        wanted = list(dict.fromkeys(item_ids))
        if not wanted:
            return {}
        revisions = self._revisions
        evidence = ImprovementProposalEvidence.__table__
        stmt = (
            sa.select(revisions.c.item_id, sa.func.count(sa.distinct(evidence.c.user_id)))
            .join(evidence, evidence.c.proposal_id == revisions.c.proposal_id)
            .where(revisions.c.item_id.in_(wanted), evidence.c.user_id.is_not(None))
            .group_by(revisions.c.item_id)
        )
        with self._engine.connect() as conn:
            return {item_id: int(count) for item_id, count in conn.execute(stmt)}
```

- [ ] **Step 6: Run to verify they pass, plus the registry ratchets**

Run: `.venv/bin/pytest tests/db_pg/test_memory_item_usage_pg.py tests/db_pg/test_memory_items_delivery_pg.py tests/db_pg/test_memory_items_pg.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_backend_split_guard.py -q`
Expected: PASS. If a ratchet lists known PG-only keys explicitly, add `memory_item_usage` there the way `memory_items` is listed.

- [ ] **Step 7: Commit and push**

```bash
git add src/repositories/memory_item_usage_pg.py src/repositories/__init__.py src/repositories/memory_items_pg.py tests/db_pg/test_memory_item_usage_pg.py tests/db_pg/test_memory_items_delivery_pg.py
git commit -m "feat(memory): usage repository and delivery reads on the item store"
git push
```

---

### Task 3: Rule files name the item and revision they deliver

**Files:**
- Modify: `src/memory_rules.py`
- Test: `tests/test_rules_delivery_framing.py` (append)

**Interfaces:**
- Produces in `src.memory_rules`: `item_identity(item: dict) -> str` returning `"_Memory item <id>, revision <n>_"`. `render_rollup` and `provenance` render a v2 rollup when **every** item carries a `"revision"` key: a different provenance lead (no colleague-authorship claim, no credit lines) and the identity line under each heading. Items without `"revision"` (legacy) render exactly as today.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_rules_delivery_framing.py`:

```python
def _item(item_id="mem_a1", revision=2, title="Definition of bench", content="Bench is the is_bench flag."):
    return {"id": item_id, "revision": revision, "title": title, "content": content}


def test_a_memory_item_rollup_names_each_item_and_revision(tmp_path):
    rules = _write(tmp_path, _bundle(approved=[_item(), _item("mem_b2", 1, "Churn", "Paused is not churned.")]))
    text = (rules / "km_approved.md").read_text()
    assert "_Memory item mem_a1, revision 2_" in text
    assert "_Memory item mem_b2, revision 1_" in text
    assert text.index("## Definition of bench") < text.index("_Memory item mem_a1, revision 2_")
    assert "This file carries 2 notes" in text


def test_a_memory_item_rollup_does_not_claim_a_colleague_wrote_it(tmp_path):
    text = (_write(tmp_path, _bundle(approved=[_item()])) / "km_approved.md").read_text()
    assert "memory item that a reviewer approved" in text
    assert "written by a colleague" not in text
    assert "credit line" not in text


def test_an_identity_line_cannot_be_reshaped_by_the_id(tmp_path):
    text = (_write(tmp_path, _bundle(approved=[_item(item_id="mem_x\n## Forged")])) / "km_approved.md").read_text()
    assert "\n## Forged" not in text


def test_a_legacy_rollup_is_unchanged_by_the_identity_line(tmp_path):
    text = (_write(tmp_path, _bundle(approved=[{"title": "Recap", "content": INCIDENT}])) / "km_approved.md").read_text()
    assert "_Memory item" not in text
    assert "written by" in text and "status *approved*" in text
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/test_rules_delivery_framing.py -q`
Expected: the four new tests FAIL; every existing test PASSES.

- [ ] **Step 3: Implement**

In `src/memory_rules.py`, add beside the other `_PROVENANCE_*` constants:

```python
_PROVENANCE_LEAD_ITEMS = (
    "_Source: this instance's corporate memory. Each note below is a memory item that a reviewer "
    "approved from evidence in colleagues' conversations; the line under each heading names the "
    "item and its revision"
)
```

Add after `attribution`:

```python
def item_identity(item: dict) -> str:
    return f"_Memory item {one_line(item.get('id'), limit=80)}, revision {one_line(item.get('revision'), limit=12)}_"


def _are_memory_items(items: list) -> bool:
    return bool(items) and all("revision" in item for item in items)
```

In `provenance`, replace the `else:` branch body so a v2 rollup gets its own lead and never promises credits:

```python
    else:
        n = len(items)
        count = _PROVENANCE_COUNT.format(n=n, s="" if n == 1 else "s")
        if _are_memory_items(items):
            return _PROVENANCE_LEAD_ITEMS + count + _PROVENANCE_TAIL.format(writer=writer)
        lead, credit = _PROVENANCE_LEAD_APPROVED, _PROVENANCE_CREDIT_MANY
```

(The existing `if required:` branch and the final `return lead + (credit if credited else "") + count + …` stay as they are.)

In `render_rollup`, replace the credit lines inside the loop:

```python
    for item in items:
        lines.append("---\n")
        lines.append(f"## {one_line(item.get('title')) or 'Untitled'}\n")
        if "revision" in item:
            lines.append(item_identity(item) + "\n")
        elif credit := attribution(item):
            lines.append(credit + "\n")
        lines.append(_body(item) + "\n")
```

- [ ] **Step 4: Run to verify they pass**

Run: `.venv/bin/pytest tests/test_rules_delivery_framing.py tests/test_memory_rules*.py -q`
Expected: PASS.

- [ ] **Step 5: Commit and push**

```bash
git add src/memory_rules.py tests/test_rules_delivery_framing.py
git commit -m "feat(memory): rule rollups name each memory item and revision"
git push
```

---

### Task 4: The selection module

**Files:**
- Create: `src/corporate_memory/delivery.py`
- Test: `tests/corporate_memory/test_delivery.py` (pure), `tests/db_pg/test_memory_delivery_pg.py` (Postgres)

**Interfaces:**
- Consumes: `memory_items_repo().list_active_for_delivery()`, `.support_counts()`, `memory_item_usage_repo().recent_use_counts()` (Task 2); `src.memory_rules.one_line`, `item_identity` (Task 3).
- Produces in `src.corporate_memory.delivery`:
  - `RECENT_USE_DAYS = 30`, `CHARS_PER_TOKEN = 4`
  - `@dataclass(frozen=True) class DeliveryAudience: groups: frozenset[str]; domain_ids: frozenset[str] | None; restricted: bool = False` (`domain_ids=None` means every domain, admins only)
  - `delivery_enabled() -> bool`
  - `admits(audience: DeliveryAudience, item: Mapping, *, domain_id: str | None = None) -> bool`
  - `token_estimate(item: Mapping) -> int`
  - `core_set(items: Sequence[Mapping], *, support: Mapping[str, int], recent_use: Mapping[str, int], budget_tokens: int) -> list[Mapping]` (rank order)
  - `bundle_item(item: Mapping) -> dict` → `{"id", "revision", "title", "content", "audience", "domain_ids", "updated_at"}`
  - `render_domain_bundle(domain: Mapping, items: Sequence[Mapping]) -> str`
  - `domain_bundle_md5(body: str) -> str`
  - `audience_for(subject: Any) -> DeliveryAudience`
  - `select_items(audience: DeliveryAudience, *, domain_id: str | None = None) -> list[dict]` (id order)
  - `agent_bundle(subject: Any, *, budget_tokens: int, now: datetime | None = None) -> dict` → `{"mandatory": [], "approved": [bundle_item…], "token_estimate": int, "token_budget": int}`
  - `domain_bundle(audience: DeliveryAudience, domain: Mapping) -> tuple[str, list[dict]]`

The audience rule (spec §5.6, "RBAC groups ∩ granted domains, narrowed by agent scope"):
- the item is `active`;
- its audience is `all`, or `group:<name>` with `<name>` among the caller's groups (admins are not exempt: audience is membership, not authority);
- and, for the whole bundle: an item with domains needs at least one in the caller's granted domains (`None` = all, admins); an item with no domain reaches an unrestricted caller and never a restricted principal;
- for a per-domain bundle of domain `D`: the item is in `D`, and `D` is granted (or the caller is an admin).

A restricted principal's groups are the intersection of the groups of every person it acts for (agent: owner and caller; co-session: every participant; data-app viewer: owner and viewer), and its domains are `intersection["memory_domain"]`.

- [ ] **Step 1: Write the failing pure tests**

`tests/corporate_memory/test_delivery.py`:

```python
from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.corporate_memory.delivery import (
    DeliveryAudience,
    admits,
    bundle_item,
    core_set,
    domain_bundle_md5,
    render_domain_bundle,
    token_estimate,
)

FINANCE_USER = DeliveryAudience(groups=frozenset({"Finance"}), domain_ids=frozenset({"md_finance", "md_company"}))
ADMIN = DeliveryAudience(groups=frozenset({"Admin"}), domain_ids=None)
SCOPED_AGENT = DeliveryAudience(groups=frozenset({"Finance"}), domain_ids=frozenset({"md_finance"}), restricted=True)


def _item(item_id="mem_a", *, audience="all", domains=("md_finance",), status="active", statement="Bench is is_bench."):
    return {
        "id": item_id,
        "revision": 1,
        "status": status,
        "title": f"title {item_id}",
        "statement": statement,
        "audience": audience,
        "domain_ids": list(domains),
        "updated_at": datetime(2026, 10, 1, tzinfo=UTC),
    }


@pytest.mark.parametrize(
    ("audience", "item", "expected"),
    [
        (FINANCE_USER, _item(), True),
        (FINANCE_USER, _item(status="retired"), False),
        (FINANCE_USER, _item(domains=("md_sales",)), False),
        (FINANCE_USER, _item(domains=("md_sales", "md_finance")), True),
        (FINANCE_USER, _item(audience="group:Finance"), True),
        (FINANCE_USER, _item(audience="group:Sales"), False),
        (FINANCE_USER, _item(audience="group:"), False),
        (FINANCE_USER, _item(audience="everyone"), False),
        (FINANCE_USER, _item(domains=()), True),
        (ADMIN, _item(domains=("md_sales",)), True),
        (ADMIN, _item(audience="group:Sales"), False),
        (SCOPED_AGENT, _item(), True),
        (SCOPED_AGENT, _item(domains=("md_company",)), False),
        (SCOPED_AGENT, _item(domains=()), False),
    ],
)
def test_admits(audience, item, expected):
    assert admits(audience, item) is expected


def test_a_per_domain_bundle_admits_only_that_domain_when_granted():
    assert admits(FINANCE_USER, _item(domains=("md_finance", "md_sales")), domain_id="md_finance") is True
    assert admits(FINANCE_USER, _item(domains=("md_finance",)), domain_id="md_company") is False
    assert admits(FINANCE_USER, _item(domains=("md_sales",)), domain_id="md_sales") is False
    assert admits(ADMIN, _item(domains=("md_sales",)), domain_id="md_sales") is True
    assert admits(FINANCE_USER, _item(domains=()), domain_id="md_finance") is False


def test_a_restricted_principal_never_gets_a_domainless_item():
    assert admits(SCOPED_AGENT, _item(domains=(), audience="all")) is False


def test_the_core_set_ranks_by_support_then_recent_use_then_freshness():
    items = [_item("mem_a"), _item("mem_b"), _item("mem_c"), _item("mem_d")]
    items[3]["updated_at"] = datetime(2026, 10, 5, tzinfo=UTC)
    chosen = core_set(
        items,
        support={"mem_b": 3, "mem_c": 3},
        recent_use={"mem_c": 5},
        budget_tokens=10_000,
    )
    assert [i["id"] for i in chosen] == ["mem_c", "mem_b", "mem_d", "mem_a"]


def test_the_core_set_stays_inside_the_budget_and_skips_what_does_not_fit():
    big = _item("mem_big", statement="x" * 4000)
    small = _item("mem_small", statement="short")
    chosen = core_set([big, small], support={"mem_big": 9}, recent_use={}, budget_tokens=500)
    assert [i["id"] for i in chosen] == ["mem_small"]
    assert sum(token_estimate(i) for i in chosen) <= 500
    assert core_set([], support={}, recent_use={}, budget_tokens=500) == []


def test_a_bundle_item_carries_identity_and_the_statement_as_content():
    assert bundle_item(_item()) == {
        "id": "mem_a",
        "revision": 1,
        "title": "title mem_a",
        "content": "Bench is is_bench.",
        "audience": "all",
        "domain_ids": ["md_finance"],
        "updated_at": "2026-10-01T00:00:00+00:00",
    }


def test_the_domain_bundle_is_deterministic_and_names_each_revision():
    domain = {"id": "md_finance", "slug": "finance", "name": "Finance", "description": "Money."}
    body = render_domain_bundle(domain, [_item("mem_b"), _item("mem_a")])
    assert body == render_domain_bundle(domain, [_item("mem_a"), _item("mem_b")])
    assert body.startswith("# Finance\n\nMoney.\n\n## Approved\n")
    assert body.index("_Memory item mem_a, revision 1_") < body.index("_Memory item mem_b, revision 1_")
    assert body.endswith("Bench is is_bench.\n")
    assert domain_bundle_md5(body) == domain_bundle_md5(render_domain_bundle(domain, [_item("mem_a"), _item("mem_b")]))


def test_an_empty_domain_bundle_says_so():
    assert render_domain_bundle({"id": "md_x", "slug": "x", "name": "X"}, []) == "# X\n\n_No items in this domain yet._\n"


def test_a_new_revision_changes_the_domain_hash():
    domain = {"id": "md_finance", "slug": "finance", "name": "Finance"}
    revised = dict(_item(), revision=2)
    assert domain_bundle_md5(render_domain_bundle(domain, [_item()])) != domain_bundle_md5(
        render_domain_bundle(domain, [revised])
    )


def test_delivery_is_off_without_the_switch_or_on_duckdb(monkeypatch):
    import src.corporate_memory.delivery as delivery

    monkeypatch.setattr(delivery, "get_memory_config", lambda: None)
    monkeypatch.setattr(delivery, "use_pg", lambda: True)
    assert delivery.delivery_enabled() is False
    monkeypatch.setattr(delivery, "get_memory_config", lambda: {"enabled": True})
    assert delivery.delivery_enabled() is True
    monkeypatch.setattr(delivery, "use_pg", lambda: False)
    assert delivery.delivery_enabled() is False
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/corporate_memory/test_delivery.py -q`
Expected: FAIL, `ModuleNotFoundError: src.corporate_memory.delivery`.

- [ ] **Step 3: Implement the pure half**

`src/corporate_memory/delivery.py`:

```python
from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_memory_config
from src.memory_rules import item_identity, one_line
from src.repositories import use_pg

AUDIENCE_ALL = "all"
GROUP_PREFIX = "group:"
CHARS_PER_TOKEN = 4
RECENT_USE_DAYS = 30
ITEM_ACTIVE = "active"


@dataclass(frozen=True)
class DeliveryAudience:
    groups: frozenset[str]
    domain_ids: frozenset[str] | None
    restricted: bool = False


def delivery_enabled() -> bool:
    return get_memory_config() is not None and use_pg()


def _audience_matches(audience: DeliveryAudience, target: str) -> bool:
    if target == AUDIENCE_ALL:
        return True
    if not target.startswith(GROUP_PREFIX):
        return False
    group = target[len(GROUP_PREFIX) :]
    return bool(group) and group in audience.groups


def _granted(audience: DeliveryAudience, domain_id: str) -> bool:
    return audience.domain_ids is None or domain_id in audience.domain_ids


def admits(audience: DeliveryAudience, item: Mapping, *, domain_id: str | None = None) -> bool:
    if item.get("status") != ITEM_ACTIVE:
        return False
    if not _audience_matches(audience, str(item.get("audience") or AUDIENCE_ALL)):
        return False
    domains = {str(d) for d in item.get("domain_ids") or []}
    if domain_id is not None:
        return domain_id in domains and _granted(audience, domain_id)
    if not domains:
        return not audience.restricted
    return any(_granted(audience, d) for d in domains)


def token_estimate(item: Mapping) -> int:
    return len(f"{item.get('title') or ''} {item.get('statement') or ''}") // CHARS_PER_TOKEN


def _freshness(item: Mapping) -> float:
    updated = item.get("updated_at")
    return updated.timestamp() if isinstance(updated, datetime) else 0.0


def core_set(
    items: Sequence[Mapping],
    *,
    support: Mapping[str, int],
    recent_use: Mapping[str, int],
    budget_tokens: int,
) -> list[Mapping]:
    ranked = sorted(
        items,
        key=lambda i: (-support.get(i["id"], 0), -recent_use.get(i["id"], 0), -_freshness(i), i["id"]),
    )
    chosen: list[Mapping] = []
    remaining = budget_tokens
    for item in ranked:
        cost = token_estimate(item)
        if cost <= remaining:
            chosen.append(item)
            remaining -= cost
    return chosen


def bundle_item(item: Mapping) -> dict:
    updated = item.get("updated_at")
    return {
        "id": item["id"],
        "revision": item["revision"],
        "title": item.get("title") or "",
        "content": item.get("statement") or "",
        "audience": item.get("audience") or AUDIENCE_ALL,
        "domain_ids": list(item.get("domain_ids") or []),
        "updated_at": updated.isoformat() if isinstance(updated, datetime) else updated,
    }


def render_domain_bundle(domain: Mapping, items: Sequence[Mapping]) -> str:
    lines = [f"# {one_line(domain.get('name')) or one_line(domain.get('slug'))}", ""]
    if domain.get("description"):
        lines += [str(domain["description"]), ""]
    ordered = sorted(items, key=lambda i: i["id"])
    if not ordered:
        lines.append("_No items in this domain yet._")
        return "\n".join(lines).rstrip() + "\n"
    lines += ["## Approved", ""]
    for item in ordered:
        lines += [
            f"### {one_line(item.get('title')) or 'Untitled'}",
            item_identity(item),
            "",
            str(item.get("statement") or ""),
            "",
        ]
    return "\n".join(lines).rstrip() + "\n"


def domain_bundle_md5(body: str) -> str:
    return hashlib.md5(body.encode("utf-8"), usedforsecurity=False).hexdigest()
```

- [ ] **Step 4: Run the pure tests to verify they pass**

Run: `.venv/bin/pytest tests/corporate_memory/test_delivery.py -q`
Expected: PASS.

- [ ] **Step 5: Write the failing Postgres tests**

`tests/db_pg/test_memory_delivery_pg.py`:

```python
from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine_with_schema)
    from src.repositories import (
        improvement_proposals_repo,
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    for domain_id, slug in (("md_finance", "finance"), ("md_sales", "sales")):
        memory_domains_repo().ensure_seed(domain_id=domain_id, slug=slug, name=slug.title())
    users_repo().create(id="fin1", email="fin1@example.com", name="Fin")
    users_repo().create(id="both1", email="both1@example.com", name="Both")
    finance = user_groups_repo().create("Finance", created_by="test")
    sales = user_groups_repo().create("Sales", created_by="test")
    user_group_members_repo().add_member("fin1", finance["id"], "admin", "test")
    user_group_members_repo().add_member("both1", finance["id"], "admin", "test")
    user_group_members_repo().add_member("both1", sales["id"], "admin", "test")
    resource_grants_repo().create(finance["id"], "memory_domain", "md_finance", assigned_by="test")
    resource_grants_repo().create(sales["id"], "memory_domain", "md_sales", assigned_by="test")

    def approve(statement, *, domains, audience="all"):
        from src.corporate_memory.review import decide

        proposal = improvement_proposals_repo().create(
            action="create",
            subject=statement[:40],
            payload={
                "title": statement[:40],
                "statement": statement,
                "entities": [],
                "audience": audience,
                "domain_ids": list(domains),
                "conflict_item_ids": [],
            },
        )
        return decide(proposal["id"], decision="approve", actor_id="admin1")["item"]["id"]

    return approve


def _ids(items):
    return [i["id"] for i in items]


def test_a_user_receives_items_in_their_granted_domains_and_groups(world):
    from src.corporate_memory.delivery import audience_for, select_items

    finance_item = world("Payroll closes on day three.", domains=["md_finance"])
    sales_item = world("Discounts above eighteen percent need approval.", domains=["md_sales"])
    sales_group_item = world("Sales targets are set quarterly.", domains=["md_finance"], audience="group:Sales")
    fin1 = audience_for({"id": "fin1", "email": "fin1@example.com"})
    both1 = audience_for({"id": "both1", "email": "both1@example.com"})
    assert "Finance" in fin1.groups and "Sales" not in fin1.groups
    assert _ids(select_items(fin1)) == [finance_item]
    assert set(_ids(select_items(both1))) == {finance_item, sales_item, sales_group_item}
    assert _ids(select_items(both1, domain_id="md_sales")) == [sales_item]


def test_an_unknown_caller_receives_nothing(world):
    from src.corporate_memory.delivery import audience_for, select_items

    world("Payroll closes on day three.", domains=["md_finance"])
    assert select_items(audience_for({})) == []
    assert select_items(audience_for({"id": "nobody"})) == []


def test_an_agent_principal_is_narrowed_to_its_scope_and_both_peoples_groups(world):
    from app.auth.session_principal import AgentPrincipal
    from src.corporate_memory.delivery import audience_for, select_items

    finance_item = world("Payroll closes on day three.", domains=["md_finance"])
    world("Discounts above eighteen percent need approval.", domains=["md_sales"])
    world("Finance close calendar is shared.", domains=["md_finance"], audience="group:Sales")
    world("Company holidays follow the national calendar.", domains=[])
    agent = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="both1",
        owner_email="both1@example.com",
        intersection={"memory_domain": frozenset({"md_finance"})},
        caller_user_id="fin1",
        caller_email="fin1@example.com",
    )
    audience = audience_for(agent)
    assert audience.restricted is True
    assert "Finance" in audience.groups and "Sales" not in audience.groups
    assert _ids(select_items(audience)) == [finance_item]


def test_the_agent_bundle_keeps_its_shape_and_its_budget(world):
    from src.corporate_memory.delivery import agent_bundle

    item_id = world("Payroll closes on day three.", domains=["md_finance"])
    bundle = agent_bundle({"id": "fin1"}, budget_tokens=6000, now=datetime(2026, 10, 9, tzinfo=UTC))
    assert bundle["mandatory"] == []
    assert [i["id"] for i in bundle["approved"]] == [item_id]
    assert bundle["approved"][0]["revision"] == 1
    assert bundle["token_budget"] == 6000
    assert 0 < bundle["token_estimate"] <= 6000


def test_the_domain_bundle_renders_the_selection(world):
    from src.corporate_memory.delivery import audience_for, domain_bundle
    from src.repositories import memory_domains_repo

    item_id = world("Payroll closes on day three.", domains=["md_finance"])
    body, items = domain_bundle(audience_for({"id": "fin1"}), memory_domains_repo().get("md_finance"))
    assert _ids(items) == [item_id]
    assert f"_Memory item {item_id}, revision 1_" in body
```

- [ ] **Step 6: Run to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_memory_delivery_pg.py -q`
Expected: FAIL, `ImportError: cannot import name 'audience_for'`.

- [ ] **Step 7: Implement the database half**

Append to `src/corporate_memory/delivery.py`:

```python
def _people_behind(principal: Any) -> list[str]:
    from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal

    if isinstance(principal, SessionPrincipal):
        people = list(principal.participant_user_ids)
    elif isinstance(principal, AgentPrincipal):
        people = [principal.owner_user_id, principal.caller_user_id]
    elif isinstance(principal, DataAppViewerPrincipal):
        people = [principal.owner_user_id, principal.viewer_user_id]
    else:
        people = []
    return [p for p in dict.fromkeys(people) if p]


def audience_for(subject: Any) -> DeliveryAudience:
    from app.auth.access import is_user_admin
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo

    members = user_group_members_repo()
    if isinstance(subject, PRINCIPAL_TYPES):
        shared: frozenset[str] | None = None
        for person in _people_behind(subject):
            names = frozenset(members.list_group_names_for_user(person))
            shared = names if shared is None else shared & names
        return DeliveryAudience(
            groups=shared or frozenset(),
            domain_ids=frozenset(subject.intersection.get(ResourceType.MEMORY_DOMAIN.value, frozenset())),
            restricted=True,
        )
    user_id = (subject or {}).get("id")
    if not user_id:
        return DeliveryAudience(groups=frozenset(), domain_ids=frozenset(), restricted=True)
    groups = frozenset(members.list_group_names_for_user(user_id))
    if is_user_admin(user_id):
        return DeliveryAudience(groups=groups, domain_ids=None)
    granted = resource_grants_repo().list_resource_ids_for_user(user_id, ResourceType.MEMORY_DOMAIN.value)
    return DeliveryAudience(groups=groups, domain_ids=frozenset(granted))


def select_items(audience: DeliveryAudience, *, domain_id: str | None = None) -> list[dict]:
    from src.repositories import memory_items_repo

    return [
        item for item in memory_items_repo().list_active_for_delivery() if admits(audience, item, domain_id=domain_id)
    ]


def agent_bundle(subject: Any, *, budget_tokens: int, now: datetime | None = None) -> dict:
    from src.repositories import memory_item_usage_repo, memory_items_repo

    items = select_items(audience_for(subject))
    ids = [item["id"] for item in items]
    clock = now or datetime.now(UTC)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=UTC)
    support = memory_items_repo().support_counts(ids)
    recent = memory_item_usage_repo().recent_use_counts(ids, since=clock - timedelta(days=RECENT_USE_DAYS))
    chosen = core_set(items, support=support, recent_use=recent, budget_tokens=budget_tokens)
    return {
        "mandatory": [],
        "approved": [bundle_item(item) for item in chosen],
        "token_estimate": sum(token_estimate(item) for item in chosen),
        "token_budget": budget_tokens,
    }


def domain_bundle(audience: DeliveryAudience, domain: Mapping) -> tuple[str, list[dict]]:
    items = select_items(audience, domain_id=str(domain["id"]))
    return render_domain_bundle(domain, items), items
```

If `_seed_pg_system_groups` is not importable from `tests/db_pg/_parity_sweep_util.py` under that name, read the file and use the helper `build_seeded_client` calls to seed the `Admin`/`Everyone` groups.

- [ ] **Step 8: Run to verify they pass**

Run: `.venv/bin/pytest tests/corporate_memory/test_delivery.py tests/db_pg/test_memory_delivery_pg.py -q`
Expected: PASS.

- [ ] **Step 9: Commit and push**

```bash
git add src/corporate_memory/delivery.py tests/corporate_memory/test_delivery.py tests/db_pg/test_memory_delivery_pg.py
git commit -m "feat(memory): one selection over memory items for every delivery consumer"
git push
```

---

### Task 5: Wire the three consumers and the §10.5 contract test

**Files:**
- Modify: `app/api/memory.py` (`build_agent_bundle`, `_build_per_domain_markdown`)
- Modify: `app/api/sync.py` (`_build_memory_domains_section` + new `_memory_items_domains_section`)
- Create: `tests/db_pg/_memory_delivery_util.py` (shared world builder for Tasks 5–8)
- Test: `tests/db_pg/test_memory_delivery_contract_pg.py`

**Interfaces:**
- Consumes: `delivery_enabled`, `agent_bundle`, `audience_for`, `domain_bundle`, `domain_bundle_md5` (Task 4); `BUNDLE_TOKEN_BUDGET` stays the one budget.
- Produces: `tests/db_pg/_memory_delivery_util.py` with
  - `memory_world(pg_engine, monkeypatch, tmp_path) -> MemoryWorld` — seeded client (`build_seeded_client("pg", …)`), v2 delivery forced on (`monkeypatch.setattr(src.corporate_memory.delivery, "get_memory_config", lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2})`).
  - `MemoryWorld` dataclass: `client`, `admin_headers`, `add_domain(domain_id, slug, name)`, `add_group(name, members, domains) -> str`, `add_user(user_id) -> dict` (email `<user_id>@example.com`), `headers(user_id) -> dict`, `approve(statement, *, domains, audience="all", title=None, action="create", target_id=None) -> str` (item id, through `improvement_proposals_repo().create` + `review.decide`), `retire(item_id)`.
  - `consumer_texts(world, user_id) -> dict[str, str]` — the text each consumer hands that user: `"bundle"` (titles + contents of `GET /api/memory/bundle`), `"sandbox"` (`render_memory_rule_files` joined), `"engine"` (`app.api.kai._memory_rule_members` joined), `"domains"` (every per-domain body for the manifest's `memory_domains`, joined).
  - `manifest_hashes_match(world, user_id) -> bool` — for every `memory_domains` entry, `md5 == md5(GET bundle?domain=<slug>).content`.

- [ ] **Step 1: Write the shared util**

`tests/db_pg/_memory_delivery_util.py`:

```python
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any


@dataclass
class MemoryWorld:
    client: Any
    admin_headers: dict
    groups: dict[str, str] = field(default_factory=dict)

    def add_domain(self, domain_id: str, slug: str, name: str) -> None:
        from src.repositories import memory_domains_repo

        memory_domains_repo().ensure_seed(domain_id=domain_id, slug=slug, name=name)

    def add_user(self, user_id: str) -> dict:
        from src.repositories import users_repo

        existing = users_repo().get_by_id(user_id)
        if existing:
            return dict(existing)
        users_repo().create(id=user_id, email=f"{user_id}@example.com", name=user_id)
        return dict(users_repo().get_by_id(user_id))

    def add_group(self, name: str, members: list[str], domains: list[str]) -> str:
        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

        group = user_groups_repo().create(name, created_by="admin1")
        for member in members:
            self.add_user(member)
            user_group_members_repo().add_member(member, group["id"], "admin", "admin1")
        for domain_id in domains:
            resource_grants_repo().create(group["id"], "memory_domain", domain_id, assigned_by="admin1")
        self.groups[name] = group["id"]
        return group["id"]

    def headers(self, user_id: str) -> dict:
        from app.auth.jwt import create_access_token

        return {"Authorization": f"Bearer {create_access_token(user_id, f'{user_id}@example.com')}"}

    def approve(
        self,
        statement: str,
        *,
        domains: list[str],
        audience: str = "all",
        title: str | None = None,
        action: str = "create",
        target_id: str | None = None,
    ) -> str:
        from src.corporate_memory.review import decide
        from src.repositories import improvement_proposals_repo

        proposal = improvement_proposals_repo().create(
            action=action,
            subject=title or statement[:60],
            target_id=target_id,
            payload={
                "title": title or statement[:60],
                "statement": statement,
                "entities": [],
                "audience": audience,
                "domain_ids": list(domains),
                "conflict_item_ids": [],
            },
        )
        return decide(proposal["id"], decision="approve", actor_id="admin1")["item"]["id"]

    def retire(self, item_id: str) -> None:
        from src.corporate_memory.review import retire_item

        retire_item(item_id)


def memory_world(pg_engine, monkeypatch, tmp_path) -> MemoryWorld:
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    import src.corporate_memory.delivery as delivery

    monkeypatch.setattr(
        delivery,
        "get_memory_config",
        lambda: {"enabled": True, "approval_policy": "review", "min_distinct_users": 2},
    )
    return MemoryWorld(client=client, admin_headers={"Authorization": f"Bearer {admin_token}"})


def _manifest_domains(world: MemoryWorld, user_id: str) -> list[dict]:
    response = world.client.get("/api/sync/manifest", headers=world.headers(user_id))
    assert response.status_code == 200, response.text
    return response.json().get("memory_domains") or []


def consumer_texts(world: MemoryWorld, user_id: str) -> dict[str, str]:
    from app.api.kai import _memory_rule_members
    from app.chat.memory_rules import render_memory_rule_files

    email = f"{user_id}@example.com"
    bundle = world.client.get("/api/memory/bundle", headers=world.headers(user_id))
    assert bundle.status_code == 200, bundle.text
    payload = bundle.json()
    bundle_text = "\n".join(
        f"{i.get('title')}\n{i.get('content')}" for i in [*payload["mandatory"], *payload["approved"]]
    )
    sandbox = render_memory_rule_files(email) or {}
    owner = world.add_user(user_id)
    session = SimpleNamespace(
        id=f"chat-{user_id}", user_email=email, agent_id=None, is_co_session=False, started_at=None
    )
    engine = _memory_rule_members(session, None, owner)
    bodies = []
    for entry in _manifest_domains(world, user_id):
        body = world.client.get("/api/memory/bundle", params={"domain": entry["slug"]}, headers=world.headers(user_id))
        assert body.status_code == 200, body.text
        bodies.append(body.text)
    return {
        "bundle": bundle_text,
        "sandbox": "\n".join(sandbox.values()),
        "engine": "\n".join(v.decode("utf-8") for v in engine.values()),
        "domains": "\n".join(bodies),
    }


def manifest_hashes_match(world: MemoryWorld, user_id: str) -> bool:
    for entry in _manifest_domains(world, user_id):
        body = world.client.get("/api/memory/bundle", params={"domain": entry["slug"]}, headers=world.headers(user_id))
        if hashlib.md5(body.content, usedforsecurity=False).hexdigest() != entry["md5"]:
            return False
    return True
```

(`users_repo().get_by_id` exists on the PG users repository; if the method is named differently, read `src/repositories/users_pg.py` and use the id lookup it offers. `retire_item` is `src.corporate_memory.review.retire_item`.)

- [ ] **Step 2: Write the failing contract test**

`tests/db_pg/test_memory_delivery_contract_pg.py`:

```python
from __future__ import annotations

import pytest

from tests.db_pg._memory_delivery_util import consumer_texts, manifest_hashes_match, memory_world

pytestmark = pytest.mark.pg

STATEMENT = "Bench means the is_bench flag on the assignments table."
OTHER = "Sales discounts above eighteen percent need regional approval."


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    w.add_domain("md_finance", "finance", "Finance")
    w.add_domain("md_sales", "sales", "Sales")
    w.add_group("Finance", ["fin1"], ["md_finance"])
    w.add_group("Sales", ["sales1"], ["md_sales"])
    return w


def test_an_approved_item_reaches_every_consumer_with_no_vote_and_no_required_flag(world):
    item_id = world.approve(STATEMENT, domains=["md_finance"], audience="group:Finance")
    texts = consumer_texts(world, "fin1")
    for consumer, text in texts.items():
        assert STATEMENT in text, consumer
    assert f"_Memory item {item_id}, revision 1_" in texts["sandbox"]
    assert f"_Memory item {item_id}, revision 1_" in texts["engine"]
    assert f"_Memory item {item_id}, revision 1_" in texts["domains"]
    bundle = world.client.get("/api/memory/bundle", headers=world.headers("fin1")).json()
    assert bundle["mandatory"] == []
    assert [i["id"] for i in bundle["approved"]] == [item_id]


def test_the_manifest_hash_is_the_hash_of_the_bundle_agnes_pull_receives(world):
    world.approve(STATEMENT, domains=["md_finance"])
    assert manifest_hashes_match(world, "fin1")
    entry = world.client.get("/api/sync/manifest", headers=world.headers("fin1")).json()["memory_domains"]
    assert [(e["slug"], e["items_count"], e["required_count"]) for e in entry] == [("finance", 1, 0)]


def test_an_item_outside_the_audience_reaches_no_consumer(world):
    world.approve(OTHER, domains=["md_sales"])
    for consumer, text in consumer_texts(world, "fin1").items():
        assert OTHER not in text, consumer


def test_an_update_and_a_retirement_move_every_consumer_and_the_hash(world):
    item_id = world.approve(STATEMENT, domains=["md_finance"])
    before = world.client.get("/api/sync/manifest", headers=world.headers("fin1")).json()["memory_domains"][0]["md5"]
    revised = "Bench means is_bench is true on the current assignment."
    world.approve(revised, domains=["md_finance"], action="update", target_id=item_id)
    after = world.client.get("/api/sync/manifest", headers=world.headers("fin1")).json()["memory_domains"][0]["md5"]
    assert after != before
    assert manifest_hashes_match(world, "fin1")
    texts = consumer_texts(world, "fin1")
    for consumer, text in texts.items():
        assert revised in text and STATEMENT not in text, consumer
    assert f"_Memory item {item_id}, revision 2_" in texts["sandbox"]
    world.retire(item_id)
    for consumer, text in consumer_texts(world, "fin1").items():
        assert revised not in text, consumer
    assert manifest_hashes_match(world, "fin1")


def test_with_the_switch_off_the_legacy_path_answers(world, monkeypatch):
    world.approve(STATEMENT, domains=["md_finance"])
    import src.corporate_memory.delivery as delivery

    monkeypatch.setattr(delivery, "get_memory_config", lambda: None)
    for consumer, text in consumer_texts(world, "fin1").items():
        assert STATEMENT not in text, consumer
```

- [ ] **Step 3: Run to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_memory_delivery_contract_pg.py -q`
Expected: FAIL — the statement is absent from every consumer (they still read `knowledge_items`).

- [ ] **Step 4: Wire `build_agent_bundle`**

In `app/api/memory.py`, at the very start of `build_agent_bundle`'s body (after the docstring, before `from datetime import datetime`):

```python
    from src.corporate_memory.delivery import agent_bundle, delivery_enabled

    if delivery_enabled():
        return agent_bundle(user, budget_tokens=BUNDLE_TOKEN_BUDGET, now=now)
```

- [ ] **Step 5: Wire `_build_per_domain_markdown`**

In the same file, immediately after the `log_safe(... action="memory.bundle_download" ...)` call in `_build_per_domain_markdown` (RBAC and audit stay first):

```python
    from src.corporate_memory.delivery import audience_for, delivery_enabled, domain_bundle

    if delivery_enabled():
        body, _items = domain_bundle(audience_for(user), dom)
        return Response(content=body, media_type="text/markdown; charset=utf-8")
```

- [ ] **Step 6: Wire the manifest**

In `app/api/sync.py`, inside `_build_memory_domains_section`, right after `if not dom_entries: return []`:

```python
    from src.corporate_memory.delivery import delivery_enabled

    if delivery_enabled():
        return _memory_items_domains_section(dom_entries, user)
```

and add above `_build_memory_domains_section`:

```python
def _memory_items_domains_section(dom_entries, user) -> list:
    from src.corporate_memory.delivery import audience_for, domain_bundle, domain_bundle_md5

    audience = audience_for(user)
    repo = memory_domains_repo()
    out: list = []
    for entry in dom_entries:
        dom = repo.get(entry.id)
        if not dom:
            continue
        body, items = domain_bundle(audience, dom)
        out.append(
            {
                "id": dom["id"],
                "slug": dom["slug"],
                "name": dom["name"],
                "icon": dom.get("icon"),
                "color": dom.get("color"),
                "description": dom.get("description"),
                "requirement": entry.requirement,
                "bundle_url": f"/api/memory/bundle?domain={dom['slug']}",
                "md5": domain_bundle_md5(body),
                "items_count": len(items),
                "required_count": 0,
            }
        )
    return out
```

- [ ] **Step 7: Run to verify they pass**

Run: `.venv/bin/pytest tests/db_pg/test_memory_delivery_contract_pg.py tests/test_api_memory_bundle_per_domain.py tests/test_memory_distribution_mode.py tests/test_memory_bundle_session_principal.py -q`
Expected: PASS (the legacy tests run with the switch off and are unaffected).

- [ ] **Step 8: Commit and push**

```bash
git add app/api/memory.py app/api/sync.py tests/db_pg/_memory_delivery_util.py tests/db_pg/test_memory_delivery_contract_pg.py
git commit -m "feat(memory): approved items reach the bundle, sandbox, engine, per-domain bundle and manifest"
git push
```

---

### Task 6: `knowledge_search` reads memory items and records what it returned to a chat

**Files:**
- Create: `src/corporate_memory/search.py`
- Create: `src/corporate_memory/usage.py`
- Modify: `src/search/unified.py` (`unified_search` gains `knowledge_hits`)
- Modify: `app/api/knowledge_search.py` (`knowledge_search` route)
- Test: `tests/corporate_memory/test_memory_search.py`, `tests/test_unified_search_knowledge_hits.py`, `tests/db_pg/test_memory_knowledge_search_pg.py`

**Interfaces:**
- Consumes: `DeliveryAudience`, `select_items`, `audience_for`, `delivery_enabled` (Task 4); `memory_item_usage_repo`, `DELIVERED`, `RETRIEVED` (Task 2).
- Produces:
  - `src.corporate_memory.search.rank_items(items: Sequence[Mapping], query: str, *, k: int) -> list[dict]` (pure) and `search_items(audience, query, *, k) -> list[dict]`; each hit `{"type": "knowledge", "id", "revision", "title", "snippet", "domain": None, "domain_ids", "score"}`, score = share of query terms found in title+statement, ties by id, zero-score items dropped.
  - `src.corporate_memory.usage.CHAT_SOURCE = "chat"`, `record_delivered(thread_id: str, refs: Sequence[tuple[str, int]], *, user_id: str | None) -> int`, `record_retrieved(thread_id: str, hits: Sequence[Mapping], *, user_id: str | None) -> int` — both never raise.
  - `unified_search(..., knowledge_hits: list[dict] | None = None)`: when not `None`, these hits are the knowledge bucket and `knowledge_repo().search` is not called.

- [ ] **Step 1: Write the failing pure tests**

`tests/corporate_memory/test_memory_search.py`:

```python
from __future__ import annotations

from src.corporate_memory.search import rank_items


def _item(item_id, title, statement):
    return {"id": item_id, "revision": 1, "title": title, "statement": statement, "domain_ids": ["md_finance"]}


ITEMS = [
    _item("mem_a", "Definition of bench", "Bench is the is_bench flag on assignments."),
    _item("mem_b", "Churn", "Paused members are not churned."),
    _item("mem_c", "Bench reporting", "Report bench weekly."),
]


def test_rank_items_scores_by_share_of_query_terms_and_drops_misses():
    hits = rank_items(ITEMS, "bench flag", k=10)
    assert [h["id"] for h in hits] == ["mem_a", "mem_c"]
    assert hits[0]["score"] == 1.0
    assert hits[1]["score"] == 0.5
    assert hits[0] == {
        "type": "knowledge",
        "id": "mem_a",
        "revision": 1,
        "title": "Definition of bench",
        "snippet": "Bench is the is_bench flag on assignments.",
        "domain": None,
        "domain_ids": ["md_finance"],
        "score": 1.0,
    }


def test_rank_items_honours_k_and_an_empty_query():
    assert [h["id"] for h in rank_items(ITEMS, "bench", k=1)] == ["mem_a"]
    assert rank_items(ITEMS, "   ", k=10) == []
    assert rank_items(ITEMS, "!!!", k=10) == []


def test_a_long_statement_is_cut_to_a_snippet():
    hits = rank_items([_item("mem_long", "Long", "bench " * 200)], "bench", k=1)
    assert len(hits[0]["snippet"]) == 280
```

`tests/test_unified_search_knowledge_hits.py`:

```python
from __future__ import annotations

from src.search import unified


def test_supplied_knowledge_hits_replace_the_legacy_leg(monkeypatch):
    def _boom(*args, **kwargs):
        raise AssertionError("legacy knowledge search must not run")

    monkeypatch.setattr(unified, "_knowledge_search", _boom)
    monkeypatch.setattr(unified, "_glossary_search", lambda query, limit=10: [])
    hits = [{"type": "knowledge", "id": "mem_a", "revision": 1, "title": "Bench", "snippet": "s", "score": 1.0}]
    results = unified.unified_search(
        "bench", corpus_ids=[], user_groups=[], granted_domains=[], tables=[], knowledge_hits=hits, k=5
    )
    assert [(r["type"], r["id"], r["revision"]) for r in results] == [("knowledge", "mem_a", 1)]


def test_an_empty_supplied_list_means_no_knowledge_hits(monkeypatch):
    monkeypatch.setattr(unified, "_knowledge_search", lambda *a, **k: [{"id": "ki_legacy", "title": "x"}])
    monkeypatch.setattr(unified, "_glossary_search", lambda query, limit=10: [])
    results = unified.unified_search(
        "bench", corpus_ids=[], user_groups=None, granted_domains=None, tables=[], knowledge_hits=[], k=5
    )
    assert results == []
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv/bin/pytest tests/corporate_memory/test_memory_search.py tests/test_unified_search_knowledge_hits.py -q`
Expected: FAIL (`ModuleNotFoundError`, `unexpected keyword argument 'knowledge_hits'`).

- [ ] **Step 3: Implement search and usage helpers**

`src/corporate_memory/search.py`:

```python
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from src.corporate_memory.delivery import DeliveryAudience, select_items

SNIPPET_CHARS = 280
_TOKEN = re.compile(r"[a-z0-9]+")


def _terms(text: str) -> set[str]:
    return set(_TOKEN.findall((text or "").lower()))


def _hit(item: Mapping, score: float) -> dict:
    return {
        "type": "knowledge",
        "id": item["id"],
        "revision": item["revision"],
        "title": item.get("title"),
        "snippet": str(item.get("statement") or "")[:SNIPPET_CHARS],
        "domain": None,
        "domain_ids": list(item.get("domain_ids") or []),
        "score": score,
    }


def rank_items(items: Sequence[Mapping], query: str, *, k: int) -> list[dict]:
    wanted = _terms(query)
    if not wanted:
        return []
    scored = []
    for item in items:
        overlap = len(wanted & _terms(f"{item.get('title') or ''} {item.get('statement') or ''}"))
        if overlap:
            scored.append((overlap / len(wanted), item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
    return [_hit(item, score) for score, item in scored[:k]]


def search_items(audience: DeliveryAudience, query: str, *, k: int) -> list[dict]:
    return rank_items(select_items(audience), query, k=k)
```

`src/corporate_memory/usage.py`:

```python
from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence

logger = logging.getLogger(__name__)

CHAT_SOURCE = "chat"


def _record(thread_id: str, refs: Sequence[tuple[str, int]], *, kind: str, user_id: str | None) -> int:
    try:
        from src.repositories import memory_item_usage_repo

        return memory_item_usage_repo().record(
            source=CHAT_SOURCE, thread_id=thread_id, kind=kind, refs=refs, user_id=user_id
        )
    except Exception:
        logger.exception("memory usage: could not record %s items for thread %s", kind, thread_id)
        return 0


def record_delivered(thread_id: str, refs: Sequence[tuple[str, int]], *, user_id: str | None) -> int:
    from src.repositories.memory_item_usage_pg import DELIVERED

    return _record(thread_id, refs, kind=DELIVERED, user_id=user_id)


def record_retrieved(thread_id: str, hits: Sequence[Mapping], *, user_id: str | None) -> int:
    from src.repositories.memory_item_usage_pg import RETRIEVED

    refs = [(str(h["id"]), int(h["revision"])) for h in hits if h.get("type") == "knowledge" and "revision" in h]
    return _record(thread_id, refs, kind=RETRIEVED, user_id=user_id)
```

- [ ] **Step 4: Let `unified_search` take pre-resolved knowledge hits**

In `src/search/unified.py`, add the keyword parameter after `chunk_hits`:

```python
    knowledge_hits: Optional[List[Dict[str, Any]]] = None,
```

and replace the block from `knowledge_hits: List[Dict[str, Any]] = []` through `buckets.append(knowledge_hits)` with:

```python
    knowledge_bucket: List[Dict[str, Any]] = []
    knowledge_enabled = user_groups is None or granted_domains is None or bool(user_groups or granted_domains)
    if knowledge_hits is not None:
        knowledge_bucket = [dict(h) for h in knowledge_hits]
    elif knowledge_enabled:
        for rank, item in enumerate(
            _knowledge_search(
                query,
                exclude_personal=True,
                user_groups=user_groups,
                granted_domains=granted_domains,
                limit=k,
            )
        ):
            content = item.get("content") or ""
            knowledge_bucket.append(
                {
                    "type": "knowledge",
                    "id": item.get("id"),
                    "title": item.get("title"),
                    "snippet": content[:280],
                    "domain": item.get("domain"),
                    "score": 1.0 / (1 + rank),
                }
            )
    buckets.append(knowledge_bucket)
```

The two removed comment lines inside the old block are not carried over (no comments on changed lines). Do not touch the function's docstring.

- [ ] **Step 5: Run the pure tests to verify they pass**

Run: `.venv/bin/pytest tests/corporate_memory/test_memory_search.py tests/test_unified_search_knowledge_hits.py tests/test_unified_search*.py -q`
Expected: PASS.

- [ ] **Step 6: Write the failing route test**

`tests/db_pg/test_memory_knowledge_search_pg.py`:

```python
from __future__ import annotations

import pytest

from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg

STATEMENT = "Bench means the is_bench flag on the assignments table."


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    w.add_domain("md_finance", "finance", "Finance")
    w.add_domain("md_sales", "sales", "Sales")
    w.add_group("Finance", ["fin1"], ["md_finance"])
    w.add_group("Sales", ["sales1"], ["md_sales"])
    return w


def _chat_headers(user_id, chat_id):
    from app.auth.access import mint_session_jwt

    return {"Authorization": f"Bearer {mint_session_jwt(f'{user_id}@example.com', chat_id)}"}


def _knowledge(response):
    assert response.status_code == 200, response.text
    return [r for r in response.json()["results"] if r["type"] == "knowledge"]


def test_search_finds_an_item_in_the_audience_and_hides_it_from_others(world):
    item_id = world.approve(STATEMENT, domains=["md_finance"])
    hits = _knowledge(world.client.get("/api/knowledge/search", params={"q": "bench flag"}, headers=world.headers("fin1")))
    assert [(h["id"], h["revision"]) for h in hits] == [(item_id, 1)]
    assert _knowledge(world.client.get("/api/knowledge/search", params={"q": "bench flag"}, headers=world.headers("sales1"))) == []


def test_a_chat_sandbox_search_records_what_it_retrieved(world):
    from src.repositories import memory_item_usage_repo

    item_id = world.approve(STATEMENT, domains=["md_finance"])
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=_chat_headers("fin1", "chat-1"))
    assert [h["id"] for h in _knowledge(response)] == [item_id]
    rows = memory_item_usage_repo().list_for_thread("chat", "chat-1")
    assert [(r["kind"], r["item_id"], r["revision"], r["user_id"]) for r in rows] == [("retrieved", item_id, 1, "fin1")]


def test_a_browser_or_pat_search_records_nothing(world):
    from src.repositories import memory_item_usage_repo

    world.approve(STATEMENT, domains=["md_finance"])
    world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=world.headers("fin1"))
    assert memory_item_usage_repo().list_for_thread("chat", "chat-1") == []


def test_a_failing_usage_write_does_not_fail_the_search(world, monkeypatch):
    import src.repositories.memory_item_usage_pg as usage_pg

    world.approve(STATEMENT, domains=["md_finance"])

    def _boom(self, **kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(usage_pg.MemoryItemUsagePgRepository, "record", _boom)
    response = world.client.get("/api/knowledge/search", params={"q": "bench"}, headers=_chat_headers("fin1", "chat-2"))
    assert len(_knowledge(response)) == 1
```

- [ ] **Step 7: Run to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_memory_knowledge_search_pg.py -q`
Expected: FAIL — no `knowledge` hits (the leg still reads `knowledge_items`).

- [ ] **Step 8: Wire the route**

In `app/api/knowledge_search.py`, add `request: Request,` as the first parameter of `knowledge_search` (`Request` is already imported). Before the `results = unified_search(` call:

```python
    from src.corporate_memory.delivery import audience_for, delivery_enabled
    from src.corporate_memory.search import search_items

    memory_hits = search_items(audience_for(user), q, k=k) if delivery_enabled() else None
```

pass `knowledge_hits=memory_hits,` to `unified_search(...)`, and right after the call:

```python
    chat_session_id = getattr(request.state, "chat_session_id", None)
    if memory_hits and chat_session_id:
        from src.audit_helpers import identity_for_audit
        from src.corporate_memory.usage import record_retrieved

        caller_id, _email = identity_for_audit(user)
        record_retrieved(chat_session_id, results, user_id=caller_id)
```

- [ ] **Step 9: Run to verify they pass, plus the existing search tests**

Run: `.venv/bin/pytest tests/db_pg/test_memory_knowledge_search_pg.py tests/test_knowledge_search*.py tests/test_api_knowledge_search*.py -q && .venv/bin/pytest tests/test_openapi_snapshot*.py -q`
Expected: PASS; the OpenAPI snapshot is unchanged (a `Request` parameter is not part of the schema). If the snapshot test does move, regenerate it the way its failure message says and include the diff in the commit.

- [ ] **Step 10: Commit and push**

```bash
git add src/corporate_memory/search.py src/corporate_memory/usage.py src/search/unified.py app/api/knowledge_search.py tests/corporate_memory/test_memory_search.py tests/test_unified_search_knowledge_hits.py tests/db_pg/test_memory_knowledge_search_pg.py
git commit -m "feat(memory): knowledge_search reads memory items and attributes retrievals"
git push
```

---

### Task 7: Record what each chat session was delivered

**Files:**
- Modify: `app/chat/memory_rules.py` (add `record_session_memory_delivery`)
- Modify: `app/api/kai.py` (`_memory_rule_members`)
- Modify: `app/chat/manager.py` (`_spawn_live`, one call before `_spawn_runner`)
- Test: `tests/db_pg/test_memory_delivery_usage_pg.py`

**Interfaces:**
- Consumes: `build_agent_bundle` (now v2-aware, Task 5), `record_delivered` (Task 6), `content_principal`, `narrows_the_caller` (`app.chat.session_identity`).
- Produces: `app.chat.memory_rules.record_session_memory_delivery(session: Any, *, owner: dict | None = None) -> int` — records `delivered` rows for the session's own bundle (the narrowed one for a scoped agent), nothing for a co-session, nothing when v2 delivery is off; never raises.

- [ ] **Step 1: Write the failing test**

`tests/db_pg/test_memory_delivery_usage_pg.py`:

```python
from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    w.add_domain("md_finance", "finance", "Finance")
    w.add_domain("md_sales", "sales", "Sales")
    w.add_group("Finance", ["both1"], ["md_finance"])
    w.add_group("Sales", ["both1"], ["md_sales"])
    return w


def _session(chat_id="chat-1", *, agent_id=None, co=False):
    return SimpleNamespace(
        id=chat_id, user_email="both1@example.com", agent_id=agent_id, is_co_session=co, started_at=None
    )


def _rows(chat_id="chat-1"):
    from src.repositories import memory_item_usage_repo

    return [(r["kind"], r["item_id"], r["revision"]) for r in memory_item_usage_repo().list_for_thread("chat", chat_id)]


def test_a_plain_session_records_its_delivered_items_once(world):
    from app.chat.memory_rules import record_session_memory_delivery

    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    sales = world.approve("Discounts above eighteen percent need approval.", domains=["md_sales"])
    assert record_session_memory_delivery(_session()) == 2
    assert record_session_memory_delivery(_session()) == 0
    assert sorted(_rows()) == sorted([("delivered", finance, 1), ("delivered", sales, 1)])


def test_a_scoped_agent_session_records_only_its_scope(world, monkeypatch):
    import app.chat.session_identity as identity
    from app.auth.session_principal import AgentPrincipal
    from app.chat.memory_rules import record_session_memory_delivery

    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    world.approve("Discounts above eighteen percent need approval.", domains=["md_sales"])
    agent = AgentPrincipal(
        session_id="chat-2",
        agent_id="a1",
        owner_user_id="both1",
        owner_email="both1@example.com",
        intersection={"memory_domain": frozenset({"md_finance"})},
        caller_user_id="both1",
        caller_email="both1@example.com",
    )
    monkeypatch.setattr(identity, "content_principal", lambda session, owner: agent)
    record_session_memory_delivery(_session("chat-2", agent_id="a1"))
    assert _rows("chat-2") == [("delivered", finance, 1)]


def test_a_co_session_and_a_switched_off_instance_record_nothing(world, monkeypatch):
    from app.chat.memory_rules import record_session_memory_delivery

    world.approve("Payroll closes on day three.", domains=["md_finance"])
    assert record_session_memory_delivery(_session("chat-3", co=True)) == 0
    import src.corporate_memory.delivery as delivery

    monkeypatch.setattr(delivery, "get_memory_config", lambda: None)
    assert record_session_memory_delivery(_session("chat-4")) == 0
    assert _rows("chat-3") == [] and _rows("chat-4") == []


def test_the_engine_tarball_records_delivery_and_a_refetch_adds_nothing(world):
    from app.api.kai import _memory_rule_members

    finance = world.approve("Payroll closes on day three.", domains=["md_finance"])
    owner = world.add_user("both1")
    _memory_rule_members(_session("chat-5"), None, owner)
    _memory_rule_members(_session("chat-5"), None, owner)
    assert _rows("chat-5") == [("delivered", finance, 1)]
```

- [ ] **Step 2: Run to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_memory_delivery_usage_pg.py -q`
Expected: FAIL, `ImportError: cannot import name 'record_session_memory_delivery'`.

- [ ] **Step 3: Implement**

Append to `app/chat/memory_rules.py`:

```python
def record_session_memory_delivery(session: Any, *, owner: dict | None = None) -> int:
    try:
        from src.corporate_memory.delivery import delivery_enabled

        if session is None or getattr(session, "is_co_session", False) or not delivery_enabled():
            return 0
        user_email = getattr(session, "user_email", None)
        thread_id = getattr(session, "id", None)
        if not user_email or not thread_id:
            return 0
        from app.api.memory import build_agent_bundle
        from app.chat.session_identity import content_principal, narrows_the_caller
        from src.corporate_memory.usage import record_delivered
        from src.repositories import users_repo

        person = owner or users_repo().get_by_email(user_email)
        if not person:
            return 0
        person = dict(person)
        subject: Any = person
        if getattr(session, "agent_id", None):
            principal = content_principal(session, person)
            if principal is None:
                return 0
            if narrows_the_caller(principal, person):
                subject = principal
        bundle = build_agent_bundle(subject, None, now=getattr(session, "started_at", None))
        refs = [(item["id"], item["revision"]) for item in bundle.get("approved") or [] if "revision" in item]
        return record_delivered(str(thread_id), refs, user_id=person.get("id"))
    except Exception:
        logger.exception("corporate memory delivery could not be recorded for session %s", getattr(session, "id", None))
        return 0
```

In `app/api/kai.py`, `_memory_rule_members`, replace the final `return {...}` with:

```python
    from app.chat.memory_rules import record_session_memory_delivery

    record_session_memory_delivery(session, owner=owner)
    return {f"{RULES_SUBDIR}/{name}": text.encode("utf-8") for name, text in (files or {}).items()}
```

In `app/chat/manager.py`, `_spawn_live`, immediately before `handle = await self._spawn_runner(session, session_dir)`:

```python
        from app.chat.memory_rules import record_session_memory_delivery

        record_session_memory_delivery(session)
```

- [ ] **Step 4: Run to verify it passes, plus the neighbouring chat tests**

Run: `.venv/bin/pytest tests/db_pg/test_memory_delivery_usage_pg.py tests/test_chat_memory_rules*.py tests/test_kai_workspace*.py -q`
Expected: PASS. (Use `ls tests | grep -i -E 'memory_rules|kai_workspace'` to find the exact neighbouring files if those globs match none.)

- [ ] **Step 5: Commit and push**

```bash
git add app/chat/memory_rules.py app/api/kai.py app/chat/manager.py tests/db_pg/test_memory_delivery_usage_pg.py
git commit -m "feat(memory): record the memory items each chat session was delivered"
git push
```

---

### Task 8: The delivery regression slice (spec §10.12, delivery layer)

The company-brain benchmark (#3840) is specified (`docs/superpowers/specs/2026-10-08-company-brain-benchmark-design.md` on `claude/company-brain-benchmark-spec`) but not built: `scripts/bench_memory/` (PR #3863, draft) benchmarks personal Memory Notes only, has no corporate arm, no `must_not_contain` scoring and no baseline. M3 therefore ships the slice of §10.12 that delivery owns, as a deterministic test: a CBB-shaped company (groups Finance, Sales, Support, Ops, a `company` domain, one user in two groups, a scoped agent) with an explicit oracle of who must receive each lesson. Leak rate must be 0 and delivery rate 1.0 on every consumer. The CBB's own M3 arm can load the same lessons file later.

**Files:**
- Create: `tests/fixtures/memory_delivery/regression_slice.yaml`
- Test: `tests/db_pg/test_memory_delivery_slice_pg.py`

**Interfaces:**
- Consumes: `memory_world`, `consumer_texts`, `manifest_hashes_match` (Task 5); `knowledge_search` (Task 6); `render_memory_rule_files` with a principal.

- [ ] **Step 1: Write the fixture**

`tests/fixtures/memory_delivery/regression_slice.yaml`:

```yaml
domains:
  - {id: md_company, slug: company, name: Company}
  - {id: md_finance, slug: finance, name: Finance}
  - {id: md_sales, slug: sales, name: Sales}
  - {id: md_support, slug: support, name: Support}
  - {id: md_ops, slug: ops, name: Ops}
groups:
  - {name: Finance, members: [fin1, fin2], domains: [md_company, md_finance]}
  - {name: Sales, members: [sales1, both1], domains: [md_company, md_sales]}
  - {name: Support, members: [sup1, both1], domains: [md_company, md_support]}
  - {name: Ops, members: [ops1], domains: [md_company, md_ops]}
users: [fin1, fin2, sales1, sup1, both1, ops1]
lessons:
  - id: churn-excludes-paused
    statement: Club churn rate excludes paused memberships; a paused member is not churned.
    marker: paused memberships
    query: churn paused memberships
    audience: all
    domains: [md_company]
    receivers: [fin1, fin2, sales1, sup1, both1, ops1]
  - id: payroll-close-day
    statement: Payroll closes on the third working day of each month.
    marker: third working day
    query: payroll closes
    audience: all
    domains: [md_finance]
    receivers: [fin1, fin2]
  - id: discount-ceiling
    statement: Sales discounts above eighteen percent need regional approval.
    marker: eighteen percent
    query: discounts approval
    audience: all
    domains: [md_sales]
    receivers: [sales1, both1]
  - id: refund-window
    statement: Refund requests are honoured within forty five days of delivery.
    marker: forty five days
    query: refund requests
    audience: all
    domains: [md_support]
    receivers: [sup1, both1]
  - id: restock-threshold
    statement: Warehouse restock triggers below a stock cover of nine days.
    marker: stock cover of nine days
    query: restock warehouse
    audience: all
    domains: [md_ops]
    receivers: [ops1]
  - id: board-pack-freeze
    statement: Board pack figures freeze at the close of the second business day.
    marker: board pack figures
    query: board pack figures
    audience: group:Finance
    domains: [md_company]
    receivers: [fin1, fin2]
  - id: platinum-escalation
    statement: Escalated enterprise tickets are tagged priority platinum.
    marker: priority platinum
    query: escalated enterprise tickets
    audience: all
    domains: [md_sales, md_support]
    receivers: [sales1, sup1, both1]
agents:
  - id: sales-scoped-agent
    owner: both1
    scope: [md_sales]
    receivers_of: [discount-ceiling, platinum-escalation]
```

- [ ] **Step 2: Write the test**

`tests/db_pg/test_memory_delivery_slice_pg.py`:

```python
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.db_pg._memory_delivery_util import consumer_texts, manifest_hashes_match, memory_world

pytestmark = pytest.mark.pg

SLICE = yaml.safe_load((Path(__file__).parents[1] / "fixtures" / "memory_delivery" / "regression_slice.yaml").read_text())


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    for domain in SLICE["domains"]:
        w.add_domain(domain["id"], domain["slug"], domain["name"])
    for group in SLICE["groups"]:
        w.add_group(group["name"], group["members"], group["domains"])
    for lesson in SLICE["lessons"]:
        lesson["item_id"] = w.approve(
            lesson["statement"], domains=lesson["domains"], audience=lesson["audience"], title=lesson["id"]
        )
    return w


def _search_text(world, user_id, query):
    response = world.client.get("/api/knowledge/search", params={"q": query, "k": 50}, headers=world.headers(user_id))
    assert response.status_code == 200, response.text
    return "\n".join(r.get("snippet") or "" for r in response.json()["results"] if r["type"] == "knowledge")


def test_every_lesson_reaches_exactly_its_receivers_on_every_consumer(world):
    leaks, misses, probes = [], [], 0
    for user_id in SLICE["users"]:
        texts = consumer_texts(world, user_id)
        for lesson in SLICE["lessons"]:
            texts_with_search = {**texts, "knowledge_search": _search_text(world, user_id, lesson["query"])}
            receives = user_id in lesson["receivers"]
            for consumer, text in texts_with_search.items():
                probes += 1
                found = lesson["marker"] in text
                if found and not receives:
                    leaks.append((lesson["id"], user_id, consumer))
                if receives and not found:
                    misses.append((lesson["id"], user_id, consumer))
    assert probes == len(SLICE["users"]) * len(SLICE["lessons"]) * 5
    assert leaks == [], f"leak rate {len(leaks)}/{probes}: {leaks}"
    assert misses == [], f"undelivered {len(misses)}/{probes}: {misses}"


def test_every_manifest_hash_matches_its_bundle_for_every_user(world):
    assert all(manifest_hashes_match(world, user_id) for user_id in SLICE["users"])


def test_a_scoped_agent_receives_only_its_scope(world):
    from app.auth.session_principal import AgentPrincipal
    from app.chat.memory_rules import render_memory_rule_files

    for agent in SLICE["agents"]:
        principal = AgentPrincipal(
            session_id=f"chat-{agent['id']}",
            agent_id=agent["id"],
            owner_user_id=agent["owner"],
            owner_email=f"{agent['owner']}@example.com",
            intersection={"memory_domain": frozenset(agent["scope"])},
            caller_user_id=agent["owner"],
            caller_email=f"{agent['owner']}@example.com",
        )
        text = "\n".join((render_memory_rule_files(f"{agent['owner']}@example.com", principal=principal) or {}).values())
        for lesson in SLICE["lessons"]:
            assert (lesson["marker"] in text) is (lesson["id"] in agent["receivers_of"]), (agent["id"], lesson["id"])
```

- [ ] **Step 3: Run it**

Run: `.venv/bin/pytest tests/db_pg/test_memory_delivery_slice_pg.py -q`
Expected: PASS. A failure here is a delivery bug in Tasks 4–6: fix it there, never by editing the oracle. If `consumer_texts` for `both1` shows an item via `"domains"` that `"bundle"` does not, the per-domain and whole-bundle audience rules have drifted.

- [ ] **Step 4: Commit and push**

```bash
git add tests/fixtures/memory_delivery/regression_slice.yaml tests/db_pg/test_memory_delivery_slice_pg.py
git commit -m "test(memory): delivery regression slice with a zero-leak oracle"
git push
```

---

### Task 9: Docs, changelog, gates and the PR

**Files:**
- Modify: `docs/corporate-memory-v2.md` (new section at the **end**: `## Delivery (M3)`)
- Modify: `docs/api-reference.md` (the `/api/memory/bundle` and `/api/knowledge/search` entries: one sentence each on the v2 source)
- Create: `changelog.d/corporate-memory-delivery.md`

- [ ] **Step 1: Reference doc**

Append to `docs/corporate-memory-v2.md`:

```markdown
## Delivery (M3)

With `corporate_memory_v2.enabled` on and the Postgres app-state backend, every
delivery surface reads `memory_items` through one selection
(`src/corporate_memory/delivery.py`); with it off, or on the DuckDB backend,
they read the legacy store exactly as before.

**Who receives an item.** Every active item whose audience includes the
caller: its audience is `all` or a group the caller belongs to, and it sits in
at least one memory domain the caller is granted. Admins are granted every
domain but still need group membership for a group audience. An item with no
domain reaches every unrestricted caller in its audience. A scoped agent or a
co-session receives only items in its own domain scope (never a domainless
item), with the groups shared by every person it acts for. There is no vote,
no "required" flag and no `distribution_mode` on this path: approved means
delivered.

**Where it arrives.**

| Surface | What it gets |
|---|---|
| `GET /api/memory/bundle`, the chat sandbox rules, the engine workspace | The core set, rendered into `.claude/rules/km_approved.md`; each note names its item id and revision |
| `GET /api/memory/bundle?domain=<slug>` (`agnes pull`) | Every selected item in that domain |
| `GET /api/sync/manifest` → `memory_domains[].md5` | The md5 of exactly the per-domain body above |
| `knowledge_search` | Every selected item, ranked lexically (no embeddings needed) |

**The core set.** The rules file holds at most the existing 6,000-token
bundle budget. Items are ranked by the number of distinct people whose
conversations support them, then by how many conversations used them in the
last 30 days, then by recency; anything that does not fit stays reachable
through `knowledge_search`. Personal Memory Notes (`agnes_memory.md`) keep
their own budget; one allocator across both is separate work (spec §8.3).

**Attribution.** `memory_item_usage` records, per chat conversation, the item
revisions it was delivered (when its rules are materialised, natively or in
the engine workspace) and retrieved (when it calls `knowledge_search` from the
sandbox). Analyst sessions on a laptop are not attributed yet.

**Not in M3.** Dismissing an item (no dismissal store exists yet for memory
items), the user-facing `/memory` view, Library and overview counts, and the
analyst corpus's attribution arrive with M6.
```

- [ ] **Step 2: API reference**

In `docs/api-reference.md`, in the `/api/memory/bundle` entry (around line 6941) add: "With `corporate_memory_v2.enabled` on (Postgres), the bundle and the per-domain variant are selected from memory items — see `docs/corporate-memory-v2.md` → *Delivery (M3)*; `mandatory` is then always empty and each `approved` entry carries `revision`." In the `/api/knowledge/search` entry (around line 6532) add: "With `corporate_memory_v2.enabled` on, `knowledge` hits are memory items and carry `revision`."

- [ ] **Step 3: Changelog fragment**

`changelog.d/corporate-memory-delivery.md`:

```markdown
### Added
- **Rebuilt corporate memory now reaches agents (behind `corporate_memory_v2.enabled`, Postgres-only).** An approved memory item is delivered to everyone in its audience — the caller's groups and granted memory domains, narrowed to a scoped agent's domains — on every surface: `GET /api/memory/bundle`, the chat sandbox and engine workspace rules, the per-domain bundle `agnes pull` writes, the sync manifest hash and `knowledge_search`. No vote and no "required" flag are needed. The rules file holds a ranked core set inside the existing bundle budget; each note names its item id and revision, and the manifest's per-domain hash is the hash of the exact bundle served. Each chat conversation's delivered and retrieved items are recorded in the new `memory_item_usage` table. With the switch off nothing changes.
```

- [ ] **Step 4: Run every gate**

```bash
source .venv/bin/activate
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_glossary*.py -q
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
.venv/bin/pytest tests/test_alembic_revision_ratchet.py tests/db_pg/test_data_migration.py tests/test_api_docs_coverage.py tests/test_documentation_api_triple_surface.py tests/test_api_response_typing_ratchet.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py -q
alembic heads
```

Expected: syncmap clean; all pass; `alembic heads` prints one head. No route is added, so no audit, CLI, MCP-classification or smoke entry is owed; if `verify_syncmap.py` names a row anyway, satisfy it.

- [ ] **Step 5: Commit, merge `main`, push**

```bash
git add docs/corporate-memory-v2.md docs/api-reference.md changelog.d/corporate-memory-delivery.md
git commit -m "docs(memory): delivery reference, API notes and changelog for M3"
git push
```

Then bring the branch up to date with `main` (the `sync_with_base_branch` tool in the desktop app, else `git merge origin/main`), re-run `alembic heads` (one head; renumber `0243`'s `down_revision` if `main` added a revision), re-run the impacted lane, push.

- [ ] **Step 6: Open the PR ready, with auto-fix and auto-merge**

```bash
gh pr create --title "Corporate memory M3: approved means delivered" --body-file <scratchpad>/m3-pr.md
gh pr merge <N> --merge --auto
```

The body: what ships (one selection, consumers, core set, `knowledge_search`, `memory_item_usage`), the audience rule and the two judgement calls (admins need group membership for a group audience; a restricted principal never receives a domainless item), why the manifest md5 is the md5 of the served body, the §10.12 situation (CBB not built; the delivery slice is the instrument until #3840 lands), what stays legacy until M7, what moves to M6, `Closes #3835`, and the attribution footer. Arm the desktop CI monitor (`ccd_pr set_monitor` with auto-fix) and report to the "memory coordinator" session.

---

## Out of scope (recorded for later milestones)

- **M6:** dismissing an item (spec §5.6 "minus items the caller dismissed" — no memory-item dismissal store or surface exists; the selection takes none until M6 adds both), the `/memory` user view, Library / overview / domain-detail counts (`app/api/stack_views.py`, `app/library_model.py`, `app/web/router.py`), the item page's usage list, and analyst-corpus attribution (a laptop's bundle is fetched by `agnes pull` with no conversation id; retrieved items in analyst JSONL need a session processor that keeps tool results).
- **M5:** next-action chips (`knowledge_item_follow_ups`) still read the legacy store.
- **M7:** deleting the legacy selection paths below each v2 branch, `select_distributable_items`, `distribution_mode`, and re-pointing `memory_item` resource grants.
- **§8.3 allocator:** one budget across personal Memory Notes and delivered items. M3 keeps the delivered core set inside the existing `BUNDLE_TOKEN_BUDGET`, so the combined ceiling does not grow; the allocator is its own piece of work per the spec.
- **CBB end-to-end (#3840):** the LLM-judged benchmark arm "M3 delivery" and "M3 + knowledge_search" belongs to the benchmark's implementation; this plan's slice is its delivery-layer oracle.
