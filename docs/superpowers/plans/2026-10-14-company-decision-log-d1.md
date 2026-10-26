# Company decision log D1: the Decision Log, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person with Decision Rights on a memory domain can record, confirm, supersede, retire and reaffirm Company Decisions. They can do this over REST, the CLI and the web, and agents can read active decisions through two MCP tools.

**Architecture:**
- **Store.** A new Postgres-only table `company_decisions`, reached through `company_decisions_repo()`. The repository owns every state transition atomically, with row locks.
- **Service.** `src/company_decisions/` owns rights, visibility and notifications.
- **Rights.** These come from a new `decision_domain` grant. Visibility reuses corporate memory's delivery audience (`audience_for`).
- **Surfaces.** A thin FastAPI router `/api/decisions` sits behind the `company_decisions` switch. The CLI and MCP tools are pure REST callers.

**Tech stack:** FastAPI, SQLAlchemy 2 Core + Alembic (Postgres), Typer, httpx, React (TanStack Router/Query, openapi-fetch), pytest with the `pg_engine` fixtures.

**Spec:** `docs/superpowers/specs/2026-10-14-company-decision-log-design.md` (§5, §7.1, §11, §12, §13, §14, §18 row D1). Read §5.2 and §14 before Task 4.

## Global Constraints

- PG-only app state. There is no DuckDB sibling, and repositories are registered with only the `PG` backend. On DuckDB every route answers the typed `501 requires_postgres_backend` (automatic via `RequiresPostgresBackend`).
- **No comments in code.** Added lines carry no `#` comments, banners or TODOs. Only docstrings consumed at runtime are allowed: FastAPI route docstrings, MCP tool docstrings and Typer command docstrings.
- **Configuration is runtime-resolved.** The switch `company_decisions` (config keys `("company_decisions", "enabled")`, default off) is read on every call. No environment variable, Terraform or secret is added.
- **Recording, confirming, editing, superseding, retiring, reaffirming and rejecting** require `require_person_credential`. Agent sessions, chat-scoped tokens and service accounts are refused.
- **Confirming** requires caller == `decided_by_user_id`. There is no admin or recorder override.
- **Pending and rejected rows** are never returned by MCP tools and never shown to someone who is not a party (recorder or decider) or an owner of the domain.
- **Field bounds:** `title` ≤ 200, `statement` ≤ 2,000, `rationale` ≤ 4,000, `source_refs` ≤ 20.
- **Audit:** every mutation is audited through `log_safe`. Every route and MCP tool declares its audit posture in `src/audit_posture.py`.
- **Tests:** only basic coverage (main use case, one refusal, one boundary), security properties (exception 2), and supersession atomicity (exception 3). Do not test copy, markup or lists. Use the PG test pattern of `tests/db_pg/test_certification_requests_api.py`.
- **Shipped files carry no customer names.** Use placeholders (`Finance`, `example.com`).
- **Two PRs.**
  - **D1a** covers Tasks 1–8: backend, CLI, MCP and docs.
  - **D1b** covers Tasks 9–12: web and user documentation.
  - Each PR carries `Refs TEAG-293` and a `changelog.d/` fragment.

## Review Focus

1. **A pending successor of a decision that is then retired or superseded.** Retiring must reject the pending successor in the same transaction. A later confirm answers `409 predecessor_not_active` and must never revive authority (spec §5.2). Tested in Task 5.
2. **A decision recorded naming a decider who has no Decision Rights, or who is the caller's own id.** The first is refused with `422 decider_lacks_decision_rights`. The second is simply active. Tested in Task 5.
3. **An agent or chat-scoped token calling a mutating route.** It gets 403 from `require_person_credential`, even when its owner is an admin. Tested in Task 5.
4. **A reader outside the domain's audience asking for a decision by id.** They get 404 `decision_not_found` (not 403), so the decision's existence is not leaked. Tested in Task 5.
5. **A naive `decided_at`.** A client may send `decided_at` without a timezone. It is treated as UTC; a value more than 5 minutes in the future is refused with `422 decided_at_in_future`. Covered by the service code in Task 5 (`_aware`); there is no separate test, because it is a boundary of one field.

---

## Part A: PR D1a (backend, CLI, MCP)

Branch: `feat/company-decisions-d1a`, made with `git switch -c feat/company-decisions-d1a --no-track origin/main`. Push with `git push -u origin HEAD:refs/heads/feat/company-decisions-d1a`.

### Task 1: Switch, config key and router gate

**Files:**
- Modify: `app/switches.py` (add a `Switch` next to `corporate_memory_v2`, around line 544)
- Modify: `app/instance_config.py` (add the getter next to `get_metric_governance_enabled`, around line 2727)
- Modify: `app/api/admin.py` (`_SECTION_BASELINE_EFFECT` around line 2932, `_KNOWN_FIELDS` around line 3243)
- Modify: `app/api/server_config_layout.py` (add one layout entry)

**Interfaces:**
- Produces: `app.instance_config.get_company_decisions_enabled() -> bool`

- [ ] **Step 1: Add the switch** in `app/switches.py`, right after the `corporate_memory_v2` entry:

```python
    Switch(
        name="company_decisions",
        config_keys=("company_decisions", "enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "The company decision log: binding decisions recorded by people with decision rights on a "
            "memory domain and delivered to agents as authority. Postgres-only. While off, the decision "
            "API answers 404 and its MCP tools are hidden."
        ),
    ),
```

- [ ] **Step 2: Add the getter** in `app/instance_config.py`, directly below `get_metric_governance_enabled`:

```python
def get_company_decisions_enabled() -> bool:
    return feature_enabled("company_decisions", "enabled", default=False)
```

- [ ] **Step 3: Classify the section and declare the key** in `app/api/admin.py`.
  - In `_SECTION_BASELINE_EFFECT`, add `"company_decisions": "live",` next to `"corporate_memory_v2": "live",`.
  - In `_KNOWN_FIELDS`, add:

```python
    "company_decisions": {
        "enabled": {
            "kind": "bool",
            "default": _flag_default("company_decisions", "enabled", False),
            "hint": "Turn on the company decision log. Postgres-only.",
        },
    },
```

- [ ] **Step 4: Add the layout entry** in `app/api/server_config_layout.py`, next to the `corporate_memory_v2.*` entries:

```python
    "company_decisions.enabled": {
        "label": "Company decision log",
        "area": "knowledge",
        "group": "Company decisions",
        "tier": "basic",
        "help": "Lets people with decision rights record binding company decisions that every agent follows.",
    },
```

- [ ] **Step 5: Run the config guards**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/ -q -k "server_config or switches or switch_registry" -n 4`
Expected: PASS. A failure names the registry that still lacks the key. Add it there the same way the `corporate_memory_v2` key is added, then rerun.

- [ ] **Step 6: Commit**

```bash
git add app/switches.py app/instance_config.py app/api/admin.py app/api/server_config_layout.py
git commit -m "Add the company_decisions switch"
```

### Task 2: Migration and model

**Files:**
- Create: `migrations/versions/0296_company_decisions.py`
- Create: `migrations/shipped/0296_company_decisions` (empty)
- Modify: `migrations/HEAD`
- Create: `src/models/company_decisions.py`
- Modify: `src/models/__init__.py` (import plus `__all__`)

**Interfaces:**
- Produces: the `CompanyDecision` model (`src.models.company_decisions.CompanyDecision`) and the table `company_decisions`.

- [ ] **Step 1: Check the head.** Run `cat migrations/HEAD`. If it is not `0295_sharepoint_freshness`, use that value as `down_revision` and the next number as the revision id. After any later merge of `main`, run `python3 scripts/dev/renumber_migration.py --base origin/main`.

- [ ] **Step 2: Write the migration** `migrations/versions/0296_company_decisions.py`:

```python
"""company decisions: the decision log of binding organizational decisions

Revision ID: 0296_company_decisions
Revises: 0295_sharepoint_freshness
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0296_company_decisions"
down_revision: str | Sequence[str] | None = "0295_sharepoint_freshness"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "company_decisions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("domain_id", sa.String(), sa.ForeignKey("memory_domains.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("decided_by_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_by_name", sa.Text(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_by", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_by", sa.String(), nullable=True),
        sa.Column("reject_note", sa.Text(), nullable=True),
        sa.Column("supersedes_id", sa.String(), sa.ForeignKey("company_decisions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_by", sa.String(), nullable=True),
        sa.Column("retire_reason", sa.Text(), nullable=True),
        sa.Column("review_by", sa.Date(), nullable=True),
        sa.Column("reaffirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reaffirmed_by", sa.String(), nullable=True),
        sa.Column("request_id", sa.String(), nullable=True),
        sa.Column("question_key", sa.Text(), nullable=True),
        sa.Column("source_refs", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'superseded', 'retired', 'rejected')",
            name="ck_company_decisions_status",
        ),
    )
    op.create_index("ix_company_decisions_domain_status", "company_decisions", ["domain_id", "status"])
    op.create_index("ix_company_decisions_question_key", "company_decisions", ["question_key"])
    op.create_index(
        "uq_company_decisions_one_successor",
        "company_decisions",
        ["supersedes_id"],
        unique=True,
        postgresql_where=sa.text("supersedes_id IS NOT NULL AND status <> 'rejected'"),
    )


def downgrade() -> None:
    op.drop_index("uq_company_decisions_one_successor", table_name="company_decisions")
    op.drop_index("ix_company_decisions_question_key", table_name="company_decisions")
    op.drop_index("ix_company_decisions_domain_status", table_name="company_decisions")
    op.drop_table("company_decisions")
```

- [ ] **Step 3: Write the model** `src/models/company_decisions.py`. It must match the migration column for column:

```python
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class CompanyDecision(Base):
    __tablename__ = "company_decisions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("memory_domains.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(String, nullable=False)
    decided_by_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_by_name: Mapped[str] = mapped_column(Text, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_by: Mapped[str | None] = mapped_column(String, nullable=True)
    reject_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    supersedes_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("company_decisions.id", ondelete="SET NULL"), nullable=True
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_by: Mapped[str | None] = mapped_column(String, nullable=True)
    retire_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_by: Mapped[date | None] = mapped_column(Date, nullable=True)
    reaffirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reaffirmed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String, nullable=True)
    question_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_refs: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'active', 'superseded', 'retired', 'rejected')",
            name="ck_company_decisions_status",
        ),
        Index("ix_company_decisions_domain_status", "domain_id", "status"),
        Index("ix_company_decisions_question_key", "question_key"),
        Index(
            "uq_company_decisions_one_successor",
            "supersedes_id",
            unique=True,
            postgresql_where=text("supersedes_id IS NOT NULL AND status <> 'rejected'"),
        ),
    )
```

- [ ] **Step 4: Register the model.** In `src/models/__init__.py`:
  - add `from src.models.company_decisions import CompanyDecision` in alphabetical position among the imports;
  - add `"CompanyDecision",` to `__all__` in alphabetical position.

- [ ] **Step 5: Head and shipped marker**

```bash
echo 0296_company_decisions > migrations/HEAD
touch migrations/shipped/0296_company_decisions
```

- [ ] **Step 6: Run the migration and schema guards**

Run: `.venv/bin/pytest tests/test_alembic_revision_ratchet.py tests/db_pg -q -k "schema or alembic or model" -n 4`
Expected: PASS. A model/migration drift test names the column that differs; fix it in whichever file is wrong.

- [ ] **Step 7: Commit**

```bash
git add migrations/ src/models/company_decisions.py src/models/__init__.py
git commit -m "Add the company_decisions table"
```

### Task 3: The `decision_domain` resource type

**Files:**
- Modify: `app/resource_types.py` (enum around line 55, a blocks function near `_memory_domain_curation_blocks` around line 478, the spec near line 1299)
- Modify: `src/grant_scopes.py:68-70` (`SCOPE_WITHHELD_TYPES`)
- Modify: `app/web/static/js/admin_access.js:504-510` (the mirrored withheld set)
- Modify: `tests/test_resource_type_families.py:35` (`EXPECTED`)
- Modify: `docs/RBAC.md` (the resource type list, near line 768) and `docs/api-reference.md` (`withheld_types`, near line 538)

**Interfaces:**
- Produces: `ResourceType.DECISION_DOMAIN` with value `"decision_domain"`, whose `resource_id` is a memory domain id.

- [ ] **Step 1: Enum.** Below `MEMORY_DOMAIN_CURATION = "memory_domain_curation"`, add `DECISION_DOMAIN = "decision_domain"`.

- [ ] **Step 2: Blocks function**, directly after `_memory_domain_curation_blocks`:

```python
def _decision_domain_blocks() -> list[Block]:
    from src.repositories import memory_domains_repo

    rows = memory_domains_repo().list(limit=_GRANT_PROJECTION_LIMIT)
    if not rows:
        return []
    return [
        {
            "id": "decision_domain",
            "name": "Decision rights",
            "items": [
                {
                    "resource_id": r["id"],
                    "name": f"Decide for {r['name']}",
                    "category": "decision_domain",
                    "description": "Record, confirm, supersede and retire company decisions in this domain.",
                    "slug": r.get("slug"),
                }
                for r in rows
            ],
        }
    ]
```

- [ ] **Step 3: Spec registration**, right after the `MEMORY_DOMAIN_CURATION` spec:

```python
    ResourceType.DECISION_DOMAIN: ResourceTypeSpec(
        key=ResourceType.DECISION_DOMAIN,
        family=ResourceFamily.KNOWLEDGE,
        display_name="Decision rights",
        description=(
            "Who may record, supersede and retire company decisions for a memory domain. Curating a "
            "domain's knowledge does not grant this. With no grant only admins decide."
        ),
        id_format="<memory_domain_id>",
        list_blocks=_decision_domain_blocks,
    ),
```

- [ ] **Step 4: Withhold it from Everyone.**
  - Add `"decision_domain"` to `SCOPE_WITHHELD_TYPES` in `src/grant_scopes.py`.
  - Add the same string to the mirrored set in `app/web/static/js/admin_access.js`.
  - Add `ResourceType.DECISION_DOMAIN: ResourceFamily.KNOWLEDGE,` to `EXPECTED` in `tests/test_resource_type_families.py`.
  - Add `decision_domain` wherever `memory_domain_curation` is listed in `docs/RBAC.md` and in `docs/api-reference.md` `withheld_types`.

- [ ] **Step 5: Run the RBAC guards**

Run: `.venv/bin/pytest tests/test_resource_type_families.py tests/ -q -k "resource_type or grant_scope or withheld" -n 4`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add app/resource_types.py src/grant_scopes.py app/web/static/js/admin_access.js tests/test_resource_type_families.py docs/RBAC.md docs/api-reference.md
git commit -m "Add the decision_domain grant"
```

### Task 4: Repository with atomic transitions

**Files:**
- Create: `src/repositories/company_decisions_pg.py`
- Modify: `src/repositories/__init__.py` (`_REGISTRY` entry, factory function, `__all__`)

**Interfaces:**
- Produces, in `src.repositories.company_decisions_pg`:
  - constants `PENDING`, `ACTIVE`, `SUPERSEDED`, `RETIRED`, `REJECTED`, `STATUSES`, `EDITABLE_FIELDS`;
  - `class DecisionStateError(Exception)` with `.code: str`;
  - `def new_decision_id() -> str`.
- Produces `CompanyDecisionsPgRepository`, with these methods:
  - `get(decision_id) -> dict | None`
  - `list_visible(*, statuses, domain_id, q, limit, offset, admin, reach_domain_ids, reach_domainless, owned_domain_ids, party_user_id) -> list[dict]`
  - `insert(row) -> dict`
  - `insert_pending_successor(row) -> dict`
  - `insert_superseding(row) -> tuple[dict, list[dict]]`
  - `confirm(decision_id) -> dict`
  - `reject(decision_id, *, actor_id, note) -> dict`
  - `retire(decision_id, *, actor_id, reason) -> tuple[dict, list[dict]]`
  - `reaffirm(decision_id, *, actor_id, review_by) -> dict`
  - `update_fields(decision_id, fields) -> dict`
- Produces `src.repositories.company_decisions_repo()`.
- Error codes raised: `decision_not_found`, `not_pending`, `not_active`, `predecessor_not_active`, `successor_exists`.

This task has no test of its own. The transitions are exercised end to end through the API in Task 5, which is the cheapest real level.

- [ ] **Step 1: Write the repository** `src/repositories/company_decisions_pg.py`:

```python
from __future__ import annotations

import secrets
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.models.company_decisions import CompanyDecision

PENDING = "pending"
ACTIVE = "active"
SUPERSEDED = "superseded"
RETIRED = "retired"
REJECTED = "rejected"
STATUSES = (PENDING, ACTIVE, SUPERSEDED, RETIRED, REJECTED)
EDITABLE_FIELDS = frozenset({"title", "rationale", "review_by"})


class DecisionStateError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def new_decision_id() -> str:
    return "dec_" + secrets.token_hex(8)


def _like(q: str) -> str:
    escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class CompanyDecisionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._t = CompanyDecision.__table__

    def _one(self, conn: Connection, decision_id: str, *, lock: bool = False) -> dict[str, Any] | None:
        stmt = sa.select(self._t).where(self._t.c.id == decision_id)
        if lock:
            stmt = stmt.with_for_update()
        row = conn.execute(stmt).mappings().first()
        return dict(row) if row else None

    def _require(self, conn: Connection, decision_id: str, status: str) -> dict[str, Any]:
        row = self._one(conn, decision_id, lock=True)
        if row is None:
            raise DecisionStateError("decision_not_found")
        if row["status"] != status:
            raise DecisionStateError("not_pending" if status == PENDING else "not_active")
        return row

    def _update(self, conn: Connection, decision_id: str, **values: Any) -> dict[str, Any]:
        stmt = (
            sa.update(self._t)
            .where(self._t.c.id == decision_id)
            .values(updated_at=sa.func.now(), **values)
            .returning(*self._t.c)
        )
        return dict(conn.execute(stmt).mappings().one())

    def _insert(self, conn: Connection, row: dict[str, Any]) -> dict[str, Any]:
        return dict(conn.execute(sa.insert(self._t).values(**row).returning(*self._t.c)).mappings().one())

    def _reject_pending_successors(self, conn: Connection, predecessor_id: str, note: str) -> list[dict[str, Any]]:
        stmt = (
            sa.update(self._t)
            .where(self._t.c.supersedes_id == predecessor_id, self._t.c.status == PENDING)
            .values(status=REJECTED, rejected_at=sa.func.now(), reject_note=note, updated_at=sa.func.now())
            .returning(*self._t.c)
        )
        return [dict(r) for r in conn.execute(stmt).mappings()]

    def get(self, decision_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            return self._one(conn, decision_id)

    def list_visible(
        self,
        *,
        statuses: Sequence[str],
        domain_id: str | None,
        q: str | None,
        limit: int,
        offset: int,
        admin: bool,
        reach_domain_ids: Iterable[str] | None,
        reach_domainless: bool,
        owned_domain_ids: Iterable[str],
        party_user_id: str | None,
    ) -> list[dict[str, Any]]:
        t = self._t
        stmt = sa.select(t).where(t.c.status.in_(list(statuses)))
        if domain_id is not None:
            stmt = stmt.where(t.c.domain_id == domain_id)
        if q and q.strip():
            like = _like(q)
            stmt = stmt.where(sa.or_(t.c.title.ilike(like, escape="\\"), t.c.statement.ilike(like, escape="\\")))
        if not admin:
            reach: list[Any] = []
            if reach_domain_ids is None:
                reach.append(t.c.domain_id.is_not(None))
            else:
                reach.append(t.c.domain_id.in_(list(reach_domain_ids)))
            if reach_domainless:
                reach.append(t.c.domain_id.is_(None))
            visible = [sa.and_(t.c.status == ACTIVE, sa.or_(*reach))]
            owned = list(owned_domain_ids)
            if owned:
                visible.append(t.c.domain_id.in_(owned))
            if party_user_id:
                visible.append(
                    sa.and_(
                        t.c.status.in_([PENDING, REJECTED]),
                        sa.or_(t.c.recorded_by == party_user_id, t.c.decided_by_user_id == party_user_id),
                    )
                )
            stmt = stmt.where(sa.or_(*visible))
        stmt = stmt.order_by(t.c.decided_at.desc(), t.c.id).limit(limit).offset(offset)
        with self._engine.connect() as conn:
            return [dict(r) for r in conn.execute(stmt).mappings()]

    def insert(self, row: dict[str, Any]) -> dict[str, Any]:
        with self._engine.begin() as conn:
            return self._insert(conn, row)

    def insert_pending_successor(self, row: dict[str, Any]) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._require(conn, row["supersedes_id"], ACTIVE)
            taken = conn.execute(
                sa.select(self._t.c.id).where(
                    self._t.c.supersedes_id == row["supersedes_id"], self._t.c.status != REJECTED
                )
            ).first()
            if taken is not None:
                raise DecisionStateError("successor_exists")
            return self._insert(conn, row)

    def insert_superseding(self, row: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with self._engine.begin() as conn:
            predecessor_id = row["supersedes_id"]
            self._require(conn, predecessor_id, ACTIVE)
            rejected = self._reject_pending_successors(conn, predecessor_id, "predecessor superseded")
            created = self._insert(conn, row)
            self._update(conn, predecessor_id, status=SUPERSEDED, superseded_at=sa.func.now())
            return created, rejected

    def confirm(self, decision_id: str) -> dict[str, Any]:
        refused = False
        with self._engine.begin() as conn:
            row = self._require(conn, decision_id, PENDING)
            predecessor_id = row["supersedes_id"]
            if predecessor_id is not None:
                predecessor = self._one(conn, predecessor_id, lock=True)
                if predecessor is None or predecessor["status"] != ACTIVE:
                    self._update(
                        conn,
                        decision_id,
                        status=REJECTED,
                        rejected_at=sa.func.now(),
                        reject_note="predecessor not active",
                    )
                    refused = True
            if not refused:
                confirmed = self._update(conn, decision_id, status=ACTIVE, confirmed_at=sa.func.now())
                if predecessor_id is not None:
                    self._update(conn, predecessor_id, status=SUPERSEDED, superseded_at=sa.func.now())
        if refused:
            raise DecisionStateError("predecessor_not_active")
        return confirmed

    def reject(self, decision_id: str, *, actor_id: str, note: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._require(conn, decision_id, PENDING)
            return self._update(
                conn, decision_id, status=REJECTED, rejected_at=sa.func.now(), rejected_by=actor_id, reject_note=note
            )

    def retire(self, decision_id: str, *, actor_id: str, reason: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        with self._engine.begin() as conn:
            self._require(conn, decision_id, ACTIVE)
            rejected = self._reject_pending_successors(conn, decision_id, "predecessor retired")
            retired = self._update(
                conn, decision_id, status=RETIRED, retired_at=sa.func.now(), retired_by=actor_id, retire_reason=reason
            )
            return retired, rejected

    def reaffirm(self, decision_id: str, *, actor_id: str, review_by: date | None) -> dict[str, Any]:
        with self._engine.begin() as conn:
            self._require(conn, decision_id, ACTIVE)
            return self._update(
                conn, decision_id, reaffirmed_at=sa.func.now(), reaffirmed_by=actor_id, review_by=review_by
            )

    def update_fields(self, decision_id: str, fields: dict[str, Any]) -> dict[str, Any]:
        values = {k: v for k, v in fields.items() if k in EDITABLE_FIELDS}
        with self._engine.begin() as conn:
            row = self._one(conn, decision_id, lock=True)
            if row is None:
                raise DecisionStateError("decision_not_found")
            if row["status"] not in (PENDING, ACTIVE):
                raise DecisionStateError("not_active")
            if not values:
                return row
            return self._update(conn, decision_id, **values)
```

New rows always carry a fresh id, so a supersession cycle cannot be created, and there is deliberately no cycle check. The PR description says so.

- [ ] **Step 2: Register it.** In `src/repositories/__init__.py`:
  - add the `_REGISTRY` entry beside `"memory_open_questions"`:

```python
    "company_decisions": {
        PG: ("src.repositories.company_decisions_pg", "CompanyDecisionsPgRepository"),
    },
```

  - add the factory beside `memory_open_questions_repo`:

```python
def company_decisions_repo() -> Any:
    return _build("company_decisions")
```

  - add `"company_decisions_repo",` to `__all__` in alphabetical position.

- [ ] **Step 3: Run the registry ratchets**

Run: `.venv/bin/pytest tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_backend_split_guard.py -q`
Expected: PASS. A PG-only key is allowed by these ratchets.

- [ ] **Step 4: Commit**

```bash
git add src/repositories/company_decisions_pg.py src/repositories/__init__.py
git commit -m "Add the company decisions repository"
```

### Task 5: Service, REST API, audit and notifications

**Files:**
- Create: `src/company_decisions/__init__.py` (empty), `src/company_decisions/errors.py`, `src/company_decisions/rights.py`, `src/company_decisions/notify.py`, `src/company_decisions/service.py`
- Create: `app/api/company_decisions.py`
- Modify: `app/main.py` (router import near line 638, `include_router` near line 3340)
- Modify: `src/audit_events.py` (`CATALOG`), `src/audit_posture.py` (`POSTURE`, `READ_POSTURE`)
- Modify: `app/notifications.py` (`_REASONS`, `NEEDS_YOU_KINDS`)
- Test: `tests/db_pg/test_company_decisions_api.py`

**Interfaces:**
- Consumes: Task 4's repository and constants; `audience_for` and `DeliveryAudience` from `src.corporate_memory.delivery`; `is_admin_session` and `is_user_admin` from `app.auth.access`.
- Produces:
  - REST routes (§12.1 of the spec, D1 subset):
    - `GET /api/decisions`
    - `GET /api/decisions/{decision_id}`
    - `POST /api/decisions`
    - `PATCH /api/decisions/{decision_id}`
    - `POST /api/decisions/{decision_id}/supersession`
    - `POST /api/decisions/{decision_id}/retirement`
    - `POST /api/decisions/{decision_id}/reaffirmation`
    - `POST /api/decisions/{decision_id}/confirmation`
    - `POST /api/decisions/{decision_id}/rejection`
  - Response model `DecisionOut`: the table's fields plus `binding: bool` and `review_overdue: bool`.
  - List response `{items: [DecisionOut], has_more: bool}`.
  - Errors are `{"detail": {"code": <code>}}`. The codes are `decision_not_found` (404), `decision_rights_required` (403), `not_the_decider` (403), `not_a_party` (403), `unknown_domain` (422), `unknown_decider` (422), `decider_lacks_decision_rights` (422), `decided_at_in_future` (422), `not_pending`, `not_active`, `predecessor_not_active` and `successor_exists` (409), and `feature_disabled` (404).

- [ ] **Step 1: Write the failing tests** `tests/db_pg/test_company_decisions_api.py`. Allowed under basic coverage plus exceptions 2 (security) and 3 (atomic transitions):

```python
from __future__ import annotations

import pytest
import yaml

from tests.db_pg._parity_sweep_util import build_seeded_client

BASE = "/api/decisions"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable(monkeypatch) -> None:
    from app import instance_config
    from app.secrets import _state_dir

    monkeypatch.setattr(instance_config, "_instance_config", None)
    monkeypatch.setattr(instance_config, "_overlay_cache_fingerprint", None)
    path = _state_dir() / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    overlay = (yaml.safe_load(path.read_text()) if path.exists() else None) or {}
    overlay.setdefault("company_decisions", {})["enabled"] = True
    path.write_text(yaml.safe_dump(overlay))


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _enable(monkeypatch)
    from app.auth.jwt import create_access_token
    from src.repositories import (
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users = users_repo()
    users.create(id="owner1", email="owner@example.com", name="Owner")
    users.create(id="head1", email="head@example.com", name="Head of Finance")
    users.create(id="reader1", email="reader@example.com", name="Reader")
    users.create(id="curator1", email="curator@example.com", name="Curator")
    finance = memory_domains_repo().create(
        name="Finance", slug="finance", description=None, icon=None, color=None, created_by="admin1"
    )
    deciders = user_groups_repo().create(name="Finance deciders", created_by="admin1")["id"]
    readers = user_groups_repo().create(name="Finance readers", created_by="admin1")["id"]
    curators = user_groups_repo().create(name="Finance curators", created_by="admin1")["id"]
    members = user_group_members_repo()
    for uid in ("owner1", "head1"):
        members.add_member(uid, deciders, source="admin", added_by="admin1")
    members.add_member("reader1", readers, source="admin", added_by="admin1")
    members.add_member("curator1", curators, source="admin", added_by="admin1")
    grants = resource_grants_repo()
    grants.create(deciders, "decision_domain", finance, assigned_by="admin1")
    grants.create(deciders, "memory_domain", finance, assigned_by="admin1")
    grants.create(readers, "memory_domain", finance, assigned_by="admin1")
    grants.create(curators, "memory_domain_curation", finance, assigned_by="admin1")
    tokens = {
        "admin": admin_token,
        "owner": create_access_token("owner1", "owner@example.com"),
        "head": create_access_token("head1", "head@example.com"),
        "reader": create_access_token("reader1", "reader@example.com"),
        "curator": create_access_token("curator1", "curator@example.com"),
        "outsider": create_access_token("analyst1", "analyst@test.com"),
        "owner_agent": create_access_token(
            "owner1", "owner@example.com", extra_claims={"scope": "chat", "chat_session_id": "c1"}
        ),
    }
    return client, tokens, finance


def _record(client, token, domain, **extra):
    body = {"title": "Travel policy", "statement": "Economy class for flights under 6 hours.", "domain_id": domain}
    body.update(extra)
    return client.post(BASE, json=body, headers=_h(token))


def test_owner_records_a_binding_decision_that_only_its_audience_sees(env):
    client, tokens, finance = env
    created = _record(client, tokens["owner"], finance)
    assert created.status_code == 201
    decision = created.json()
    assert decision["status"] == "active"
    assert decision["binding"] is True
    assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["reader"])).status_code == 200
    assert client.get(f"{BASE}/{decision['id']}", headers=_h(tokens["outsider"])).status_code == 404
    listed = client.get(BASE, headers=_h(tokens["outsider"])).json()
    assert listed["items"] == []


def test_curators_and_agents_cannot_record(env):
    client, tokens, finance = env
    curator = _record(client, tokens["curator"], finance)
    assert curator.status_code == 403
    assert curator.json()["detail"]["code"] == "decision_rights_required"
    assert _record(client, tokens["owner_agent"], finance).status_code == 403


def test_a_decision_recorded_for_someone_else_binds_only_after_they_confirm(env):
    client, tokens, finance = env
    pending = _record(client, tokens["owner"], finance, decided_by_user_id="head1").json()
    assert pending["status"] == "pending"
    assert pending["binding"] is False
    assert client.get(f"{BASE}/{pending['id']}", headers=_h(tokens["reader"])).status_code == 404
    admin_try = client.post(f"{BASE}/{pending['id']}/confirmation", headers=_h(tokens["admin"]))
    assert admin_try.status_code == 403
    assert admin_try.json()["detail"]["code"] == "not_the_decider"
    confirmed = client.post(f"{BASE}/{pending['id']}/confirmation", headers=_h(tokens["head"]))
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "active"
    assert client.get(f"{BASE}/{pending['id']}", headers=_h(tokens["reader"])).status_code == 200


def test_a_named_decider_without_rights_is_refused(env):
    client, tokens, finance = env
    refused = _record(client, tokens["owner"], finance, decided_by_user_id="reader1")
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "decider_lacks_decision_rights"


def test_retiring_a_decision_rejects_its_pending_successor(env):
    client, tokens, finance = env
    original = _record(client, tokens["owner"], finance).json()
    successor = client.post(
        f"{BASE}/{original['id']}/supersession",
        json={"title": "Travel policy", "statement": "Economy for all flights.", "domain_id": finance,
              "decided_by_user_id": "head1"},
        headers=_h(tokens["owner"]),
    ).json()
    assert successor["status"] == "pending"
    retired = client.post(f"{BASE}/{original['id']}/retirement", json={"reason": "No travel policy any more."},
                          headers=_h(tokens["owner"]))
    assert retired.status_code == 200
    late = client.post(f"{BASE}/{successor['id']}/confirmation", headers=_h(tokens["head"]))
    assert late.status_code == 409
    after = client.get(f"{BASE}/{successor['id']}", headers=_h(tokens["head"])).json()
    assert after["status"] == "rejected"


def test_superseding_by_the_decider_replaces_the_old_decision_at_once(env):
    client, tokens, finance = env
    original = _record(client, tokens["owner"], finance).json()
    replacement = client.post(
        f"{BASE}/{original['id']}/supersession",
        json={"title": "Travel policy", "statement": "Economy for all flights.", "domain_id": finance},
        headers=_h(tokens["owner"]),
    )
    assert replacement.status_code == 201
    assert replacement.json()["status"] == "active"
    old = client.get(f"{BASE}/{original['id']}", headers=_h(tokens["owner"])).json()
    assert old["status"] == "superseded"
    assert client.get(f"{BASE}/{original['id']}", headers=_h(tokens["reader"])).status_code == 404
```

- [ ] **Step 2: Run them to see them fail**

Run: `.venv/bin/pytest tests/db_pg/test_company_decisions_api.py -q`
Expected: FAIL, with 404 on `POST /api/decisions` (no route yet).

- [ ] **Step 3: Errors** `src/company_decisions/errors.py`:

```python
from __future__ import annotations


class DecisionError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
```

- [ ] **Step 4: Rights and visibility** `src/company_decisions/rights.py`:

```python
from __future__ import annotations

from typing import Any

from app.auth.access import is_admin_session, is_user_admin
from app.auth.session_principal import PRINCIPAL_TYPES
from app.resource_types import ResourceType
from src.corporate_memory.delivery import DeliveryAudience
from src.repositories import resource_grants_repo


def person_id(user: Any) -> str | None:
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
        return None
    return user.get("id")


def owned_domain_ids(user: Any) -> set[str] | None:
    pid = person_id(user)
    if pid is None:
        return set()
    if is_admin_session(user):
        return None
    return set(
        resource_grants_repo().list_resource_ids_for_user(
            pid, ResourceType.DECISION_DOMAIN.value, include_everyone=False
        )
    )


def owns(owned: set[str] | None, domain_id: str | None) -> bool:
    if owned is None:
        return True
    return domain_id is not None and domain_id in owned


def user_holds_rights(user_id: str, domain_id: str | None) -> bool:
    if is_user_admin(user_id):
        return True
    if domain_id is None:
        return False
    granted = resource_grants_repo().list_resource_ids_for_user(
        user_id, ResourceType.DECISION_DOMAIN.value, include_everyone=False
    )
    return domain_id in granted


def reaches(audience: DeliveryAudience, domain_id: str | None) -> bool:
    if domain_id is None:
        return not audience.restricted
    return audience.domain_ids is None or domain_id in audience.domain_ids
```

- [ ] **Step 5: Notifications** `src/company_decisions/notify.py`:

```python
from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)


def _send(user_ids: Iterable[str | None], row: dict[str, Any], kind: str, title: str, suffix: str) -> None:
    try:
        from app.notifications import publish_notification

        for user_id in {u for u in user_ids if u}:
            publish_notification(
                user_id,
                {
                    "kind": kind,
                    "title": title[:200],
                    "event_key": f"decision:{row['id']}:{suffix}",
                    "url": f"/decisions/{row['id']}",
                    "target_type": "company_decision",
                    "target_id": row["id"],
                },
            )
    except Exception:
        logger.warning("decision notification dropped for %s", row.get("id"), exc_info=True)


def confirmation_requested(row: dict[str, Any]) -> None:
    _send(
        [row["decided_by_user_id"]],
        row,
        "decision_confirmation_requested",
        f"Confirm a decision recorded in your name: {row['title']}",
        "confirm",
    )


def rejected(row: dict[str, Any]) -> None:
    _send([row["recorded_by"]], row, "decision_rejected", f"Not confirmed: {row['title']}", "rejected")


def retired(row: dict[str, Any], actor_id: str | None) -> None:
    recipients = {row["decided_by_user_id"], row["recorded_by"]} - {actor_id}
    _send(recipients, row, "decision_retired", f"Decision retired: {row['title']}", "retired")
```

- [ ] **Step 6: Service** `src/company_decisions/service.py`:

```python
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from src.company_decisions import notify
from src.company_decisions.errors import DecisionError
from src.company_decisions.rights import owned_domain_ids, owns, person_id, reaches, user_holds_rights
from src.corporate_memory.delivery import audience_for
from src.repositories import company_decisions_repo, memory_domains_repo, users_repo
from src.repositories.company_decisions_pg import (
    ACTIVE,
    PENDING,
    REJECTED,
    STATUSES,
    DecisionStateError,
    new_decision_id,
)

_FUTURE_SLACK = timedelta(minutes=5)


def _state(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except DecisionStateError as exc:
        status = 404 if exc.code == "decision_not_found" else 409
        raise DecisionError(exc.code, status) from exc


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def can_see(user: Any, row: dict[str, Any]) -> bool:
    if owns(owned_domain_ids(user), row["domain_id"]):
        return True
    if row["status"] in (PENDING, REJECTED):
        pid = person_id(user)
        return pid is not None and pid in (row["recorded_by"], row["decided_by_user_id"])
    return row["status"] == ACTIVE and reaches(audience_for(user), row["domain_id"])


def get_decision(user: Any, decision_id: str) -> dict[str, Any]:
    row = company_decisions_repo().get(decision_id)
    if row is None or not can_see(user, row):
        raise DecisionError("decision_not_found", 404)
    return row


def list_decisions(
    user: Any, *, status: str, domain_id: str | None, q: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], bool]:
    statuses = list(STATUSES) if status == "all" else [status]
    owned = owned_domain_ids(user)
    audience = audience_for(user)
    rows = company_decisions_repo().list_visible(
        statuses=statuses,
        domain_id=domain_id,
        q=q,
        limit=limit + 1,
        offset=offset,
        admin=owned is None,
        reach_domain_ids=audience.domain_ids,
        reach_domainless=not audience.restricted,
        owned_domain_ids=owned or set(),
        party_user_id=person_id(user),
    )
    return rows[:limit], len(rows) > limit


def _owner_row(user: Any, decision_id: str) -> dict[str, Any]:
    row = get_decision(user, decision_id)
    if not owns(owned_domain_ids(user), row["domain_id"]):
        raise DecisionError("decision_rights_required", 403)
    return row


def record(user: Any, payload: dict[str, Any], *, supersedes_id: str | None = None) -> dict[str, Any]:
    actor = person_id(user)
    domain_id = payload.get("domain_id")
    if domain_id is not None and memory_domains_repo().get(domain_id) is None:
        raise DecisionError("unknown_domain", 422)
    owned = owned_domain_ids(user)
    if actor is None or not owns(owned, domain_id):
        raise DecisionError("decision_rights_required", 403)
    if supersedes_id is not None:
        predecessor = get_decision(user, supersedes_id)
        if not owns(owned, predecessor["domain_id"]):
            raise DecisionError("decision_rights_required", 403)
    decider_id = payload.get("decided_by_user_id") or actor
    decider = users_repo().get_by_id(decider_id)
    if decider is None:
        raise DecisionError("unknown_decider", 422)
    on_behalf = decider_id != actor
    if on_behalf and not user_holds_rights(decider_id, domain_id):
        raise DecisionError("decider_lacks_decision_rights", 422)
    now = datetime.now(UTC)
    decided_at = _aware(payload.get("decided_at") or now)
    if decided_at > now + _FUTURE_SLACK:
        raise DecisionError("decided_at_in_future", 422)
    row = {
        "id": new_decision_id(),
        "title": payload["title"].strip(),
        "statement": payload["statement"].strip(),
        "rationale": payload.get("rationale"),
        "domain_id": domain_id,
        "status": PENDING if on_behalf else ACTIVE,
        "decided_by_user_id": decider_id,
        "decided_by_name": decider.get("name") or decider["email"],
        "decided_at": decided_at,
        "recorded_by": actor,
        "confirmed_at": None if on_behalf else now,
        "supersedes_id": supersedes_id,
        "review_by": payload.get("review_by"),
        "source_refs": [{"type": r["type"], "id": r["id"]} for r in payload.get("source_refs") or []],
    }
    repo = company_decisions_repo()
    rejected: list[dict[str, Any]] = []
    if supersedes_id is None:
        created = repo.insert(row)
    elif on_behalf:
        created = _state(repo.insert_pending_successor, row)
    else:
        created, rejected = _state(repo.insert_superseding, row)
    if on_behalf:
        notify.confirmation_requested(created)
    for r in rejected:
        notify.rejected(r)
    return created


def confirm(user: Any, decision_id: str) -> dict[str, Any]:
    row = get_decision(user, decision_id)
    if person_id(user) is None or row["decided_by_user_id"] != person_id(user):
        raise DecisionError("not_the_decider", 403)
    if not user_holds_rights(row["decided_by_user_id"], row["domain_id"]):
        raise DecisionError("decision_rights_required", 403)
    return _state(company_decisions_repo().confirm, decision_id)


def reject(user: Any, decision_id: str, note: str) -> dict[str, Any]:
    row = get_decision(user, decision_id)
    actor = person_id(user)
    if actor is None or actor not in (row["decided_by_user_id"], row["recorded_by"]):
        raise DecisionError("not_a_party", 403)
    rejected = _state(company_decisions_repo().reject, decision_id, actor_id=actor, note=note)
    if actor != rejected["recorded_by"]:
        notify.rejected(rejected)
    return rejected


def retire(user: Any, decision_id: str, reason: str) -> dict[str, Any]:
    _owner_row(user, decision_id)
    actor = person_id(user)
    retired, rejected = _state(company_decisions_repo().retire, decision_id, actor_id=actor, reason=reason)
    notify.retired(retired, actor)
    for r in rejected:
        notify.rejected(r)
    return retired


def reaffirm(user: Any, decision_id: str, review_by: date | None) -> dict[str, Any]:
    _owner_row(user, decision_id)
    return _state(company_decisions_repo().reaffirm, decision_id, actor_id=person_id(user), review_by=review_by)


def edit(user: Any, decision_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    _owner_row(user, decision_id)
    return _state(company_decisions_repo().update_fields, decision_id, fields)
```

- [ ] **Step 7: Router** `app/api/company_decisions.py`:

```python
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.auth.dependencies import get_current_user, require_person_credential
from src.audit_helpers import client_kind_from_user, log_safe
from src.company_decisions import service
from src.company_decisions.errors import DecisionError
from src.repositories.company_decisions_pg import ACTIVE


def require_company_decisions() -> None:
    from app.instance_config import get_company_decisions_enabled

    if not get_company_decisions_enabled():
        raise HTTPException(
            status_code=404,
            detail={"code": "feature_disabled", "message": "the company decision log is turned off on this instance"},
        )


router = APIRouter(prefix="/api/decisions", tags=["decisions"], dependencies=[Depends(require_company_decisions)])

RefType = Literal[
    "open_question", "decision_request", "memory_item", "memory_proposal", "artifact_decision", "conversation", "url"
]
ListStatus = Literal["active", "pending", "superseded", "retired", "rejected", "all"]


class SourceRef(BaseModel):
    type: RefType
    id: str = Field(min_length=1, max_length=500)


class DecisionIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    statement: str = Field(min_length=1, max_length=2000)
    rationale: str | None = Field(default=None, max_length=4000)
    domain_id: str | None = None
    decided_by_user_id: str | None = None
    decided_at: datetime | None = None
    review_by: date | None = None
    source_refs: list[SourceRef] = Field(default_factory=list, max_length=20)


class DecisionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    rationale: str | None = Field(default=None, max_length=4000)
    review_by: date | None = None


class RetireIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class RejectIn(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


class ReaffirmIn(BaseModel):
    review_by: date | None = None


class DecisionOut(BaseModel):
    id: str
    title: str
    statement: str
    rationale: str | None
    domain_id: str | None
    status: str
    binding: bool
    decided_by_user_id: str | None
    decided_by_name: str
    decided_at: datetime
    recorded_by: str | None
    recorded_at: datetime
    confirmed_at: datetime | None
    rejected_at: datetime | None
    rejected_by: str | None
    reject_note: str | None
    supersedes_id: str | None
    superseded_at: datetime | None
    retired_at: datetime | None
    retired_by: str | None
    retire_reason: str | None
    review_by: date | None
    review_overdue: bool
    reaffirmed_at: datetime | None
    reaffirmed_by: str | None
    request_id: str | None
    question_key: str | None
    source_refs: list[SourceRef]


class DecisionListOut(BaseModel):
    items: list[DecisionOut]
    has_more: bool


def _out(row: dict[str, Any]) -> DecisionOut:
    today = datetime.now(UTC).date()
    overdue = row["status"] == ACTIVE and row["review_by"] is not None and row["review_by"] < today
    fields = {k: row[k] for k in DecisionOut.model_fields if k in row}
    return DecisionOut(**fields, binding=row["status"] == ACTIVE, review_overdue=overdue)


def _run(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except DecisionError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from exc


def _audit(user: dict, action: str, row: dict[str, Any], **params: Any) -> None:
    log_safe(
        user_id=user.get("id"),
        action=action,
        resource=f"decision:{row['id']}"[:256],
        params={"status": row["status"], "domain_id": row["domain_id"], **params},
        result="success",
        client_kind=client_kind_from_user(user),
    )


@router.get("", response_model=DecisionListOut)
def list_decisions(
    status: ListStatus = "active",
    domain_id: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: Any = Depends(get_current_user),
) -> DecisionListOut:
    """List company decisions you can see: active ones in domains you receive, and every status in domains you own."""
    rows, more = _run(service.list_decisions, user, status=status, domain_id=domain_id, q=q, limit=limit, offset=offset)
    return DecisionListOut(items=[_out(r) for r in rows], has_more=more)


@router.get("/{decision_id}", response_model=DecisionOut)
def get_decision(decision_id: str, user: Any = Depends(get_current_user)) -> DecisionOut:
    """Read one company decision. A decision you cannot see answers 404."""
    return _out(_run(service.get_decision, user, decision_id))


@router.post("", response_model=DecisionOut, status_code=201)
def record_decision(body: DecisionIn, user: dict = Depends(require_person_credential)) -> DecisionOut:
    """Record a company decision. Naming another decider makes it pending until that person confirms it."""
    row = _run(service.record, user, body.model_dump())
    _audit(user, "decision.record", row, decided_by_user_id=row["decided_by_user_id"])
    return _out(row)


@router.patch("/{decision_id}", response_model=DecisionOut)
def edit_decision(decision_id: str, body: DecisionPatch, user: dict = Depends(require_person_credential)) -> DecisionOut:
    """Edit a decision's title, rationale or review date. What was decided changes only by superseding it."""
    fields = body.model_dump(include=body.model_fields_set)
    row = _run(service.edit, user, decision_id, fields)
    _audit(user, "decision.update", row, fields=sorted(fields))
    return _out(row)


@router.post("/{decision_id}/supersession", response_model=DecisionOut, status_code=201)
def supersede_decision(
    decision_id: str, body: DecisionIn, user: dict = Depends(require_person_credential)
) -> DecisionOut:
    """Record a decision that replaces this one; it takes effect at once, or on confirmation when another person decided it."""
    row = _run(service.record, user, body.model_dump(), supersedes_id=decision_id)
    _audit(user, "decision.supersede", row, supersedes_id=decision_id)
    return _out(row)


@router.post("/{decision_id}/retirement", response_model=DecisionOut)
def retire_decision(decision_id: str, body: RetireIn, user: dict = Depends(require_person_credential)) -> DecisionOut:
    """End a decision without a replacement. Any pending replacement of it is rejected."""
    row = _run(service.retire, user, decision_id, body.reason)
    _audit(user, "decision.retire", row)
    return _out(row)


@router.post("/{decision_id}/reaffirmation", response_model=DecisionOut)
def reaffirm_decision(
    decision_id: str, body: ReaffirmIn, user: dict = Depends(require_person_credential)
) -> DecisionOut:
    """Confirm a decision still holds and set its next review date."""
    row = _run(service.reaffirm, user, decision_id, body.review_by)
    _audit(user, "decision.reaffirm", row)
    return _out(row)


@router.post("/{decision_id}/confirmation", response_model=DecisionOut)
def confirm_decision(decision_id: str, user: dict = Depends(require_person_credential)) -> DecisionOut:
    """Confirm a decision recorded in your name. Only the named decider can confirm it."""
    row = _run(service.confirm, user, decision_id)
    _audit(user, "decision.confirm", row)
    return _out(row)


@router.post("/{decision_id}/rejection", response_model=DecisionOut)
def reject_decision(decision_id: str, body: RejectIn, user: dict = Depends(require_person_credential)) -> DecisionOut:
    """Reject a pending decision recorded in your name, or withdraw one you recorded."""
    row = _run(service.reject, user, decision_id, body.note)
    _audit(user, "decision.reject", row)
    return _out(row)
```

- [ ] **Step 8: Register the router** in `app/main.py`:
  - next to line 638: `from app.api.company_decisions import router as company_decisions_router`;
  - next to line 3340: `app.include_router(company_decisions_router)`.

- [ ] **Step 9: Audit catalog and posture.**
  - In `src/audit_events.py`, append to `CATALOG`, in the same shape as `"metric.approve"`:

```python
    "decision.record": AuditEvent(
        "decision.record", "mutation", "A person with decision rights recorded a company decision, pending when it names another decider."
    ),
    "decision.confirm": AuditEvent("decision.confirm", "mutation", "The named decider confirmed a decision recorded in their name."),
    "decision.reject": AuditEvent("decision.reject", "mutation", "A pending company decision was rejected by its decider or withdrawn by its recorder."),
    "decision.update": AuditEvent("decision.update", "mutation", "A decision owner edited a decision's title, rationale or review date."),
    "decision.supersede": AuditEvent("decision.supersede", "mutation", "A decision owner recorded a decision that replaces an earlier one."),
    "decision.retire": AuditEvent("decision.retire", "mutation", "A decision owner ended a company decision without a replacement."),
    "decision.reaffirm": AuditEvent("decision.reaffirm", "mutation", "A decision owner confirmed a decision still holds."),
```

  - In `src/audit_posture.py`, `POSTURE`, add these entries next to the `memory/open-questions` entries. Add no comment line: the no-comments rule covers new header comments too.

```python
    "POST /api/decisions": "decision.record",
    "PATCH /api/decisions/{decision_id}": "decision.update",
    "POST /api/decisions/{decision_id}/supersession": "decision.supersede",
    "POST /api/decisions/{decision_id}/retirement": "decision.retire",
    "POST /api/decisions/{decision_id}/reaffirmation": "decision.reaffirm",
    "POST /api/decisions/{decision_id}/confirmation": "decision.confirm",
    "POST /api/decisions/{decision_id}/rejection": "decision.reject",
```

  - In `READ_POSTURE`:

```python
    "GET /api/decisions": "exempt:ui_support",
    "GET /api/decisions/{decision_id}": "exempt:ui_support",
```

- [ ] **Step 10: Notification kinds.** In `app/notifications.py`:
  - add to `_REASONS`:

```python
    "decision_confirmation_requested": "A decision was recorded in your name",
    "decision_rejected": "You recorded this decision",
    "decision_retired": "You decided or recorded this decision",
```

  - add `"decision_confirmation_requested"` to `NEEDS_YOU_KINDS`.

- [ ] **Step 11: Run the tests to see them pass**

Run: `.venv/bin/pytest tests/db_pg/test_company_decisions_api.py -q`
Expected: 6 passed.

- [ ] **Step 12: Run the guards these files touch**

Run: `.venv/bin/pytest tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_audit_declared_actions.py tests/test_test_value_ratchet.py -q`
Expected: PASS. If `test_test_value_ratchet` flags the fixture for building an app through `build_seeded_client`, see how `tests/db_pg/test_certification_requests_api.py` is handled in `tests/test_value_ratchet_frozen.json`. Use the `seeded_app_both`-style shared app instead if the ratchet requires it, and say which in the PR body.

- [ ] **Step 13: Commit**

```bash
git add src/company_decisions app/api/company_decisions.py app/main.py src/audit_events.py src/audit_posture.py app/notifications.py tests/db_pg/test_company_decisions_api.py
git commit -m "Add the company decision API"
```

### Task 6: CLI `agnes decision`

**Files:**
- Create: `cli/commands/decision.py`
- Modify: `cli/main.py` (import plus `add_typer` with `rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE`)
- Modify: `cli/query_hints.py` (a `decision_not_found_hint`, added to `__all__`)

**Interfaces:**
- Consumes: the Task 5 REST routes.
- Produces: the commands `agnes decision list|show|record|confirm|reject|edit|supersede|retire|reaffirm`.

- [ ] **Step 1: The hint.** In `cli/query_hints.py`, add `"decision_not_found_hint"` to `__all__` and:

```python
def decision_not_found_hint() -> str:
    return "No such decision, or you cannot see it. List the decisions you can see: agnes decision list"
```

- [ ] **Step 2: The command module** `cli/commands/decision.py`:

```python
import json as json_lib
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.client import api_get, api_patch, api_post, error_detail, error_detail_object
from cli.query_hints import decision_not_found_hint

decision_app = typer.Typer(help="Record and read the company's binding decisions")


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    code = detail.get("code") if isinstance(detail, dict) else None
    if resp.status_code == 404 and code == "feature_disabled":
        typer.echo("Error: the company decision log is turned off on this instance.", err=True)
    elif resp.status_code == 404:
        typer.echo(decision_not_found_hint(), err=True)
    else:
        typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _print(data: Any) -> None:
    typer.echo(json_lib.dumps(data, indent=2, default=str))


def _show(row: dict, as_json: bool) -> None:
    if as_json:
        _print(row)
        return
    binding = "binding" if row["binding"] else f"NOT BINDING ({row['status']})"
    typer.echo(f"{row['id']}  {row['title']}  [{binding}]")
    typer.echo(f"  {row['statement']}")
    typer.echo(f"  decided by {row['decided_by_name']} on {str(row['decided_at'])[:10]}")


def _body(title, statement, rationale, domain, decided_by, review_by) -> dict:
    body = {"title": title, "statement": statement, "domain_id": domain}
    if rationale:
        body["rationale"] = rationale
    if decided_by:
        body["decided_by_user_id"] = decided_by
    if review_by:
        body["review_by"] = review_by
    return body


@decision_app.command("list")
def list_decisions(
    search: str = typer.Argument("", help="Keep decisions whose title or statement contains this text"),
    status: str = typer.Option("active", "--status", help="active (default), pending, superseded, retired, rejected or all"),
    domain: str = typer.Option("", "--domain", help="Only this memory domain id"),
    limit: int = typer.Option(50, "--limit", help="Page size, 1-200"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """List company decisions you can see."""
    params = {"status": status, "limit": limit, **({"q": search} if search else {}), **({"domain_id": domain} if domain else {})}
    resp = api_get("/api/decisions", params=params)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        _print(data)
        return
    if not data["items"]:
        typer.echo("No decisions match. Try --status all, or drop the search term.")
    for row in data["items"]:
        _show(row, False)


@decision_app.command("show")
def show(decision_id: str, as_json: bool = typer.Option(False, "--json", help="Print JSON")):
    """Show one company decision."""
    resp = api_get(f"/api/decisions/{encode_segment(decision_id)}")
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("record")
def record(
    title: str = typer.Option(..., "--title"),
    statement: str = typer.Option(..., "--statement", help="What was decided, phrased so an agent can follow it"),
    domain: str = typer.Option(None, "--domain", help="Memory domain id; omit for organization-wide (admins only)"),
    rationale: str = typer.Option(None, "--rationale"),
    decided_by: str = typer.Option(None, "--decided-by", help="User id of the decider when it is not you; stays pending until they confirm"),
    review_by: str = typer.Option(None, "--review-by", help="Review date, YYYY-MM-DD"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Record a company decision."""
    resp = api_post("/api/decisions", json=_body(title, statement, rationale, domain, decided_by, review_by))
    if resp.status_code != 201:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("supersede")
def supersede(
    decision_id: str,
    title: str = typer.Option(..., "--title"),
    statement: str = typer.Option(..., "--statement"),
    domain: str = typer.Option(None, "--domain"),
    rationale: str = typer.Option(None, "--rationale"),
    decided_by: str = typer.Option(None, "--decided-by"),
    review_by: str = typer.Option(None, "--review-by"),
    as_json: bool = typer.Option(False, "--json", help="Print JSON"),
):
    """Record a decision that replaces an existing one."""
    resp = api_post(
        f"/api/decisions/{encode_segment(decision_id)}/supersession",
        json=_body(title, statement, rationale, domain, decided_by, review_by),
    )
    if resp.status_code != 201:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("confirm")
def confirm(decision_id: str, as_json: bool = typer.Option(False, "--json", help="Print JSON")):
    """Confirm a decision recorded in your name."""
    resp = api_post(f"/api/decisions/{encode_segment(decision_id)}/confirmation")
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("reject")
def reject(decision_id: str, note: str = typer.Option(..., "--note"), as_json: bool = typer.Option(False, "--json")):
    """Reject a pending decision recorded in your name, or withdraw one you recorded."""
    resp = api_post(f"/api/decisions/{encode_segment(decision_id)}/rejection", json={"note": note})
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("retire")
def retire(decision_id: str, reason: str = typer.Option(..., "--reason"), as_json: bool = typer.Option(False, "--json")):
    """End a decision without a replacement."""
    resp = api_post(f"/api/decisions/{encode_segment(decision_id)}/retirement", json={"reason": reason})
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("reaffirm")
def reaffirm(
    decision_id: str,
    review_by: str = typer.Option(None, "--review-by", help="Next review date, YYYY-MM-DD"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Confirm a decision still holds."""
    resp = api_post(f"/api/decisions/{encode_segment(decision_id)}/reaffirmation", json={"review_by": review_by})
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)


@decision_app.command("edit")
def edit(
    decision_id: str,
    title: str = typer.Option(None, "--title"),
    rationale: str = typer.Option(None, "--rationale"),
    review_by: str = typer.Option(None, "--review-by"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Edit a decision's title, rationale or review date."""
    body = {k: v for k, v in {"title": title, "rationale": rationale, "review_by": review_by}.items() if v is not None}
    resp = api_patch(f"/api/decisions/{encode_segment(decision_id)}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    _show(resp.json(), as_json)
```

Before writing the module, check `cli/client.py` for a PATCH helper with `grep -n "def api_patch" cli/client.py`. If there is none, add one beside `api_post`, in the same shape:

```python
def api_patch(path: str, *, timeout: float = 30.0, on_client=None, **kwargs) -> httpx.Response:
    return _request("PATCH", path, timeout=timeout, on_client=on_client, **kwargs)
```

That shape assumes `api_post` delegates to a `_request` helper; if it doesn't, copy `api_post`'s body exactly and change the method name.

- [ ] **Step 3: Register it** in `cli/main.py`:
  - `from cli.commands.decision import decision_app` beside the certification request import (line 102);
  - `app.add_typer(decision_app, name="decision", rich_help_panel=_PANEL_SEMANTICS_KNOWLEDGE)` beside the `memory` registration (line 584).

- [ ] **Step 4: Run it against a local server.** Start the API with `uvicorn app.main:app` on a Postgres-backed local instance with the switch on (see the `verify-agnes-app` skill). Then run `agnes decision record --title "Travel policy" --statement "Economy under 6 hours." --domain <id>` followed by `agnes decision list`.
Expected: the decision prints as `[binding]`. `agnes decision show nope` prints the not-found hint and exits 1.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/decision.py cli/main.py cli/query_hints.py cli/client.py
git commit -m "Add agnes decision"
```

### Task 7: MCP read tools, triple-surface classification, API reference

**Files:**
- Modify: `app/api/mcp/foundation_tools.py`
  - `FOUNDATION_TOOL_NAMES` near line 738;
  - a `DECISION_TOOL_NAMES` constant beside the other tool-name sets;
  - `feature_hidden_tool_names()` near line 1567;
  - the tools inside `register_foundation_tools`, beside `certified_query_get` near line 2373.
- Modify: `src/audit_posture.py` (`MCP_TOOL_POSTURE` near line 2728)
- Modify: `tests/test_documentation_api_triple_surface.py` (`_COHORT` near line 29, `_EXEMPT` near line 1205)
- Modify: `docs/api-reference.md` (a new inventory section under `## 9. Endpoint inventory`)
- Modify: `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` (regenerated)

**Interfaces:**
- Consumes: the Task 5 routes.
- Produces the MCP tools:
  - `decisions_list(query: str = "", domain_id: str = "", limit: int = 50) -> dict`
  - `decision_get(decision_id: str) -> dict`

- [ ] **Step 1: Tool names.**
  - Add `"decisions_list",` and `"decision_get",` to `FOUNDATION_TOOL_NAMES` after `"certified_query_get",`.
  - Add next to the other name sets:

```python
DECISION_TOOL_NAMES: frozenset[str] = frozenset({"decisions_list", "decision_get"})
```

- [ ] **Step 2: Hide them while the switch is off.** In `feature_hidden_tool_names()`, directly before `return frozenset(hidden)`:

```python
    try:
        from app.instance_config import get_company_decisions_enabled

        decisions_on = get_company_decisions_enabled()
    except Exception:  # noqa: BLE001
        decisions_on = False
    if not decisions_on:
        hidden |= DECISION_TOOL_NAMES
```

- [ ] **Step 3: The tools**, inside `register_foundation_tools`, after `certified_query_get`:

```python
    @tool(read_only=True)
    async def decisions_list(query: str = "", domain_id: str = "", limit: int = 50) -> dict:
        """List the company decisions you must follow: binding choices the organization has made, with who decided and when.

        A company decision outranks memory notes and documents. Follow it, and
        cite its `id` when you rely on one. Only active (binding) decisions are
        returned. The reply is `{items, has_more}`; each item carries `title`,
        `statement`, `decided_by_name`, `decided_at`, `domain_id` and
        `review_overdue`.

        Args:
            query: Keep decisions whose title or statement contains this text.
            domain_id: Keep only decisions governing this memory domain.
            limit: Page size, 1-200 (default 50).

        Mirrors ``GET /api/decisions`` and ``agnes decision list``.
        """
        async with httpx.AsyncClient() as c:
            r = await c.get(
                f"{base_url}/api/decisions",
                headers=headers_fn(),
                params={
                    "status": "active",
                    "limit": limit,
                    **({"q": query} if query else {}),
                    **({"domain_id": domain_id} if domain_id else {}),
                },
                timeout=30,
            )
            _raise_for_status_with_detail(r)
            return r.json()

    @tool(read_only=True)
    async def decision_get(decision_id: str) -> dict:
        """Read one company decision: what was decided, why, who decided it and what it replaced.

        Only a binding (active) decision is returned. A pending, rejected,
        superseded or retired one is reported as not found, because none of
        them binds anyone.

        Args:
            decision_id: The decision's `id` as `decisions_list` reports it.

        Mirrors ``GET /api/decisions/{id}`` and ``agnes decision show``.
        """
        async with httpx.AsyncClient() as c:
            r = await c.get(f"{base_url}/api/decisions/{_path_segment(decision_id)}", headers=headers_fn(), timeout=30)
            _raise_for_status_with_detail(r)
            body = r.json()
            if not body.get("binding"):
                raise ValueError("decision_not_found: no binding decision with this id")
            return body
```

- [ ] **Step 4: Tool audit posture.** In `MCP_TOOL_POSTURE`, add `"decisions_list": "exempt:ui_support",` and `"decision_get": "exempt:ui_support",`.

- [ ] **Step 5: Triple-surface classification.**
  - In `_COHORT`:

```python
    "/api/decisions": ("decision list", "decisions_list"),
    "/api/decisions/{decision_id}": ("decision show", "decision_get"),
```

  - In `_EXEMPT`, one entry per mutating path:

```python
    "/api/decisions/{decision_id}/supersession": (
        "person credential only: reached by `agnes decision supersede`; an agent never records or changes a "
        "company decision (invariant 1), so there is no MCP tool"
    ),
    "/api/decisions/{decision_id}/retirement": (
        "person credential only: reached by `agnes decision retire`; an agent never ends a company decision, "
        "so there is no MCP tool"
    ),
    "/api/decisions/{decision_id}/reaffirmation": (
        "person credential only: reached by `agnes decision reaffirm`; an agent never vouches for a company "
        "decision, so there is no MCP tool"
    ),
    "/api/decisions/{decision_id}/confirmation": (
        "only the named decider confirms, with their own credential: reached by `agnes decision confirm`; "
        "there is no MCP tool"
    ),
    "/api/decisions/{decision_id}/rejection": (
        "person credential only: reached by `agnes decision reject`; there is no MCP tool"
    ),
```

  - `/api/decisions` and `/api/decisions/{decision_id}` are in `_COHORT` for their GETs. The POST and PATCH on those two paths share the path key, so read how `_COHORT` treats methods (the top of the file) and whether a path in `_COHORT` covers all its methods. If the guard is per path, the cohort entry covers them. If it is per method, add the record and edit routes to `_EXEMPT` with the reason "person credential only: `agnes decision record` / `agnes decision edit`; there is no MCP tool".

- [ ] **Step 6: API reference.** Under `## 9. Endpoint inventory` in `docs/api-reference.md`, add:

```markdown
### `/api/decisions` — Company decisions

- /api/decisions
- /api/decisions/{decision_id}
- /api/decisions/{decision_id}/supersession
- /api/decisions/{decision_id}/retirement
- /api/decisions/{decision_id}/reaffirmation
- /api/decisions/{decision_id}/confirmation
- /api/decisions/{decision_id}/rejection

The company decision log: binding decisions recorded by people with decision rights (a `decision_domain` grant on a memory domain, or admin). Behind the `company_decisions` switch (404 `feature_disabled` while off). Postgres app-state only: on the DuckDB backend every route answers a typed `501 requires_postgres_backend`.

- `GET /api/decisions?status=&domain_id=&q=&limit=&offset=` returns `{items, has_more}`. Readers see active decisions in domains they receive; owners and admins see every status in their domains; the recorder and decider of a pending or rejected decision see it.
- `GET /api/decisions/{decision_id}` returns one decision, or 404 when you cannot see it.
- `POST /api/decisions` (person credential, decision rights) records a decision. With `decided_by_user_id` naming someone else it is `pending` and binds nothing until that person confirms it.
- `PATCH /api/decisions/{decision_id}` edits `title`, `rationale` or `review_by` only.
- `POST /api/decisions/{decision_id}/supersession` records a replacement. It is active at once when you decided it, or pending until the named decider confirms it.
- `POST /api/decisions/{decision_id}/retirement` ends a decision with a `reason` and rejects any pending replacement of it.
- `POST /api/decisions/{decision_id}/reaffirmation` confirms a decision still holds and sets `review_by`.
- `POST /api/decisions/{decision_id}/confirmation` lets the named decider, and only them, confirm a pending decision. It answers `409 predecessor_not_active` when the decision it would replace has since been retired or superseded.
- `POST /api/decisions/{decision_id}/rejection` lets the named decider reject, or the recorder withdraw, a pending decision, with a `note`.
```

- [ ] **Step 7: Regenerate the OpenAPI snapshot and the SPA types**

Run: `.venv/bin/pytest tests/ -q -k "openapi_snapshot" --snapshot-update` (or the command named in the snapshot test's failure message), then `pnpm --dir web gen:api`.
Expected: `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` gain the `/api/decisions` paths.

- [ ] **Step 8: Run the surface guards, which the lanes deselect**

Run: `.venv/bin/pytest tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_mcp_tool_parity.py tests/test_audit_read_posture.py -q`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add app/api/mcp/foundation_tools.py src/audit_posture.py tests/test_documentation_api_triple_surface.py docs/api-reference.md tests/snapshots/openapi.json web/src/api/schema.d.ts
git commit -m "Expose active company decisions to agents over MCP"
```

### Task 8: C4, glossary, changelog, verification, PR D1a

**Files:**
- Modify: `docs/c4/l3/api/components.dsl`, `docs/c4/l3/api/relationships.dsl`, `docs/c4/l3/cli/components.dsl` (or the existing CLI component description), `docs/c4/l3/cli/relationships.dsl`
- Regenerate: `docs/c4/MODEL.md`, `docs/c4/DIAGRAMS.md`
- Modify: `GLOSSARY.md` (drop "_(not built yet)_" from Company Decision, Decision Log, Decision Owner and Decision Rights; keep it on Decision Request)
- Create: `changelog.d/company-decisions-d1a.md`

- [ ] **Step 1: C4 component.** In `docs/c4/l3/api/components.dsl`, inside the knowledge group beside `apiKnowledgeApi`:

```
    apiDecisions = component "Company decisions API" "/api/decisions: the decision log of binding company decisions. Recording, confirming, superseding and retiring need a person credential and decision rights (a decision_domain grant); a decision recorded for someone else stays pending until they confirm it. Reads follow corporate memory's domain audience." "FastAPI"
```

  - In `docs/c4/l3/api/relationships.dsl`:

```
apiDecisions -> apiRepositories "company_decisions, resource_grants, memory_domains, users" "in-process"
apiDecisions -> apiNotifications "Confirmation requests, rejections and retirements" "in-process"
```

  - Check the target component ids first with `python3 scripts/c4.py show apiKnowledgeApi` and `grep -n "component" docs/c4/l3/api/components.dsl | grep -i "repositor\|notif"`, and use the real ids.
  - Add the CLI relationship `cliMemory -> apiDecisions "/api/decisions" "HTTPS"`, or the id of the CLI component that owns knowledge commands.
  - Then run `python3 scripts/c4.py generate && python3 scripts/c4.py check`.

- [ ] **Step 2: Glossary.** Remove ` _(not built yet)_` from the four built terms in the `## Decisions` area.

- [ ] **Step 3: Changelog fragment** `changelog.d/company-decisions-d1a.md`:

```markdown
### Added
- **Company decision log (behind the `company_decisions` switch, Postgres only).** People with
  decision rights on a memory domain (the new `decision_domain` grant, or admins) record binding
  company decisions with who decided and when, and supersede, retire or reaffirm them. A decision
  recorded in someone else's name stays pending, and binds nothing, until that person confirms it.
  Reach it with `/api/decisions`, `agnes decision …`, and the read-only MCP tools
  `decisions_list` / `decision_get`, which return only binding decisions.
```

- [ ] **Step 4: Verify.**

Run:
```bash
source .venv/bin/activate
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q
.venv/bin/pytest tests/db_pg/test_company_decisions_api.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_c4_model.py tests/test_changelog_integrity.py -q
```

Expected: everything is clean or passing. A smoke failure that also reproduces on a detached worktree at `origin/main` goes in the PR body, not in a fix.

- [ ] **Step 5: Run it.** On the local Postgres-backed server:
  1. Turn on the switch in `/admin/server-config`.
  2. Grant `decision_domain` on a domain to a group in `/admin/access`.
  3. Record a decision for another user with the CLI, confirm it as that user, then retire it.
  4. Read the audit log for `decision.*` rows.

- [ ] **Step 6: Commit, push and open PR D1a**

```bash
git add docs/c4 GLOSSARY.md changelog.d/company-decisions-d1a.md
git commit -m "Document the company decision log in C4, the glossary and the changelog"
git push -u origin HEAD:refs/heads/feat/company-decisions-d1a
gh pr create --base main --title "Company decision log D1a: record, confirm, supersede and retire decisions" --body-file <body>
```

The PR body covers:
- what ships;
- the test exceptions used: basic coverage, exception 2 for the agent/curator/outsider refusals and the decider-only confirm, and exception 3 for the supersession and retirement atomicity;
- why there is no cycle check;
- `Refs TEAG-293`;
- the spec link;
- the attribution footer.

Then arm autofix and `gh pr merge <N> --merge --auto`.

---

## Part B: PR D1b (web page and user documentation)

Branch: `feat/company-decisions-d1b`. Stack it on D1a only until D1a merges; then retarget to `main`. Never arm auto-merge while the base is not `main`.

### Task 9: SPA guard, rail entry and list page

**Files:**
- Modify: `app/web/spa.py` (`GUARDS`, around lines 136-154)
- Modify: `app/web/router.py` (`_chrome_ctx`, around line 4915: `"can_company_decisions"`)
- Modify: `app/web/templates/_app_rail.html` (rail entry and command-palette entry)
- Create: `web/pages/decisions.json`, `web/pages/decisions.$.json`
- Create: `web/src/features/decisions/api.ts`, `web/src/features/decisions/types.ts`, `web/src/features/decisions/columns.tsx`
- Create: `web/src/routes/decisions/index.tsx`

**Interfaces:**
- Consumes: the typed client `ApiClient` (`web/src/api/client`), `unwrap` (`web/src/api/errors`), and the regenerated `schema.d.ts`.
- Produces `decisionsApi(api)` with these methods:
  - `list(params) -> Promise<DecisionList>`
  - `detail(id) -> Promise<Decision>`
  - `record(body)`, `supersede(id, body)`, `confirm(id)`, `reject(id, note)`, `retire(id, reason)`, `reaffirm(id, reviewBy)`, `edit(id, fields)`
- Produces the constant `DECISIONS_PATH = '/decisions'`.

- [ ] **Step 1: Guard.**
  - In `app/web/spa.py`, add `"company_decisions": get_company_decisions_enabled,` to `GUARDS`, and `"company_decisions"` to `NOT_FOUND_GUARDS`.
  - Import the getter where `get_metric_governance_enabled` is imported.
  - In `_chrome_ctx`, add `"can_company_decisions": get_company_decisions_enabled(),`.

- [ ] **Step 2: Page records.** `web/pages/decisions.json`:

```json
{
  "path": "/decisions",
  "status": { "state": "flipped" },
  "route": { "spa": true, "legacy": false, "title": "Decisions", "chrome": "app", "guard": "company_decisions", "admin": false },
  "gate": { "maxDiffRatio": 0.001, "masks": [], "skip": "Postgres-only page: decisions live in a Postgres-only repository; covered by web/src/routes/decisions." }
}
```

  `web/pages/decisions.$.json` is the same, with `"path": "/decisions/$"`, `"title": "Decision"` and `"entity": "company_decision"`.

- [ ] **Step 3: Rail entry.** In `_app_rail.html`, beside the artifacts entry, copy its exact markup with `can_company_decisions`, `href="/decisions"`, `id="nav-decisions"`, the label "Decisions" and the `_on_decisions` active flag (set the same way `_on_artifacts` is computed). Add the command-palette line: `{% if can_company_decisions %}{{ _sp('Decisions', '/decisions', 'Knowledge', 'decision log policy') }}{% endif %}`.

- [ ] **Step 4: Types and API client.** `web/src/features/decisions/types.ts`:

```ts
import type { components } from '../../api/schema'

export type Decision = components['schemas']['DecisionOut']
export type DecisionList = components['schemas']['DecisionListOut']
export type DecisionInput = components['schemas']['DecisionIn']
export type DecisionStatusFilter = 'active' | 'pending' | 'superseded' | 'retired' | 'rejected' | 'all'
export const DECISIONS_PATH = '/decisions'
```

`web/src/features/decisions/api.ts`:

```ts
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { Decision, DecisionInput, DecisionList, DecisionStatusFilter } from './types'

export function decisionsApi(api: ApiClient) {
  return {
    list: (params: { status: DecisionStatusFilter; q?: string; domainId?: string; offset?: number }): Promise<DecisionList> =>
      unwrap(
        api.GET('/api/decisions', {
          params: { query: { status: params.status, q: params.q || undefined, domain_id: params.domainId || undefined, offset: params.offset ?? 0, limit: 50 } },
        }),
      ),
    detail: (id: string): Promise<Decision> =>
      unwrap(api.GET('/api/decisions/{decision_id}', { params: { path: { decision_id: id } } })),
    record: (body: DecisionInput): Promise<Decision> => unwrap(api.POST('/api/decisions', { body })),
    supersede: (id: string, body: DecisionInput): Promise<Decision> =>
      unwrap(api.POST('/api/decisions/{decision_id}/supersession', { params: { path: { decision_id: id } }, body })),
    confirm: (id: string): Promise<Decision> =>
      unwrap(api.POST('/api/decisions/{decision_id}/confirmation', { params: { path: { decision_id: id } } })),
    reject: (id: string, note: string): Promise<Decision> =>
      unwrap(api.POST('/api/decisions/{decision_id}/rejection', { params: { path: { decision_id: id } }, body: { note } })),
    retire: (id: string, reason: string): Promise<Decision> =>
      unwrap(api.POST('/api/decisions/{decision_id}/retirement', { params: { path: { decision_id: id } }, body: { reason } })),
    reaffirm: (id: string, reviewBy: string | null): Promise<Decision> =>
      unwrap(api.POST('/api/decisions/{decision_id}/reaffirmation', { params: { path: { decision_id: id } }, body: { review_by: reviewBy } })),
  }
}
```

- [ ] **Step 5: Columns** `web/src/features/decisions/columns.tsx`. Read `web/src/features/certified-queries/columns.tsx` first and match its column type exactly:

```tsx
import type { Decision } from './types'

export const decisionColumns = [
  { id: 'title', header: 'Decision', cell: (row: Decision) => row.title },
  { id: 'status', header: 'Status', cell: (row: Decision) => (row.binding ? 'Binding' : row.status) },
  { id: 'decided_by', header: 'Decided by', cell: (row: Decision) => row.decided_by_name },
  { id: 'decided_at', header: 'Decided', cell: (row: Decision) => row.decided_at.slice(0, 10) },
]
```

- [ ] **Step 6: The list route** `web/src/routes/decisions/index.tsx`. Mirror `web/src/routes/certified-queries/index.tsx`: `validateSearch` for `status`, `useInfiniteQuery`, and `ViewTabs` over `active` / `pending` / `all`. Use exactly one `IndexPage`:

```tsx
import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { IndexPage } from '../../patterns'
import { decisionsApi } from '../../features/decisions/api'
import { decisionColumns } from '../../features/decisions/columns'
import { DECISIONS_PATH, type DecisionStatusFilter } from '../../features/decisions/types'

type Search = { status: DecisionStatusFilter }

export const Route = createFileRoute('/decisions/')({
  validateSearch: (raw: Record<string, unknown>): Search => ({
    status: (['active', 'pending', 'superseded', 'retired', 'rejected', 'all'] as const).includes(raw.status as DecisionStatusFilter)
      ? (raw.status as DecisionStatusFilter)
      : 'active',
  }),
  component: DecisionsRoute,
})

function DecisionsRoute() {
  const { api } = Route.useRouteContext()
  const { status } = Route.useSearch()
  const navigate = useNavigate()
  const client = useMemo(() => decisionsApi(api), [api])
  const [term, setTerm] = useState('')
  const query = useInfiniteQuery({
    queryKey: ['decisions', 'list', status, term],
    queryFn: ({ pageParam }) => client.list({ status, q: term, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => (last.has_more ? pages.length * 50 : undefined),
  })
  return (
    <IndexPage
      header={{
        eyebrow: 'Knowledge',
        title: 'Decisions',
        subtitle: 'What the organization has decided. Every agent follows the binding ones.',
        actions: [{ label: 'Record a decision', href: `${DECISIONS_PATH}/new` }],
      }}
      query={query}
      search={{ label: 'Filter decisions', placeholder: 'Filter decisions…', value: term, onChange: setTerm, searchText: (row) => [row.title, row.statement] }}
      body={{
        columns: decisionColumns,
        rowKey: (row) => row.id,
        onRowActivate: (row) => navigate({ to: `${DECISIONS_PATH}/${row.id}` }),
        messages: {
          loading: 'Loading…',
          empty: <p>No decisions yet.</p>,
          nothingFound: <p>No decision matches the filter.</p>,
          failed: query.error ? 'Failed to load: ' + query.error.message : undefined,
        },
      }}
    />
  )
}
```

The prop names (`header.actions`, how `query` accepts an infinite query, `ViewTabs`) must match `IndexPage`'s actual contract in `web/src/patterns/IndexPage.tsx`. Read it and the certified-queries route before writing, and adapt any prop that differs. Add the status `ViewTabs` exactly as certified-queries does.

- [ ] **Step 7: Check**

Run: `pnpm --dir web check`
Expected: PASS, including `archetype-guard.test.ts`.

- [ ] **Step 8: Commit**

```bash
git add app/web/spa.py app/web/router.py app/web/templates/_app_rail.html web/pages/decisions*.json web/src/features/decisions web/src/routes/decisions/index.tsx
git commit -m "Add the Decisions page"
```

### Task 10: Decision detail page with actions

**Files:**
- Create: `web/src/routes/decisions/$.tsx`
- Create: `web/src/features/decisions/sections.tsx`
- Create: `web/src/features/decisions/actions.tsx`

**Interfaces:**
- Consumes: `decisionsApi` from Task 9.
- Produces the route `/decisions/$id`.

- [ ] **Step 1: Sections** `web/src/features/decisions/sections.tsx`. These are pure render components:

```tsx
import type { Decision } from './types'

export function StatementSection({ row }: { row: Decision }) {
  return (
    <div>
      {!row.binding && <p><strong>Not binding</strong>: this decision is {row.status}. No agent follows it.</p>}
      <p>{row.statement}</p>
      {row.rationale && <p>{row.rationale}</p>}
    </div>
  )
}

export function ProvenanceSection({ row }: { row: Decision }) {
  return (
    <dl>
      <dt>Decided by</dt>
      <dd>{row.decided_by_name}, {row.decided_at.slice(0, 10)}</dd>
      <dt>Recorded</dt>
      <dd>{row.recorded_at.slice(0, 10)}</dd>
      {row.supersedes_id && (<><dt>Replaces</dt><dd><a href={`/decisions/${row.supersedes_id}`}>{row.supersedes_id}</a></dd></>)}
      {row.review_by && (<><dt>Review by</dt><dd>{row.review_by}{row.review_overdue ? ' (overdue)' : ''}</dd></>)}
      {row.retire_reason && (<><dt>Retired</dt><dd>{row.retire_reason}</dd></>)}
      {row.reject_note && (<><dt>Rejected</dt><dd>{row.reject_note}</dd></>)}
    </dl>
  )
}
```

Use the definition-list or key-value pattern from `web/src/patterns/` if the catalogue has one; it should replace the raw `<dl>`. Check `web/src/patterns/README.md` → key/value.

- [ ] **Step 2: Actions** `web/src/features/decisions/actions.tsx`. This builds the `DetailPage` header actions from the row and the caller. The server enforces rights, so a 403 is shown as a toast with the error code's text. An action either runs at once (`run`) or first asks for text (`ask`), which the route collects through the confirm-dialog pattern certification requests use (`useCertificationQueue`'s `dialog`):

```tsx
import type { decisionsApi } from './api'
import type { Decision } from './types'

type Client = ReturnType<typeof decisionsApi>

export type DecisionAction =
  | { kind: 'run'; label: string; run: () => Promise<Decision> }
  | { kind: 'ask'; label: string; prompt: 'Note' | 'Reason'; tone: 'danger'; submit: (text: string) => Promise<Decision> }

export function decisionActions(row: Decision, userId: string, client: Client): DecisionAction[] {
  const acts: DecisionAction[] = []
  const pending = row.status === 'pending'
  if (pending && row.decided_by_user_id === userId) {
    acts.push({ kind: 'run', label: 'Confirm', run: () => client.confirm(row.id) })
    acts.push({ kind: 'ask', label: 'Reject', prompt: 'Note', tone: 'danger', submit: (text) => client.reject(row.id, text) })
  }
  if (pending && row.recorded_by === userId && row.decided_by_user_id !== userId) {
    acts.push({ kind: 'ask', label: 'Withdraw', prompt: 'Note', tone: 'danger', submit: (text) => client.reject(row.id, text) })
  }
  if (row.status === 'active') {
    acts.push({ kind: 'run', label: 'Reaffirm', run: () => client.reaffirm(row.id, row.review_by ?? null) })
    acts.push({ kind: 'ask', label: 'Retire', prompt: 'Reason', tone: 'danger', submit: (text) => client.retire(row.id, text) })
  }
  return acts
}
```

- [ ] **Step 3: The detail route** `web/src/routes/decisions/$.tsx`. Mirror `web/src/routes/certified-queries/$.tsx`, with one `DetailPage<Decision>`:
  - sections `statement` (StatementSection) and `provenance` (ProvenanceSection);
  - the header title `row.title`, the eyebrow `'Decision'`, and back to `DECISIONS_PATH`;
  - actions from `decisionActions(row, bootstrap.user.id, client)`, each invalidating `['decisions']` on success;
  - a not-found state of "This decision does not exist or you cannot see it."

- [ ] **Step 4: Check and look at it**

Run: `pnpm --dir web check`, then open the dev server with `preview_start`.
1. Record a decision through the CLI and open `/decisions/<id>`.
2. Record one in another user's name and open it as that user: Confirm is offered.
3. Confirm it, and the page shows Binding.
Screenshot each state.

- [ ] **Step 5: Commit**

```bash
git add web/src/routes/decisions/\$.tsx web/src/features/decisions/sections.tsx web/src/features/decisions/actions.tsx
git commit -m "Add the decision detail page with confirm, reject, retire and reaffirm"
```

### Task 11: Record and supersede form

**Files:**
- Create: `web/src/routes/decisions/new.tsx`
- Create: `web/src/features/decisions/form.ts`
- Create: `web/pages/decisions.new.json` (same `route` block, `"path": "/decisions/new"`, `"title": "Record a decision"`)

**Interfaces:**
- Consumes: `decisionsApi.record` and `decisionsApi.supersede`; the domain list from `GET /api/memory/domains`, through the existing memory-domains client if `web/src/features/` has one (`grep -rn "/api/memory/domains" web/src/features`).
- Produces the route `/decisions/new?supersedes=<id>`.

- [ ] **Step 1: The form mapping** `web/src/features/decisions/form.ts`:

```ts
import type { DecisionInput } from './types'

export type DecisionFormValues = {
  title: string
  statement: string
  rationale: string
  domain_id: string
  decided_by_user_id: string
  review_by: string
}

export const emptyDecisionForm: DecisionFormValues = {
  title: '',
  statement: '',
  rationale: '',
  domain_id: '',
  decided_by_user_id: '',
  review_by: '',
}

export function toDecisionInput(v: DecisionFormValues): DecisionInput {
  return {
    title: v.title.trim(),
    statement: v.statement.trim(),
    rationale: v.rationale.trim() || null,
    domain_id: v.domain_id || null,
    decided_by_user_id: v.decided_by_user_id || null,
    review_by: v.review_by || null,
    source_refs: [],
  }
}
```

- [ ] **Step 2: The route** `web/src/routes/decisions/new.tsx`. Use one `FormPage` with one `FormSection` `decision` whose fields are:
  - `title` (text, required, max 200);
  - `statement` (textarea, required, max 2000, help "What was decided, phrased so an agent can follow it");
  - `rationale` (textarea, max 4000);
  - `domain_id` (select over memory domains, plus "Organization-wide (admins only)");
  - `decided_by_user_id` (user picker, empty = you; help "Someone else decided it? Name them; it stays pending, and binds nothing, until they confirm.");
  - `review_by` (date).

  Submitting calls `supersede(search.supersedes, toDecisionInput(values))` when `?supersedes` is set, else `record(...)`, then navigates to `/decisions/<id>`. Field kinds must be the ones `FormField` supports (`web/src/patterns/FormPage.tsx:121`); use the user picker the patterns catalogue offers. If there is none, use a text field for the user id and record the gap in the PR body. The detail page's Supersede action links to `/decisions/new?supersedes=<id>`.

- [ ] **Step 3: Check and look at it.** Run `pnpm --dir web check`, then in the preview record one decision for yourself (binding) and one for another user (pending). Screenshot both.

- [ ] **Step 4: Commit**

```bash
git add web/src/routes/decisions/new.tsx web/src/features/decisions/form.ts web/pages/decisions.new.json
git commit -m "Add the record-a-decision form"
```

### Task 12: User documentation, changelog, verification, PR D1b

**Files:**
- Create: `app/user_docs/company-decisions.md`
- Modify: `app/documentation.py` (`FEATURE_GATES` around line 165: `"company_decisions"`; `GATED_PATHS` around line 290: `"/decisions": "company_decisions"`)
- Create: `changelog.d/company-decisions-d1b.md`

- [ ] **Step 1: The gate** in `app/documentation.py`:

```python
def _gate_company_decisions() -> bool:
    from app.instance_config import get_company_decisions_enabled

    return bool(get_company_decisions_enabled())
```

Add `"company_decisions": _gate_company_decisions,` to `FEATURE_GATES` and `"/decisions": "company_decisions",` to `GATED_PATHS`.

- [ ] **Step 2: The page** `app/user_docs/company-decisions.md`. It names pages and links paths, and never gives directions by screen position:

```markdown
---
title: Company decisions
summary: Binding decisions your organization has made, who made them, and how {{ brand }}'s agents follow them.
section: Knowledge
order: 30
requires: company_decisions
---

A **company decision** is a rule your organization has settled, with who settled it and when, for example "an active customer is one with a paid invoice in the last 90 days". Every agent follows the binding ones and cites them; nothing in memory or in documents overrides them.

## Who can record one

People with **decision rights** on a memory domain, and admins. An admin gives a group decision rights for a domain on the [Access](/admin/access) page. Curating a domain's knowledge does not give decision rights.

## Recording a decision for someone else

If someone else made the decision ("the head of finance decided…"), name them as the decider. The decision then waits for them: it is **not binding** and no agent sees it until they confirm it on its page. They get a notice in their [Inbox](/notifications). They can also reject it. A decision you record as your own decision is binding at once.

## Changing a decision

What was decided never changes in place. To change it, record a decision that **supersedes** it; the old one stays in the log as superseded. To end a decision without a replacement, **retire** it with a reason. To confirm it still holds, **reaffirm** it and set its next review date.

## From the command line

    agnes decision list
    agnes decision record --title "Travel policy" --statement "Economy class for flights under 6 hours." --domain <domain-id>
    agnes decision confirm <decision-id>

See all decisions on the [Decisions](/decisions) page.
```

- [ ] **Step 3: Changelog fragment** `changelog.d/company-decisions-d1b.md`:

```markdown
### Added
- **A Decisions page.** Behind the `company_decisions` switch, `/decisions` lists the decisions you
  can see, shows each one with who decided it and what it replaced, and lets the named decider confirm
  or reject a decision recorded in their name. Owners can record, supersede, retire and reaffirm
  decisions there. A new user guide page, "Company decisions", explains it.
```

- [ ] **Step 4: Verify**

```bash
source .venv/bin/activate
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_user_docs.py tests/test_changelog_integrity.py -q
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q
pnpm --dir web check
```

Expected: everything passes.

- [ ] **Step 5: Push and open PR D1b.** Base it on `main` once D1a has merged; until then base it on D1a's branch and leave auto-merge off. The body carries the screenshots from Tasks 10 and 11, `Refs TEAG-293`, the spec link and the footer.

---

## Self-review notes

- **Spec coverage, D1 row:** table (T2), `decision_domain` grant (T3), record, pending → confirm/reject, edit, supersede, retire, reaffirm (T4, T5), REST (T5), CLI (T6), MCP read tools (T7), audit (T5, T7), switch (T1), React log, detail and record form (T9–T11), user doc (T12), C4 (T8).
- **Deliberately deferred**, with the stage that owns each:
  - bundle and `km_decisions.md`: D2;
  - `knowledge_search` leg: D2;
  - usage: D2;
  - requests: D3;
  - recurrence: D4;
  - expiry of unconfirmed pending records, and the `pending_confirmation_days` key: D7;
  - existence checks on `source_refs` types other than shape: D3, which introduces the types they point to.
- **Spec §5.2** says unconfirmed pending records expire after 30 days. D1 ships without expiry; a pending record waits until it is confirmed, rejected or withdrawn. D7 adds the expiry job. The PR body states this.
