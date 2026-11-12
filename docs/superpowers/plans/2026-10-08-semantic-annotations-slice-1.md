# Semantic annotations, slice 1: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An admin can submit a verified finding about one attribute of a source-owned semantic model. Approving it in the memory review queue applies the edit as a semantic annotation, which every reader of the model then receives, and which a later upstream sync never deletes.

**Architecture:** A Postgres-only `semantic_annotations` table holds Agnes's additions and corrections, kept apart from the source's stored document. `src/semantic/effective.py` merges a model's active annotations into its parsed document (`document_json`) and is the only way a content reader gets that document. A static guard enforces this. Findings open an M2 improvement proposal with `target_kind = "semantic_model"`. M2's `decide()` dispatches that kind to `src/semantic/annotation_review.py`, which writes the annotation inside the same transaction. Both sync sites reconcile annotations against the new upstream text (suspend on change, orphan on a missing object) and project effective documents.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 + Alembic (Postgres), Typer CLI, pytest, PyYAML.

**Execution:** subagent-driven (superpowers:subagent-driven-development), decided 2026-10-08. It starts once M2a (#3833) is on `main`. Tracking: #3839, part of #3258.

**Spec:** [`docs/superpowers/specs/2026-10-08-semantic-layer-edits-from-findings-design.md`](../specs/2026-10-08-semantic-layer-edits-from-findings-design.md), slice 1 (§12). This plan implements §4.4 (admin findings), §5.1 (addresses), §5.4 part 1 (the volatile-count lint), §6.1–§6.3 (proposal, annotations, and the drift rule's "not checked against data" branch), and §7 (distribution). Read §6–§7 before starting.

## Where slice 1 sits

| Slice | Content | State |
|---|---|---|
| M2a (memory rebuild, #3833) | `improvement_proposals`, review queue, `decide()` | **Prerequisite.** Branch `claude/corporate-memory-m2-proposals`; must be on `main` before Task 1 |
| **1 (this plan)** | annotations, effective document, admin findings, apply from the review queue, lint, conservative drift | — |
| 2 | data probes | later plan |
| 3 | landing, re-addressing, export, health findings | later plan |
| 4 | routing in the improvement agent, curators, Agnes-owned models, stopgap conversion | later plan |

## Global Constraints

- **No comments in code.** Added or changed lines carry no `#` comments and no docstrings that restate the signature. FastAPI route docstrings, MCP tool docstrings and Typer command docstrings are runtime text and are allowed.
- **Postgres-only app state (A3).** One new table through an Alembic revision, a `_pg.py` repo registered with the `PG` backend only, reached through `semantic_annotations_repo()`. No `src/db.py` step and no DuckDB repo.
- **A frozen pair is not extended.** `semantic_model_repo()` is a frozen DuckDB↔Postgres pair. This plan adds no method to it.
- **Fail clean on DuckDB.** Every new route answers the typed `501 requires_postgres_backend` on the DuckDB app-state backend. Resolve the repo before checking the switch, so DuckDB gets the 501 rather than a 409.
- **Switch:** `semantic_annotations`, config key `semantic_layer.annotations_enabled`, default `false`, `effect="live"`, no env var. While it is off: readers return stored documents unchanged, admin routes answer `409 {"error": "feature_disabled"}`, and stored annotations are kept.
- **Effective hash.** It equals the row's `content_hash` when a model has no active annotations. Otherwise it is `sha256(f"{content_hash}:{','.join(sorted(ids))}")`. The source's own hash is kept as `document_content_hash`.
- **Address grammar:** `<model id>#<segment>/…/<attribute>`. A segment is `<kind>:<percent-encoded name>`. Kinds are `dataset`, `field` (only under `dataset`), `metric`, `relationship`, `glossary`. Attributes are `description`, `ai_context`, and `definition` (glossary only). Relationships have no `description`.
- **Ops:** `append_caveat` targets `ai_context` only. `replace_text` targets `description`, `definition`, or a string `ai_context`.
- **Statuses:** `active`, `suspended`, `orphaned`, `retired`, `superseded`. `landed` is reserved for slice 3. Live means `active` or `suspended`.
- **Reviewer gate:** semantic proposals carry `domain_ids = []`, so M2's `_Reviewer.decides([])` already restricts them to admins. Do not add a curator path.
- **Verification note:** approving a semantic proposal whose `probe_verdict != "supports"` requires a non-blank `note`; without one it answers `422 verification_note_required`. In slice 1 that is every proposal.
- **Every new route needs:**
  - a `response_model`;
  - an audit posture in `src/audit_posture.py` and a `CATALOG` entry in `src/audit_events.py`, written with `log_safe`;
  - a CLI command;
  - an `_EXEMPT` entry in `tests/test_documentation_api_triple_surface.py` (no MCP tool);
  - a line in `docs/api-reference.md`;
  - a smoke class in `tests/db_pg/test_endpoints_smoke.py`;
  - parity-sweep exemptions.
- **Migration number.** Check the Alembic head right before creating the revision (`ls migrations/versions | sort | tail -3`). After M2 merges, the head will not be `0222`.
- **Venv.** Run `source .venv/bin/activate` before any pytest. The local gate is `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`.

## Review Focus

1. **Upstream removes or renames the annotated object.** A sync must orphan the annotation, and every reader keeps serving the rest of the document without raising. Covered by Task 6 `test_missing_address_orphans_and_is_not_applied` and Task 5 `test_an_unresolvable_annotation_is_skipped`.
2. **Two admins approve a `replace_text` on the same address.** The second gets `409 duplicate_live_annotation`, never a 500. Covered by Task 8 `test_a_second_live_replace_on_one_address_is_refused`.
3. **Annotation text with YAML-significant or non-ASCII characters** (`: `, `#`, quotes, `é`). The effective document still validates, and the YAML export round-trips. Covered by Task 5 `test_yaml_significant_text_still_validates` and Task 9 `test_export_serves_effective_yaml_for_an_annotated_model`.
4. **Switch turned off after annotations exist.** Readers return the stored document and the stored hash, and turning it back on restores the annotations. Covered by Task 5 `test_switch_off_returns_rows_unchanged` and Task 9 `test_switch_off_hides_annotations_from_readers`.
5. **Two spellings of one object** (`orders` and `Orders`). They must become one canonical address, so the uniqueness rules see one object. Covered by Task 8 `test_two_spellings_of_one_object_are_one_address`.
6. **A model pruned upstream, versus a document that briefly fails validation.** A real removal orphans the model's annotations, so a later model that reuses the id never inherits them. A sync with an invalid document orphans nothing, so a broken file upstream never discards approved edits. Covered by Task 6 `test_annotations_of_a_pruned_model_are_orphaned` and `test_a_sync_with_an_invalid_document_orphans_nothing`.
7. **A Keboola model whose stored slug was disambiguated** (`orders-1a2b`, model name `orders`). Address resolution must still find the model. Covered by Task 3 `test_single_model_document_resolves_whatever_the_slug`.

---

## File structure

| File | Responsibility |
|---|---|
| `src/models/semantic_annotations.py` | SQLAlchemy model `SemanticAnnotation` |
| `migrations/versions/<next>_semantic_annotations.py` | the table, its indexes and check constraints |
| `src/repositories/semantic_annotations_pg.py` | CRUD and status changes |
| `src/semantic/addresses.py` | parse an address, check an op, read and write the attribute text inside `document_json`, including glossary entries in the `AGNES` extension |
| `src/semantic/volatile_counts.py` | find hard-coded counts in proposed text |
| `src/semantic/effective.py` | the switch, applying annotations, the effective hash, `caveats_of`, `effective_rows` / `effective_row` |
| `src/semantic/scope_projection.py` | reconcile and make effective at sync time; re-project one `(source, source_ref)` scope |
| `src/semantic/annotation_review.py` | submit a finding; decide a semantic proposal inside M2's transaction; post-commit projection and audit |
| `src/semantic/ownership.py` | gains `is_source_owned(row)` |
| `app/api/semantic_annotations.py` | four routes |
| `app/api/memory_review.py` (M2) | `target_kind` filter, `new_text` edit, semantic fields in responses |
| `src/repositories/improvement_proposals_pg.py`, `src/corporate_memory/review.py`, `src/corporate_memory/policy.py` (M2) | `target_kind` support and dispatch |
| choke points (Task 7) | read through `effective_rows` |
| `cli/commands/admin_semantic.py`, `cli/commands/semantic_model.py`, `cli/commands/memory_admin.py` | CLI |

---

### Task 0: Start from a `main` that carries M2

**Files:** none.

- [ ] **Step 1: Confirm M2 is merged**

Run: `git fetch origin && git log origin/main --oneline -- src/corporate_memory/review.py | head -3`
Expected: at least one commit. If there is none, stop: M2 has not landed, and this plan edits its files.

- [ ] **Step 2: Branch from current `main`**

```bash
git switch -c feat/semantic-annotations-slice-1 origin/main
source .venv/bin/activate
ls migrations/versions | sort | tail -3
```

Write down the highest revision id. Task 2 builds on it.

---

### Task 1: The switch and its config section

**Files:**
- Modify: `app/switches.py` (append to `SWITCHES`)
- Modify: `app/api/admin.py` (`_SECTION_BASELINE_EFFECT`, `_KNOWN_FIELDS`)
- Modify: `docs/feature-flags.md` (row under "Current flags", and every other step of "How to add a switch")
- Test: `tests/test_semantic_annotations_switch.py`

**Interfaces:**
- Produces: `switch_value("semantic_annotations") -> bool`.

- [ ] **Step 1: Write the failing test**

```python
from app.switches import get_switch


def test_the_switch_is_declared_off_live_and_editable():
    switch = get_switch("semantic_annotations")
    assert switch.config_keys == ("semantic_layer", "annotations_enabled")
    assert switch.default is False
    assert switch.effect == "live"
    assert switch.editable is True
    assert switch.env_var == ""


def test_the_semantic_layer_section_is_classified_and_declared():
    from app.api import admin

    assert admin._SECTION_BASELINE_EFFECT["semantic_layer"] == "live"
    assert admin._KNOWN_FIELDS["semantic_layer"]["annotations_enabled"]["kind"] == "bool"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_semantic_annotations_switch.py -q`
Expected: FAIL with `KeyError: 'semantic_annotations'`.

- [ ] **Step 3: Declare the switch**

Append to `SWITCHES` in `app/switches.py`:

```python
    Switch(
        name="semantic_annotations",
        config_keys=("semantic_layer", "annotations_enabled"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Semantic annotations: an admin's reviewed caveats and corrections to a semantic model a source owns, "
            "kept apart from the source's document and merged into every reader. Postgres-only."
        ),
    ),
```

In `app/api/admin.py`, add `"semantic_layer": "live",` to `_SECTION_BASELINE_EFFECT`. Add this entry to `_KNOWN_FIELDS`:

```python
    "semantic_layer": {
        "annotations_enabled": {
            "kind": "bool",
            "default": _flag_default("semantic_layer", "annotations_enabled", False),
            "hint": "Merge approved semantic annotations into every reader of a source-owned semantic model.",
        },
    },
```

Add the row to `docs/feature-flags.md` under "Current flags":

`` | `semantic_annotations` | `semantic_layer.annotations_enabled` | — (no environment override) | `false` | yes | Merges approved semantic annotations into every reader of a source-owned semantic model. Postgres-only. Live: document readers follow on the next call; projected glossary, metric and column descriptions follow at each source's next sync. | ``

Then follow the remaining steps of "How to add a switch" in that file, including the `CONTRIBUTING.md` sync-map row if step 5 requires one.

- [ ] **Step 4: Run it to verify it passes**

Run: `.venv/bin/pytest tests/test_semantic_annotations_switch.py tests/test_switches*.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add app/switches.py app/api/admin.py docs/feature-flags.md tests/test_semantic_annotations_switch.py CONTRIBUTING.md
git commit -m "feat(semantic): add the semantic_annotations switch"
```

---

### Task 2: Table, model and repository

**Files:**
- Create: `src/models/semantic_annotations.py`
- Modify: `src/models/__init__.py` (import and `__all__`)
- Create: `migrations/versions/<next>_semantic_annotations.py`
- Modify: `migrations/shipped_revision_ids.txt` (append the id)
- Create: `src/repositories/semantic_annotations_pg.py`
- Modify: `src/repositories/__init__.py` (`_REGISTRY` entry, factory, `__all__`)
- Test: `tests/db_pg/test_semantic_annotations_pg.py`

**Interfaces:**
- Produces:
  - Constants: `ACTIVE`, `SUSPENDED`, `ORPHANED`, `RETIRED`, `SUPERSEDED`, `LIVE_STATUSES`, `OPS`.
  - `SemanticAnnotationsPgRepository(engine)` with these methods:
    - `create(*, model_id, model_source, model_source_ref, model_slug, address, upstream_id, op, text, base_text, base_hash, proposal_id, created_by, supersedes_id=None, conn=None) -> dict`
    - `get(annotation_id) -> dict | None`
    - `list(*, model_id=None, status=None, limit=200) -> list[dict]`
    - `live_by_model(model_ids, *, statuses=("active",)) -> dict[str, list[dict]]`
    - `lock(annotation_id, *, conn) -> dict | None`
    - `set_status(annotation_id, *, status, reason=None, conn=None) -> bool`
    - `has_live_replace(address, *, conn=None) -> bool`
    - `live_for_scope(source, source_ref) -> list[dict]`
  - Factory: `semantic_annotations_repo()`.

- [ ] **Step 1: Write the failing test**

```python
from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg


def _repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg
    from src.models.semantic_annotations import SemanticAnnotation

    db_pg.dispose()
    engine = db_pg.get_engine()
    SemanticAnnotation.__table__.create(engine, checkfirst=True)
    from src.repositories.semantic_annotations_pg import SemanticAnnotationsPgRepository

    return SemanticAnnotationsPgRepository(engine)


def _create(repo, *, address="git/repo-a/retail#dataset:orders/ai_context", op="append_caveat", text="caveat"):
    return repo.create(
        model_id="git/repo-a/retail",
        model_source="git",
        model_source_ref="repo-a",
        model_slug="retail",
        address=address,
        upstream_id=None,
        op=op,
        text=text,
        base_text="",
        base_hash="h0",
        proposal_id="prop_1",
        created_by="u1",
    )


def test_create_and_get_round_trip(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    row = _create(repo)
    assert row["id"].startswith("sann_")
    assert row["status"] == "active"
    assert repo.get(row["id"])["text"] == "caveat"


def test_live_by_model_groups_active_rows_only(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    kept = _create(repo, text="one")
    gone = _create(repo, text="two")
    assert repo.set_status(gone["id"], status="retired", reason="test") is True
    grouped = repo.live_by_model(["git/repo-a/retail", "other"])
    assert [r["id"] for r in grouped["git/repo-a/retail"]] == [kept["id"]]
    assert "other" not in grouped


def test_set_status_only_moves_live_rows(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    row = _create(repo)
    assert repo.set_status(row["id"], status="retired") is True
    assert repo.set_status(row["id"], status="suspended") is False


def test_one_live_replace_per_address(pg_engine, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    repo = _repo(pg_engine, monkeypatch)
    address = "git/repo-a/retail#dataset:orders/description"
    _create(repo, address=address, op="replace_text", text="a")
    assert repo.has_live_replace(address) is True
    with pytest.raises(IntegrityError):
        _create(repo, address=address, op="replace_text", text="b")


def test_live_for_scope_matches_source_and_ref(pg_engine, monkeypatch):
    repo = _repo(pg_engine, monkeypatch)
    row = _create(repo)
    assert [r["id"] for r in repo.live_for_scope("git", "repo-a")] == [row["id"]]
    assert repo.live_for_scope("git", None) == []
    assert repo.live_for_scope("upload", "repo-a") == []


def test_unknown_op_is_rejected_by_the_table(pg_engine, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    repo = _repo(pg_engine, monkeypatch)
    with pytest.raises(IntegrityError):
        _create(repo, op="delete_everything")
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_semantic_annotations_pg.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.models.semantic_annotations'`.

- [ ] **Step 3: Write the model**

`src/models/semantic_annotations.py`:

```python
from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SemanticAnnotation(Base):
    __tablename__ = "semantic_annotations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    model_id: Mapped[str] = mapped_column(String, nullable=False)
    model_source: Mapped[str] = mapped_column(String, nullable=False)
    model_source_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    model_slug: Mapped[str] = mapped_column(String, nullable=False)
    address: Mapped[str] = mapped_column(String, nullable=False)
    upstream_id: Mapped[str | None] = mapped_column(String, nullable=True)
    op: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    base_text: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    base_hash: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    status_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    proposal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    supersedes_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint("op IN ('append_caveat', 'replace_text')", name="ck_semantic_annotations_op"),
        CheckConstraint(
            "status IN ('active', 'suspended', 'orphaned', 'retired', 'superseded', 'landed')",
            name="ck_semantic_annotations_status",
        ),
        Index("idx_semantic_annotations_model_status", "model_id", "status"),
        Index(
            "uq_semantic_annotations_live_replace",
            "address",
            unique=True,
            postgresql_where=text("op = 'replace_text' AND status IN ('active', 'suspended')"),
        ),
    )
```

Add `from src.models.semantic_annotations import SemanticAnnotation` to `src/models/__init__.py` and `"SemanticAnnotation"` to its `__all__`.

- [ ] **Step 4: Write the migration**

`migrations/versions/<NNNN>_semantic_annotations.py`. `<NNNN>` is the head from Task 0 plus one, and `down_revision` is that head's id.

```python
"""semantic_annotations: Agnes-side caveats and corrections to source-owned semantic models

Revision ID: <NNNN>_semantic_annotations
Revises: <head id>
Create Date: 2026-10-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "<NNNN>_semantic_annotations"
down_revision: str | None = "<head id>"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "semantic_annotations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("model_id", sa.String(), nullable=False),
        sa.Column("model_source", sa.String(), nullable=False),
        sa.Column("model_source_ref", sa.String(), nullable=True),
        sa.Column("model_slug", sa.String(), nullable=False),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("upstream_id", sa.String(), nullable=True),
        sa.Column("op", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("base_text", sa.Text(), server_default="", nullable=False),
        sa.Column("base_hash", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default="active", nullable=False),
        sa.Column("status_reason", sa.String(), nullable=True),
        sa.Column("proposal_id", sa.String(), nullable=True),
        sa.Column("supersedes_id", sa.String(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=True),
        _timestamp("created_at"),
        _timestamp("status_changed_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("op IN ('append_caveat', 'replace_text')", name="ck_semantic_annotations_op"),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'orphaned', 'retired', 'superseded', 'landed')",
            name="ck_semantic_annotations_status",
        ),
    )
    op.create_index("idx_semantic_annotations_model_status", "semantic_annotations", ["model_id", "status"])
    op.create_index(
        "uq_semantic_annotations_live_replace",
        "semantic_annotations",
        ["address"],
        unique=True,
        postgresql_where=sa.text("op = 'replace_text' AND status IN ('active', 'suspended')"),
    )


def downgrade() -> None:
    op.drop_index("uq_semantic_annotations_live_replace", table_name="semantic_annotations")
    op.drop_index("idx_semantic_annotations_model_status", table_name="semantic_annotations")
    op.drop_table("semantic_annotations")
```

Append `<NNNN>_semantic_annotations` as the last line of `migrations/shipped_revision_ids.txt`.

- [ ] **Step 5: Write the repository**

`src/repositories/semantic_annotations_pg.py`:

```python
from __future__ import annotations

import secrets
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.models.semantic_annotations import SemanticAnnotation

ACTIVE = "active"
SUSPENDED = "suspended"
ORPHANED = "orphaned"
RETIRED = "retired"
SUPERSEDED = "superseded"
LIVE_STATUSES = (ACTIVE, SUSPENDED)
OPS = ("append_caveat", "replace_text")


def _annotation_id() -> str:
    return f"sann_{secrets.token_hex(8)}"


class SemanticAnnotationsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._table = SemanticAnnotation.__table__

    @contextmanager
    def _conn(self, conn: Connection | None) -> Iterator[Connection]:
        if conn is not None:
            yield conn
            return
        with self._engine.begin() as owned:
            yield owned

    def create(
        self,
        *,
        model_id: str,
        model_source: str,
        model_source_ref: str | None,
        model_slug: str,
        address: str,
        upstream_id: str | None,
        op: str,
        text: str,
        base_text: str,
        base_hash: str,
        proposal_id: str | None,
        created_by: str | None,
        supersedes_id: str | None = None,
        conn: Connection | None = None,
    ) -> dict:
        annotation_id = _annotation_id()
        with self._conn(conn) as c:
            c.execute(
                sa.insert(self._table).values(
                    id=annotation_id,
                    model_id=model_id,
                    model_source=model_source,
                    model_source_ref=model_source_ref,
                    model_slug=model_slug,
                    address=address,
                    upstream_id=upstream_id,
                    op=op,
                    text=text,
                    base_text=base_text,
                    base_hash=base_hash,
                    proposal_id=proposal_id,
                    supersedes_id=supersedes_id,
                    created_by=created_by,
                )
            )
            row = c.execute(sa.select(self._table).where(self._table.c.id == annotation_id)).first()
            return dict(row._mapping)

    def get(self, annotation_id: str) -> dict | None:
        with self._engine.connect() as conn:
            row = conn.execute(sa.select(self._table).where(self._table.c.id == annotation_id)).first()
            return dict(row._mapping) if row is not None else None

    def list(self, *, model_id: str | None = None, status: str | None = None, limit: int = 200) -> list[dict]:
        stmt = sa.select(self._table).order_by(self._table.c.created_at.desc(), self._table.c.id).limit(limit)
        if model_id is not None:
            stmt = stmt.where(self._table.c.model_id == model_id)
        if status is not None:
            stmt = stmt.where(self._table.c.status == status)
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]

    def live_by_model(
        self, model_ids: Sequence[str], *, statuses: Sequence[str] = (ACTIVE,)
    ) -> dict[str, list[dict]]:
        if not model_ids:
            return {}
        stmt = (
            sa.select(self._table)
            .where(self._table.c.model_id.in_(list(model_ids)), self._table.c.status.in_(list(statuses)))
            .order_by(self._table.c.created_at, self._table.c.id)
        )
        grouped: dict[str, list[dict]] = {}
        with self._engine.connect() as conn:
            for row in conn.execute(stmt):
                data = dict(row._mapping)
                grouped.setdefault(data["model_id"], []).append(data)
        return grouped

    def lock(self, annotation_id: str, *, conn: Connection) -> dict | None:
        row = conn.execute(
            sa.select(self._table).where(self._table.c.id == annotation_id).with_for_update()
        ).first()
        return dict(row._mapping) if row is not None else None

    def set_status(
        self, annotation_id: str, *, status: str, reason: str | None = None, conn: Connection | None = None
    ) -> bool:
        with self._conn(conn) as c:
            result = c.execute(
                sa.update(self._table)
                .where(self._table.c.id == annotation_id, self._table.c.status.in_(LIVE_STATUSES))
                .values(status=status, status_reason=reason, status_changed_at=sa.func.now())
            )
            return result.rowcount == 1

    def has_live_replace(self, address: str, *, conn: Connection | None = None) -> bool:
        stmt = sa.select(self._table.c.id).where(
            self._table.c.address == address,
            self._table.c.op == "replace_text",
            self._table.c.status.in_(LIVE_STATUSES),
        )
        with self._conn(conn) as c:
            return c.execute(stmt).first() is not None

    def live_for_scope(self, source: str, source_ref: str | None) -> list[dict]:
        ref = self._table.c.model_source_ref
        stmt = sa.select(self._table).where(
            self._table.c.model_source == source,
            ref.is_(None) if source_ref is None else ref == source_ref,
            self._table.c.status.in_(LIVE_STATUSES),
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]
```

In `src/repositories/__init__.py`, add to `_REGISTRY`:

```python
    "semantic_annotations": {
        PG: ("src.repositories.semantic_annotations_pg", "SemanticAnnotationsPgRepository"),
    },
```

Add the factory next to `memory_signals_repo`, and list it in `__all__`:

```python
def semantic_annotations_repo() -> Any:
    return _build("semantic_annotations")
```

- [ ] **Step 6: Run the tests and the migration guards**

Run: `.venv/bin/pytest tests/db_pg/test_semantic_annotations_pg.py tests/test_alembic_revision_ratchet.py tests/db_pg/test_alembic_skeleton.py tests/db_pg/test_alembic_roundtrip.py tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py -q`
Expected: PASS. Then run `alembic heads` (with the venv) and confirm it prints exactly one head.

- [ ] **Step 7: Commit**

```bash
git add src/models/semantic_annotations.py src/models/__init__.py migrations/versions/*_semantic_annotations.py migrations/shipped_revision_ids.txt src/repositories/semantic_annotations_pg.py src/repositories/__init__.py tests/db_pg/test_semantic_annotations_pg.py
git commit -m "feat(semantic): add the semantic_annotations table and repository"
```

---

### Task 3: Addresses

**Files:**
- Create: `src/semantic/addresses.py`
- Test: `tests/test_semantic_addresses.py`

**Interfaces:**
- Produces:
  - `AddressError(code)` with `.code`.
  - `Address(model_id: str, segments: tuple[tuple[str, str], ...], attribute: str)`, which has `.model_slug`, `.path`, and `str()` giving the canonical text.
  - `parse_address(text) -> Address`
  - `check_op(address, op) -> None`
  - `select_model(document_json, slug) -> dict`
  - `glossary_entries(model) -> list[dict]`
  - `read_text(document_json, address) -> str`
  - `write_text(document_json, address, op, text) -> None` (mutates)
  - `provenance_owner(document_json, address) -> dict`
  - `canonical(document_json, address) -> Address`, the same address spelled with the document's own names
  - `text_hash(text) -> str`
  - `AGNES_VENDOR = "AGNES"`

- [ ] **Step 1: Write the failing test**

```python
import copy
import json

import pytest

from src.semantic.addresses import (
    AddressError,
    canonical,
    check_op,
    parse_address,
    provenance_owner,
    read_text,
    select_model,
    text_hash,
    write_text,
)
from src.semantic.document_validation import SPEC_VERSION

DOC = {
    "version": SPEC_VERSION,
    "semantic_model": [
        {
            "name": "retail",
            "description": "Retail model",
            "custom_extensions": [
                {"vendor_name": "AGNES", "data": json.dumps({"glossary": [{"term": "Order", "definition": "Old"}]})}
            ],
            "datasets": [
                {
                    "name": "orders",
                    "source": "db.public.orders",
                    "description": "Orders",
                    "ai_context": "Use for sales.",
                    "fields": [
                        {
                            "name": "status",
                            "description": "Order status",
                            "ai_context": {"instructions": "Codes", "synonyms": ["state"]},
                            "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "status"}]},
                        },
                        {
                            "name": "close date",
                            "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "close_date"}]},
                        },
                    ],
                }
            ],
            "metrics": [
                {"name": "revenue", "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "SUM(x)"}]}}
            ],
            "relationships": [],
        }
    ]
}

MODEL_ID = "git/repo-a/retail"


def test_parse_round_trips_and_encodes_names():
    address = parse_address(f"{MODEL_ID}#dataset:orders/field:close%20date/ai_context")
    assert address.model_id == MODEL_ID
    assert address.segments == (("dataset", "orders"), ("field", "close date"))
    assert address.attribute == "ai_context"
    assert address.model_slug == "retail"
    assert str(address) == f"{MODEL_ID}#dataset:orders/field:close%20date/ai_context"


@pytest.mark.parametrize(
    "text",
    [
        "no-hash",
        f"{MODEL_ID}#",
        f"{MODEL_ID}#field:x/ai_context",
        f"{MODEL_ID}#dataset:orders/metric:x/ai_context",
        f"{MODEL_ID}#dataset:/ai_context",
        f"{MODEL_ID}#dataset:orders/colour",
        f"{MODEL_ID}#glossary:Order/description",
        f"{MODEL_ID}#dataset:orders/definition",
        f"{MODEL_ID}#relationship:a_b/description",
    ],
)
def test_invalid_addresses_are_refused(text):
    with pytest.raises(AddressError) as exc:
        parse_address(text)
    assert exc.value.code == "invalid_address"


def test_append_is_only_for_ai_context():
    with pytest.raises(AddressError) as exc:
        check_op(parse_address(f"{MODEL_ID}#dataset:orders/description"), "append_caveat")
    assert exc.value.code == "op_not_allowed_for_attribute"
    check_op(parse_address(f"{MODEL_ID}#dataset:orders/ai_context"), "append_caveat")
    check_op(parse_address(f"{MODEL_ID}#glossary:Order/definition"), "replace_text")


def test_read_text_covers_every_attribute_shape():
    doc = copy.deepcopy(DOC)
    assert read_text(doc, parse_address(f"{MODEL_ID}#description")) == "Retail model"
    assert read_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/ai_context")) == "Use for sales."
    assert read_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/field:status/ai_context")) == "Codes"
    assert read_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/field:close%20date/ai_context")) == ""
    assert read_text(doc, parse_address(f"{MODEL_ID}#glossary:order/definition")) == "Old"


def test_missing_objects_raise_address_not_found():
    with pytest.raises(AddressError) as exc:
        read_text(copy.deepcopy(DOC), parse_address(f"{MODEL_ID}#dataset:nope/description"))
    assert exc.value.code == "address_not_found"


def test_append_to_string_structured_and_missing_ai_context():
    doc = copy.deepcopy(DOC)
    write_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/ai_context"), "append_caveat", "Sentinel 'N/A' means null.")
    write_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/field:status/ai_context"), "append_caveat", "Always 0.")
    write_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/field:close%20date/ai_context"), "append_caveat", "No signed date.")
    dataset = doc["semantic_model"][0]["datasets"][0]
    assert dataset["ai_context"] == "Use for sales.\nSentinel 'N/A' means null."
    assert dataset["fields"][0]["ai_context"] == {"instructions": "Codes\nAlways 0.", "synonyms": ["state"]}
    assert dataset["fields"][1]["ai_context"] == {"instructions": "No signed date."}


def test_replace_description_and_glossary_definition():
    doc = copy.deepcopy(DOC)
    write_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/description"), "replace_text", "Orders, all channels")
    write_text(doc, parse_address(f"{MODEL_ID}#glossary:Order/definition"), "replace_text", "New")
    assert doc["semantic_model"][0]["datasets"][0]["description"] == "Orders, all channels"
    data = json.loads(doc["semantic_model"][0]["custom_extensions"][0]["data"])
    assert data["glossary"][0]["definition"] == "New"


def test_replace_refuses_a_structured_ai_context():
    with pytest.raises(AddressError) as exc:
        write_text(
            copy.deepcopy(DOC),
            parse_address(f"{MODEL_ID}#dataset:orders/field:status/ai_context"),
            "replace_text",
            "x",
        )
    assert exc.value.code == "op_not_allowed_for_attribute"


def test_glossary_provenance_lives_on_the_model():
    doc = copy.deepcopy(DOC)
    owner = provenance_owner(doc, parse_address(f"{MODEL_ID}#glossary:Order/definition"))
    assert owner is doc["semantic_model"][0]


def test_single_model_document_resolves_whatever_the_slug():
    doc = copy.deepcopy(DOC)
    assert select_model(doc, "retail-1a2b")["name"] == "retail"
    address = parse_address("keboola_metastore/conn-1/retail-1a2b#dataset:orders/description")
    assert read_text(doc, address) == "Orders"


def test_canonical_uses_the_document_spelling():
    doc = copy.deepcopy(DOC)
    spelled = canonical(doc, parse_address(f"{MODEL_ID}#dataset:ORDERS/field:Status/ai_context"))
    assert str(spelled) == f"{MODEL_ID}#dataset:orders/field:status/ai_context"
    term = canonical(doc, parse_address(f"{MODEL_ID}#glossary:order/definition"))
    assert str(term) == f"{MODEL_ID}#glossary:Order/definition"


def test_text_hash_is_stable():
    assert text_hash("a") == text_hash("a")
    assert text_hash("a") != text_hash("b")
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_semantic_addresses.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.semantic.addresses'`.

- [ ] **Step 3: Write the module**

`src/semantic/addresses.py`:

```python
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, unquote

AGNES_VENDOR = "AGNES"
_LEAF_KINDS = {"dataset", "metric", "relationship", "glossary"}
_ATTRIBUTES = {"description", "ai_context", "definition"}
_SHAPES = {
    (): {"description", "ai_context"},
    ("dataset",): {"description", "ai_context"},
    ("dataset", "field"): {"description", "ai_context"},
    ("metric",): {"description", "ai_context"},
    ("relationship",): {"ai_context"},
    ("glossary",): {"definition"},
}
_COLLECTIONS = {"dataset": "datasets", "field": "fields", "metric": "metrics", "relationship": "relationships"}


class AddressError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Address:
    model_id: str
    segments: tuple[tuple[str, str], ...]
    attribute: str

    @property
    def model_slug(self) -> str:
        return self.model_id.rsplit("/", 1)[-1]

    @property
    def path(self) -> str:
        parts = [f"{kind}:{quote(name, safe='')}" for kind, name in self.segments]
        return "/".join([*parts, self.attribute])

    def __str__(self) -> str:
        return f"{self.model_id}#{self.path}"


def parse_address(text: str) -> Address:
    model_id, sep, path = str(text).rpartition("#")
    if not sep or not model_id or not path:
        raise AddressError("invalid_address")
    parts = path.split("/")
    attribute = parts[-1]
    segments: list[tuple[str, str]] = []
    for part in parts[:-1]:
        kind, colon, raw_name = part.partition(":")
        name = unquote(raw_name)
        if not colon or not name or (kind not in _LEAF_KINDS and kind != "field"):
            raise AddressError("invalid_address")
        segments.append((kind, name))
    kinds = tuple(kind for kind, _ in segments)
    if attribute not in _ATTRIBUTES or attribute not in _SHAPES.get(kinds, set()):
        raise AddressError("invalid_address")
    return Address(model_id=model_id, segments=tuple(segments), attribute=attribute)


def check_op(address: Address, op: str) -> None:
    if op == "append_caveat" and address.attribute != "ai_context":
        raise AddressError("op_not_allowed_for_attribute")
    if op not in ("append_caveat", "replace_text"):
        raise AddressError("invalid_op")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def select_model(document_json: dict, slug: str) -> dict:
    models = [m for m in (document_json or {}).get("semantic_model") or [] if isinstance(m, dict)]
    if len(models) == 1:
        return models[0]
    for model in models:
        if str(model.get("name") or "").casefold() == slug.casefold():
            return model
    raise AddressError("address_not_found")


def _is_agnes(ext: Any) -> bool:
    return isinstance(ext, dict) and str(ext.get("vendor_name") or "").casefold() == AGNES_VENDOR.casefold()


def _decoded(ext: dict) -> dict | None:
    raw = ext.get("data")
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def glossary_entries(model: dict) -> list[dict]:
    entries: list[dict] = []
    for ext in model.get("custom_extensions") or []:
        if not _is_agnes(ext):
            continue
        data = _decoded(ext)
        glossary = data.get("glossary") if data else None
        if isinstance(glossary, list):
            entries.extend(g for g in glossary if isinstance(g, dict) and g.get("term"))
    return entries


def _named(items: Any, name: str) -> dict:
    for item in items or []:
        if isinstance(item, dict) and str(item.get("name") or "").casefold() == name.casefold():
            return item
    raise AddressError("address_not_found")


def _object(document_json: dict, address: Address) -> dict:
    current = select_model(document_json, address.model_slug)
    for kind, name in address.segments:
        current = _named(current.get(_COLLECTIONS[kind]), name)
    return current


def _glossary_slot(document_json: dict, address: Address) -> tuple[dict, dict, dict]:
    model = select_model(document_json, address.model_slug)
    term = address.segments[0][1].casefold()
    for ext in model.get("custom_extensions") or []:
        if not _is_agnes(ext):
            continue
        data = _decoded(ext)
        glossary = data.get("glossary") if data else None
        for entry in glossary if isinstance(glossary, list) else []:
            if isinstance(entry, dict) and str(entry.get("term") or "").casefold() == term:
                return ext, data, entry
    raise AddressError("address_not_found")


def _is_glossary(address: Address) -> bool:
    return bool(address.segments) and address.segments[0][0] == "glossary"


def read_text(document_json: dict, address: Address) -> str:
    if _is_glossary(address):
        return str(_glossary_slot(document_json, address)[2].get("definition") or "")
    value = _object(document_json, address).get(address.attribute)
    if isinstance(value, dict):
        return str(value.get("instructions") or "")
    return str(value or "")


def _appended(current: str, text: str) -> str:
    current = current.rstrip()
    return f"{current}\n{text}" if current else text


def write_text(document_json: dict, address: Address, op: str, text: str) -> None:
    check_op(address, op)
    if _is_glossary(address):
        ext, data, entry = _glossary_slot(document_json, address)
        entry["definition"] = text
        ext["data"] = data if isinstance(ext.get("data"), dict) else json.dumps(data, ensure_ascii=False)
        return
    obj = _object(document_json, address)
    current = obj.get(address.attribute)
    if op == "replace_text":
        if isinstance(current, dict):
            raise AddressError("op_not_allowed_for_attribute")
        obj[address.attribute] = text
        return
    if isinstance(current, dict):
        current["instructions"] = _appended(str(current.get("instructions") or ""), text)
    elif current:
        obj[address.attribute] = _appended(str(current), text)
    else:
        obj[address.attribute] = {"instructions": text}


def provenance_owner(document_json: dict, address: Address) -> dict:
    if _is_glossary(address):
        return select_model(document_json, address.model_slug)
    return _object(document_json, address)


def canonical(document_json: dict, address: Address) -> Address:
    if _is_glossary(address):
        entry = _glossary_slot(document_json, address)[2]
        return Address(address.model_id, (("glossary", str(entry["term"])),), address.attribute)
    current = select_model(document_json, address.model_slug)
    segments: list[tuple[str, str]] = []
    for kind, name in address.segments:
        current = _named(current.get(_COLLECTIONS[kind]), name)
        segments.append((kind, str(current["name"])))
    return Address(address.model_id, tuple(segments), address.attribute)
```

Addresses are stored in their canonical spelling (Task 8). The table's unique index and the open-proposal lookup compare address strings, so two spellings of one object must never both reach it.

- [ ] **Step 4: Run it to verify it passes**

Run: `.venv/bin/pytest tests/test_semantic_addresses.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/semantic/addresses.py tests/test_semantic_addresses.py
git commit -m "feat(semantic): parse, read and write semantic-model object addresses"
```

---

### Task 4: The volatile-count lint

**Files:**
- Create: `src/semantic/volatile_counts.py`
- Test: `tests/test_semantic_volatile_counts.py`

**Interfaces:**
- Consumes: `glossary_entries` (Task 3).
- Produces:
  - `VolatileCount(number: str, noun: str, excerpt: str)` with `.to_dict()`
  - `find_volatile_counts(text: str, nouns: Sequence[str]) -> list[VolatileCount]`
  - `nouns_from_document(document_json: dict) -> list[str]`

- [ ] **Step 1: Write the failing test**

```python
import json

import pytest

from src.semantic.volatile_counts import find_volatile_counts, nouns_from_document

NOUNS = ["instance", "opportunity", "glossary term", "orders"]


@pytest.mark.parametrize(
    "text, number",
    [
        ("There are 7 instances in CRM.", "7"),
        ("The pipeline holds 62 current opportunities.", "62"),
        ("We track 16 glossary terms.", "16"),
        ("About 1,250 orders a day.", "1,250"),
    ],
)
def test_counts_next_to_a_known_noun_are_found(text, number):
    found = find_volatile_counts(text, NOUNS)
    assert [f.number for f in found] == [number]


@pytest.mark.parametrize(
    "text",
    [
        "Orders before 2019 instances were migrated.",
        "Use the 3rd instance.",
        "Placeholder rows dated 1900-01-01 inflate sums.",
        "One instance per tenant.",
        "1 instance is the sentinel.",
        "The value '7 instances' is a label, not a count.",
        "Duration is 5 hours per opportunity.",
        "Version v2 instances are retired.",
        "Rows with status 0 are placeholders.",
    ],
)
def test_allowed_numbers_pass(text):
    assert find_volatile_counts(text, NOUNS) == []


def test_no_nouns_means_no_findings():
    assert find_volatile_counts("There are 7 instances.", []) == []


def test_nouns_come_from_datasets_and_glossary():
    doc = {
        "semantic_model": [
            {
                "name": "crm",
                "datasets": [{"name": "crm_opportunity", "source": "in.c-crm.opportunity"}],
                "custom_extensions": [
                    {"vendor_name": "AGNES", "data": json.dumps({"glossary": [{"term": "Instance", "definition": "x"}]})}
                ],
            }
        ]
    }
    nouns = nouns_from_document(doc)
    assert "crm opportunity" in nouns
    assert "opportunity" in nouns
    assert "instance" in nouns
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_semantic_volatile_counts.py -q`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Write the module**

`src/semantic/volatile_counts.py`:

```python
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from src.semantic.addresses import glossary_entries

_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`")


@dataclass(frozen=True)
class VolatileCount:
    number: str
    noun: str
    excerpt: str

    def to_dict(self) -> dict:
        return asdict(self)


def _normalised(name: str) -> str:
    return " ".join(str(name).replace("_", " ").replace(".", " ").split()).casefold()


def _variants(noun: str) -> set[str]:
    base = _normalised(noun)
    if not base:
        return set()
    out = {base}
    if base.endswith("s"):
        out.add(base[:-1])
    else:
        out.add(f"{base}s")
    if base.endswith("y"):
        out.add(f"{base[:-1]}ies")
    return out


def _noun_alternation(nouns: Sequence[str]) -> str:
    variants: set[str] = set()
    for noun in nouns:
        variants |= _variants(noun)
    escaped = sorted((re.escape(v).replace(r"\ ", r"\s+") for v in variants), key=len, reverse=True)
    return "|".join(escaped)


def find_volatile_counts(text: str, nouns: Sequence[str]) -> list[VolatileCount]:
    alternation = _noun_alternation(nouns)
    if not alternation:
        return []
    pattern = re.compile(
        r"(?<![\w#$.,/:'-])(\d{1,3}(?:,\d{3})+|\d+)(?![\w.,/:%'-])\s+(?:[a-z][\w-]*\s+){0,1}?("
        + alternation
        + r")\b",
        re.IGNORECASE,
    )
    masked = _QUOTED.sub(lambda m: " " * len(m.group(0)), text)
    found: list[VolatileCount] = []
    for match in pattern.finditer(masked):
        raw = match.group(1)
        value = int(raw.replace(",", ""))
        if value < 2:
            continue
        if len(raw) == 4 and 1900 <= value <= 2100:
            continue
        found.append(VolatileCount(number=raw, noun=match.group(2), excerpt=text[match.start() : match.end()]))
    return found


def nouns_from_document(document_json: dict) -> list[str]:
    nouns: set[str] = set()
    for model in (document_json or {}).get("semantic_model") or []:
        if not isinstance(model, dict):
            continue
        for dataset in model.get("datasets") or []:
            if not isinstance(dataset, dict):
                continue
            for name in (dataset.get("name"), str(dataset.get("source") or "").rsplit(".", 1)[-1]):
                normalised = _normalised(name or "")
                if normalised:
                    nouns.add(normalised)
                    nouns.add(normalised.split()[-1])
        for entry in glossary_entries(model):
            normalised = _normalised(entry.get("term") or "")
            if normalised:
                nouns.add(normalised)
    return sorted(nouns)
```

- [ ] **Step 4: Run it to verify it passes**

Run: `.venv/bin/pytest tests/test_semantic_volatile_counts.py -q`
Expected: PASS. The window of at most one word between the number and the noun is what lets `"62 current opportunities"` match while `"5 hours per opportunity"` does not; widening it brings that false positive back.

- [ ] **Step 5: Commit**

```bash
git add src/semantic/volatile_counts.py tests/test_semantic_volatile_counts.py
git commit -m "feat(semantic): refuse hard-coded counts in proposed semantic text"
```

---

### Task 5: The effective document

**Files:**
- Create: `src/semantic/effective.py`
- Test: `tests/test_semantic_effective.py`

**Interfaces:**
- Consumes: Task 3 functions; `semantic_annotations_repo` (Task 2); `switch_value` (Task 1).
- Produces:
  - `annotations_enabled() -> bool`
  - `apply_annotations(document_json: dict, annotations: Sequence[dict]) -> dict`, which returns a new dict
  - `effective_hash(content_hash: str, annotation_ids: Sequence[str]) -> str`
  - `annotations_of(obj: dict) -> list[dict]`
  - `caveats_of(obj: dict) -> list[str]`
  - `active_annotations_by_model(model_ids: Sequence[str]) -> dict[str, list[dict]]`
  - `effective_rows(rows: Sequence[dict]) -> list[dict]`
  - `effective_row(row: dict) -> dict`
- An effective row has `document_json` effective, `document` re-serialised from it as YAML, `content_hash` set to the effective hash, `document_content_hash` holding the stored hash, `annotation_ids` as a list, and `description` following a model-level description annotation. So no reader of a row (search, the bundle, the pull summary's `description` column, the export) can see replaced source text. Only `layer=source` (Task 7) serves the stored row.

- [ ] **Step 1: Write the failing test**

```python
import copy

import yaml

from src.semantic import effective
from src.semantic.document_validation import validate_document
from tests.test_semantic_addresses import DOC, MODEL_ID


def _ann(id_, address, op, text):
    return {"id": id_, "address": f"{MODEL_ID}#{address}", "op": op, "text": text, "proposal_id": f"p_{id_}"}


ANNOTATIONS = [
    _ann("a1", "dataset:orders/ai_context", "append_caveat", "Sentinel 'N/A' means null."),
    _ann("a2", "dataset:orders/field:status/ai_context", "append_caveat", "Always 0; meaningless."),
    _ann("a3", "dataset:orders/description", "replace_text", "Orders, all channels"),
    _ann("a4", "glossary:Order/definition", "replace_text", "A confirmed order."),
    _ann("a5", "metric:revenue/ai_context", "append_caveat", "Excludes refunds."),
]


def test_apply_merges_every_kind_and_leaves_the_input_untouched():
    original = copy.deepcopy(DOC)
    out = effective.apply_annotations(DOC, ANNOTATIONS)
    assert DOC == original
    dataset = out["semantic_model"][0]["datasets"][0]
    assert dataset["ai_context"].endswith("Sentinel 'N/A' means null.")
    assert dataset["description"] == "Orders, all channels"
    assert effective.caveats_of(dataset) == ["Sentinel 'N/A' means null."]
    assert effective.caveats_of(dataset["fields"][0]) == ["Always 0; meaningless."]
    assert effective.caveats_of(out["semantic_model"][0]["metrics"][0]) == ["Excludes refunds."]
    owners = effective.annotations_of(out["semantic_model"][0])
    assert [a["id"] for a in owners] == ["a4"]


def test_effective_document_still_validates():
    out = effective.apply_annotations(DOC, ANNOTATIONS)
    result = validate_document(yaml.safe_dump(out, sort_keys=False, allow_unicode=True))
    assert result.ok, result.errors


def test_yaml_significant_text_still_validates():
    tricky = [_ann("t1", "dataset:orders/ai_context", "append_caveat", 'Key: "value" # not a comment — é')]
    out = effective.apply_annotations(DOC, tricky)
    dumped = yaml.safe_dump(out, sort_keys=False, allow_unicode=True)
    assert validate_document(dumped).ok
    assert yaml.safe_load(dumped) == out


def test_an_unresolvable_annotation_is_skipped():
    out = effective.apply_annotations(DOC, [_ann("x", "dataset:gone/ai_context", "append_caveat", "lost")])
    assert out == DOC


def test_effective_hash_is_the_stored_hash_without_annotations():
    assert effective.effective_hash("abc", []) == "abc"
    assert effective.effective_hash("abc", ["b", "a"]) == effective.effective_hash("abc", ["a", "b"])
    assert effective.effective_hash("abc", ["a"]) != "abc"


def _row():
    return {"id": MODEL_ID, "content_hash": "h", "document_json": copy.deepcopy(DOC), "status": "valid"}


def test_effective_rows_applies_and_rehashes(monkeypatch):
    monkeypatch.setattr(effective, "annotations_enabled", lambda: True)
    monkeypatch.setattr(effective, "active_annotations_by_model", lambda ids: {MODEL_ID: ANNOTATIONS[:1]})
    [row] = effective.effective_rows([_row()])
    assert row["document_content_hash"] == "h"
    assert row["content_hash"] == effective.effective_hash("h", ["a1"])
    assert row["annotation_ids"] == ["a1"]
    assert effective.caveats_of(row["document_json"]["semantic_model"][0]["datasets"][0])


def test_raw_document_and_model_description_follow_the_annotations(monkeypatch):
    monkeypatch.setattr(effective, "annotations_enabled", lambda: True)
    ann = _ann("d1", "description", "replace_text", "Retail, all channels")
    monkeypatch.setattr(effective, "active_annotations_by_model", lambda ids: {MODEL_ID: [ann]})
    row = {**_row(), "slug": "retail", "description": "Retail model", "document": "stored: yaml"}
    [out] = effective.effective_rows([row])
    assert out["description"] == "Retail, all channels"
    assert yaml.safe_load(out["document"])["semantic_model"][0]["description"] == "Retail, all channels"


def test_switch_off_returns_rows_unchanged(monkeypatch):
    monkeypatch.setattr(effective, "annotations_enabled", lambda: False)
    original = _row()
    [row] = effective.effective_rows([copy.deepcopy(original)])
    assert row["document_json"] == original["document_json"]
    assert row["content_hash"] == "h"
    assert row["document_content_hash"] == "h"
    assert row["annotation_ids"] == []


def test_duckdb_backend_returns_rows_unchanged(monkeypatch):
    from src.repositories import RequiresPostgresBackend

    def raising():
        raise RequiresPostgresBackend("semantic_annotations")

    monkeypatch.setattr(effective, "annotations_enabled", lambda: True)
    monkeypatch.setattr("src.repositories.semantic_annotations_repo", raising)
    [row] = effective.effective_rows([_row()])
    assert row["content_hash"] == "h"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_semantic_effective.py -q`
Expected: FAIL with `ImportError: cannot import name 'effective'`.

- [ ] **Step 3: Write the module**

`src/semantic/effective.py`:

```python
from __future__ import annotations

import copy
import hashlib
import json
import logging
from collections.abc import Sequence

import yaml

from src.semantic.addresses import (
    AGNES_VENDOR,
    AddressError,
    parse_address,
    provenance_owner,
    select_model,
    write_text,
)

logger = logging.getLogger(__name__)


def annotations_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("semantic_annotations"))


def effective_hash(content_hash: str, annotation_ids: Sequence[str]) -> str:
    if not annotation_ids:
        return content_hash
    joined = ",".join(sorted(annotation_ids))
    return hashlib.sha256(f"{content_hash}:{joined}".encode()).hexdigest()


def apply_annotations(document_json: dict, annotations: Sequence[dict]) -> dict:
    document = copy.deepcopy(document_json)
    marks: dict[int, tuple[dict, list[dict]]] = {}
    for annotation in annotations:
        try:
            address = parse_address(annotation["address"])
            write_text(document, address, annotation["op"], annotation["text"])
            owner = provenance_owner(document, address)
        except AddressError as exc:
            logger.warning("semantic annotation %s not applied: %s", annotation.get("id"), exc.code)
            continue
        entry = {
            "id": annotation["id"],
            "address": annotation["address"],
            "op": annotation["op"],
            "proposal_id": annotation.get("proposal_id"),
            "text": annotation["text"] if annotation["op"] == "append_caveat" else None,
        }
        marks.setdefault(id(owner), (owner, []))[1].append(entry)
    for owner, entries in marks.values():
        owner.setdefault("custom_extensions", []).append(
            {"vendor_name": AGNES_VENDOR, "data": json.dumps({"annotations": entries}, ensure_ascii=False)}
        )
    return document


def annotations_of(obj: dict) -> list[dict]:
    found: list[dict] = []
    for ext in obj.get("custom_extensions") or []:
        if not isinstance(ext, dict) or str(ext.get("vendor_name") or "").casefold() != AGNES_VENDOR.casefold():
            continue
        try:
            data = json.loads(ext.get("data") or "") if not isinstance(ext.get("data"), dict) else ext["data"]
        except (TypeError, ValueError):
            continue
        entries = data.get("annotations") if isinstance(data, dict) else None
        if isinstance(entries, list):
            found.extend(e for e in entries if isinstance(e, dict))
    return found


def caveats_of(obj: dict) -> list[str]:
    return [str(a["text"]) for a in annotations_of(obj) if a.get("op") == "append_caveat" and a.get("text")]


def active_annotations_by_model(model_ids: Sequence[str]) -> dict[str, list[dict]]:
    from src.repositories import RequiresPostgresBackend, semantic_annotations_repo

    try:
        repo = semantic_annotations_repo()
    except RequiresPostgresBackend:
        return {}
    return repo.live_by_model(list(model_ids))


def _targets_model_description(annotation: dict) -> bool:
    try:
        address = parse_address(annotation["address"])
    except AddressError:
        return False
    return not address.segments and address.attribute == "description"


def _effective(row: dict, annotations: list[dict]) -> dict:
    out = dict(row)
    stored_hash = row.get("content_hash") or ""
    out["document_content_hash"] = stored_hash
    out["annotation_ids"] = []
    if not annotations or not isinstance(row.get("document_json"), dict):
        return out
    ids = [a["id"] for a in annotations]
    document = apply_annotations(row["document_json"], annotations)
    out["annotation_ids"] = ids
    out["document_json"] = document
    out["document"] = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    out["content_hash"] = effective_hash(stored_hash, ids)
    if any(_targets_model_description(a) for a in annotations):
        try:
            out["description"] = select_model(document, str(row.get("slug") or "")).get("description")
        except AddressError:
            pass
    return out


def effective_rows(rows: Sequence[dict]) -> list[dict]:
    rows = list(rows)
    if not rows or not annotations_enabled():
        return [_effective(r, []) for r in rows]
    by_model = active_annotations_by_model([str(r.get("id")) for r in rows if r.get("id")])
    return [_effective(r, by_model.get(str(r.get("id")), [])) for r in rows]


def effective_row(row: dict) -> dict:
    return effective_rows([row])[0]
```

- [ ] **Step 4: Run it to verify it passes**

Run: `.venv/bin/pytest tests/test_semantic_effective.py -q`
Expected: PASS. If `test_effective_document_still_validates` fails on a field- or metric-level `custom_extensions`, the vendored schema does not allow it on that object (`src/semantic/schema/osi-schema.json` lists `Field`, `Dataset`, `Relationship`, `Metric` and `SemanticModel` as allowing it). Fix `provenance_owner`, not the test.

- [ ] **Step 5: Commit**

```bash
git add src/semantic/effective.py tests/test_semantic_effective.py
git commit -m "feat(semantic): merge active annotations into an effective document"
```

---

### Task 6: Sync sites reconcile and project effective documents

**Files:**
- Create: `src/semantic/scope_projection.py`
- Modify: `src/semantic/ownership.py` (add `is_source_owned`)
- Modify: `app/api/semantic_models.py:424` (`_is_source_owned` delegates to `is_source_owned`)
- Modify: `src/semantic/importer.py` (`import_documents`)
- Modify: `connectors/keboola/semantic_layer.py` (`_store_ossie_documents` return type, and its caller around `:955`)
- Modify: `src/audit_events.py` (`semantic_annotation.suspend`, `semantic_annotation.orphan`)
- Test: `tests/test_semantic_scope_projection.py`

**Interfaces:**
- Consumes: Tasks 2, 3 and 5.
- Produces:
  - `effective_scope_documents(pairs: Sequence[tuple[str, dict]], *, reconcile: bool) -> list[dict]`
  - `orphan_pruned(source: str, source_ref: str | None) -> int`
  - `project_source_scope(source: str, source_ref: str | None)`, which returns the projection report or `None`
  - `is_source_owned(row: dict) -> bool`

- [ ] **Step 1: Write the failing test**

```python
import copy

from src.semantic import scope_projection
from src.semantic.addresses import parse_address, read_text, text_hash
from tests.test_semantic_addresses import DOC, MODEL_ID


class FakeRepo:
    def __init__(self, rows):
        self.rows = rows
        self.status: dict[str, tuple[str, str | None]] = {}

    def live_by_model(self, model_ids, *, statuses=("active",)):
        out = {}
        for row in self.rows:
            if row["model_id"] in model_ids and self.status.get(row["id"], (row["status"],))[0] in statuses:
                out.setdefault(row["model_id"], []).append(row)
        return out

    def set_status(self, annotation_id, *, status, reason=None, conn=None):
        self.status[annotation_id] = (status, reason)
        return True

    def live_for_scope(self, source, source_ref):
        return [r for r in self.rows if self.status.get(r["id"], (r["status"],))[0] in ("active", "suspended")]


def _ann(id_, path, op, text, base_hash):
    return {
        "id": id_,
        "model_id": MODEL_ID,
        "address": f"{MODEL_ID}#{path}",
        "op": op,
        "text": text,
        "base_hash": base_hash,
        "status": "active",
        "proposal_id": None,
    }


def _hash_at(path):
    return text_hash(read_text(DOC, parse_address(f"{MODEL_ID}#{path}")))


def _install(monkeypatch, rows, audits):
    repo = FakeRepo(rows)
    monkeypatch.setattr(scope_projection, "_annotations_repo", lambda: repo)
    monkeypatch.setattr(scope_projection, "annotations_enabled", lambda: True)
    monkeypatch.setattr(scope_projection, "log_safe", lambda **kw: audits.append(kw))
    return repo


def test_unchanged_base_is_applied(monkeypatch):
    audits: list[dict] = []
    path = "dataset:orders/description"
    _install(monkeypatch, [_ann("a1", path, "replace_text", "New", _hash_at(path))], audits)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert doc["semantic_model"][0]["datasets"][0]["description"] == "New"
    assert audits == []


def test_changed_base_suspends_and_is_not_applied(monkeypatch):
    audits: list[dict] = []
    path = "dataset:orders/ai_context"
    repo = _install(monkeypatch, [_ann("a1", path, "append_caveat", "Caveat", "stale")], audits)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert "Caveat" not in str(doc["semantic_model"][0]["datasets"][0]["ai_context"])
    assert repo.status["a1"] == ("suspended", "base_changed")
    assert audits[0]["action"] == "semantic_annotation.suspend"


def test_missing_address_orphans_and_is_not_applied(monkeypatch):
    audits: list[dict] = []
    repo = _install(monkeypatch, [_ann("a1", "dataset:gone/description", "replace_text", "x", "h")], audits)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=True)
    assert doc == DOC
    assert repo.status["a1"] == ("orphaned", "address_not_found")
    assert audits[0]["action"] == "semantic_annotation.orphan"


def test_without_reconcile_nothing_changes_status(monkeypatch):
    audits: list[dict] = []
    repo = _install(monkeypatch, [_ann("a1", "dataset:gone/description", "replace_text", "x", "h")], audits)
    scope_projection.effective_scope_documents([(MODEL_ID, copy.deepcopy(DOC))], reconcile=False)
    assert repo.status == {}


def test_switch_off_projects_the_source_but_still_reconciles(monkeypatch):
    audits: list[dict] = []
    path = "dataset:orders/description"
    repo = _install(
        monkeypatch,
        [_ann("a1", path, "replace_text", "New", _hash_at(path)), _ann("a2", "dataset:gone/description", "replace_text", "x", "h")],
        audits,
    )
    monkeypatch.setattr(scope_projection, "annotations_enabled", lambda: False)
    [doc] = scope_projection.effective_scope_documents([(MODEL_ID, DOC)], reconcile=True)
    assert doc is DOC
    assert repo.status == {"a2": ("orphaned", "address_not_found")}


def test_annotations_of_a_pruned_model_are_orphaned(monkeypatch):
    audits: list[dict] = []
    gone = {**_ann("a2", "dataset:orders/description", "replace_text", "x", "h"), "model_id": "git/repo-a/gone"}
    repo = _install(monkeypatch, [_ann("a1", "dataset:orders/description", "replace_text", "x", "h"), gone], audits)
    monkeypatch.setattr(scope_projection, "_present_model_ids", lambda source, source_ref: {MODEL_ID})
    assert scope_projection.orphan_pruned("git", "repo-a") == 1
    assert repo.status == {"a2": ("orphaned", "model_removed")}
    assert audits[0]["action"] == "semantic_annotation.orphan"


def test_a_sync_with_an_invalid_document_orphans_nothing(monkeypatch, e2e_env):
    import yaml

    from src.semantic import importer

    calls: list = []
    monkeypatch.setattr(importer, "orphan_pruned", lambda source, source_ref: calls.append((source, source_ref)) or 0)
    importer.import_documents(
        {"source": "git", "source_ref": "repo-a"},
        [yaml.safe_dump(DOC, sort_keys=False), "semantic_model: not-a-list"],
    )
    assert calls == []
    importer.import_documents({"source": "git", "source_ref": "repo-a"}, [yaml.safe_dump(DOC, sort_keys=False)])
    assert calls == [("git", "repo-a")]


def test_importer_projects_effective_documents(monkeypatch, e2e_env):
    import yaml

    from src.semantic import importer

    seen: list = []
    monkeypatch.setattr(
        importer,
        "effective_scope_documents",
        lambda pairs, *, reconcile: seen.append((pairs, reconcile)) or [d for _, d in pairs],
    )
    importer.import_documents({"source": "git", "source_ref": "repo-a"}, [yaml.safe_dump(DOC, sort_keys=False)])
    assert seen and seen[0][1] is True
    assert seen[0][0][0][0] == "git/repo-a/retail"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_semantic_scope_projection.py -q`
Expected: FAIL with `ImportError`.

- [ ] **Step 3: Add `is_source_owned` and delegate to it**

Append to `src/semantic/ownership.py`:

```python
def is_source_owned(row: dict) -> bool:
    return row.get("source") != "manual" and row.get("sync_mode") != "detached"
```

Replace the body of `_is_source_owned` in `app/api/semantic_models.py` with `return is_source_owned(row)`. Import it from `src.semantic.ownership` at the top of the module.

- [ ] **Step 4: Write the module**

`src/semantic/scope_projection.py`:

```python
from __future__ import annotations

import logging
from collections.abc import Sequence

from src.audit_helpers import log_safe
from src.semantic.addresses import AddressError, parse_address, read_text, text_hash
from src.semantic.effective import annotations_enabled, apply_annotations

logger = logging.getLogger(__name__)


def _annotations_repo():
    from src.repositories import RequiresPostgresBackend, semantic_annotations_repo

    try:
        return semantic_annotations_repo()
    except RequiresPostgresBackend:
        return None


def _drift(document: dict, annotation: dict) -> tuple[str, str] | None:
    try:
        current = read_text(document, parse_address(annotation["address"]))
    except AddressError:
        return "orphaned", "address_not_found"
    if text_hash(current) != annotation["base_hash"]:
        return "suspended", "base_changed"
    return None


def _moved(repo, annotation: dict, model_id: str, status: str, reason: str) -> bool:
    if not repo.set_status(annotation["id"], status=status, reason=reason):
        return False
    log_safe(
        user_id=None,
        action="semantic_annotation.suspend" if status == "suspended" else "semantic_annotation.orphan",
        resource=f"semantic_annotation:{annotation['id']}",
        params={"model_id": model_id, "address": annotation["address"], "reason": reason},
        result="success",
    )
    return True


def effective_scope_documents(pairs: Sequence[tuple[str, dict]], *, reconcile: bool) -> list[dict]:
    enabled = annotations_enabled()
    if not pairs or (not reconcile and not enabled):
        return [document for _, document in pairs]
    repo = _annotations_repo()
    if repo is None:
        return [document for _, document in pairs]
    by_model = repo.live_by_model([model_id for model_id, _ in pairs])
    out: list[dict] = []
    for model_id, document in pairs:
        keep: list[dict] = []
        for annotation in by_model.get(model_id, []):
            moved = _drift(document, annotation) if reconcile else None
            if moved is None:
                keep.append(annotation)
                continue
            _moved(repo, annotation, model_id, *moved)
        out.append(apply_annotations(document, keep) if keep and enabled else document)
    return out


def _present_model_ids(source: str, source_ref: str | None) -> set[str]:
    from src.repositories import semantic_model_repo

    rows = semantic_model_repo().list_all(source=source, source_ref=source_ref)
    if source_ref is None:
        rows = [r for r in rows if not r.get("source_ref")]
    return {r["id"] for r in rows}


def orphan_pruned(source: str, source_ref: str | None) -> int:
    repo = _annotations_repo()
    if repo is None:
        return 0
    present = _present_model_ids(source, source_ref)
    return sum(
        _moved(repo, annotation, annotation["model_id"], "orphaned", "model_removed")
        for annotation in repo.live_for_scope(source, source_ref)
        if annotation["model_id"] not in present
    )


def project_source_scope(source: str, source_ref: str | None):
    from src.repositories import semantic_model_repo
    from src.semantic.projection import project_document

    rows = semantic_model_repo().list_all(source=source, source_ref=source_ref)
    if source_ref is None:
        rows = [r for r in rows if not r.get("source_ref")]
    usable = [
        r for r in rows if r.get("status") == "valid" and r.get("sync_mode") != "detached" and r.get("document_json")
    ]
    if not usable:
        return None
    documents = effective_scope_documents([(r["id"], r["document_json"]) for r in usable], reconcile=False)
    merged = {"semantic_model": [m for doc in documents for m in (doc.get("semantic_model") or [])]}
    return project_document(
        merged, source=source, source_ref=source_ref, safe_prune=True, partial=len(usable) < len(rows)
    )
```

Add to `CATALOG` in `src/audit_events.py`:

```python
    "semantic_annotation.suspend": AuditEvent(
        "semantic_annotation.suspend", "system", "A semantic annotation stopped being served because the source's text under it changed."
    ),
    "semantic_annotation.orphan": AuditEvent(
        "semantic_annotation.orphan", "system", "A semantic annotation stopped being served because its object no longer exists."
    ),
```

- [ ] **Step 5: Wire the importer**

In `src/semantic/importer.py`:

1. Add `from src.semantic.scope_projection import effective_scope_documents, orphan_pruned` with the other imports.
2. Next to `valid_documents: List[Dict[str, Any]] = []`, add `valid_model_ids: List[str] = []`.
3. Where it does `valid_documents.append(document_json)`, also do `valid_model_ids.append("/".join([src_name, src_ref or "_", slug_key]))`.
4. Right after the prune (`repo.delete_missing(...)`, or its `safe_prune` skip), call `orphan_pruned(src_name, src_ref)` **only when `not report.invalid`**. A document that fails validation still has its old row pruned, and that is a broken upstream file, not a removal. Orphaning is final, so it waits for a sync where every document parsed. Until then the annotations stay active but are not served, because their row is gone. When the document is valid again, the same sync recreates the row and reconciles the annotations against it (`reconcile=True`). Then change the merge before `project_document` to:

```python
        projected = effective_scope_documents(list(zip(valid_model_ids, valid_documents)), reconcile=True)
        merged = {"semantic_model": [m for doc in projected for m in (doc.get("semantic_model") or [])]}
```

- [ ] **Step 6: Wire the Keboola sync**

In `connectors/keboola/semantic_layer.py::_store_ossie_documents`:

1. Change the return annotation to `list[tuple[str, dict]]`.
2. Change `parsed_documents: list[dict] = []` to `parsed_documents: list[tuple[str, dict]] = []`.
3. Change `parsed_documents.append(result.parsed)` to `parsed_documents.append(("/".join([source, source_ref or "_", slug]), result.parsed))`.

At the caller (around `:955`), replace the loop that builds `merged`:

```python
    from src.semantic.scope_projection import effective_scope_documents, orphan_pruned

    if not partial_composition:
        orphan_pruned("keboola_metastore", source_ref)
    projected = effective_scope_documents(parsed_documents, reconcile=True)
    merged: dict[str, list] = {"semantic_model": []}
    for doc in projected:
        merged["semantic_model"].extend(doc.get("semantic_model") or [])
```

`len(parsed_documents)` in `partial_composition` keeps working, because the list still has one entry per stored document. Place this block after `partial_composition` is computed. `_store_ossie_documents` has already pruned by this point, so `orphan_pruned` sees the models that survived. As in the importer, a partial composition (a document failed validation) never orphans.

Reconciling (suspend, orphan) runs whether or not the switch is on: it only keeps statuses true and never changes what is served. Applying annotations to the projected documents follows the switch. So after an admin flips the switch, readers of documents change on the next call. The projected glossary, metric and column descriptions follow at the next sync of each source; `agnes admin semantic source sync <id>` does it at once. Say so in `docs/semantic-layer.md` (Task 11) and in the feature-flags row (Task 1).

- [ ] **Step 7: Run the tests**

Run: `.venv/bin/pytest tests/test_semantic_scope_projection.py tests/test_semantic_importer.py tests/test_semantic_layer_cutover_parity.py connectors/keboola -q`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add src/semantic/scope_projection.py src/semantic/ownership.py app/api/semantic_models.py src/semantic/importer.py connectors/keboola/semantic_layer.py src/audit_events.py tests/test_semantic_scope_projection.py
git commit -m "feat(semantic): reconcile annotations at sync and project effective documents"
```

---

### Task 7: Readers go through the effective document, and a guard keeps them there

**Files:**
- Modify: `app/api/semantic_models.py` (`_accessible_valid_documents`, `_accessible_valid_rows`, `search_semantic_models`, `export_semantic_model`)
- Modify: `app/web/semantic_layer_view.py` (`model_of`)
- Modify: `app/api/v2_schema.py` (`_ossie_field_descriptions`)
- Modify: `src/claude_md.py` (`_semantic_layer_models`)
- Modify: `connectors/sharepoint/facts_extraction.py` (`_ontology_models`)
- Modify: `src/semantic_context.py` (compact entries)
- Create: `tests/test_semantic_effective_reads.py`
- Test: `tests/test_semantic_context.py` (add)

**Interfaces:**
- Consumes: `effective_rows`, `effective_row`, `caveats_of` (Task 5).

- [ ] **Step 1: Write the failing compact-caveat test**

Append to `tests/test_semantic_context.py`:

```python
def test_compact_entries_carry_dataset_and_field_caveats():
    from src.semantic.effective import apply_annotations
    from src.semantic_context import get_semantic_context
    from tests.test_semantic_addresses import DOC, MODEL_ID

    annotated = apply_annotations(
        DOC,
        [
            {"id": "a1", "address": f"{MODEL_ID}#dataset:orders/ai_context", "op": "append_caveat", "text": "Sentinel rows."},
            {"id": "a2", "address": f"{MODEL_ID}#dataset:orders/field:status/ai_context", "op": "append_caveat", "text": "Always 0."},
        ],
    )
    result = get_semantic_context(annotated["semantic_model"], [{"semantic_type": "dataset"}])
    [entry] = result["results"][0]["objects"]
    assert entry["summary"] == "Orders"
    assert entry["caveats"] == ["Sentinel rows.", "status: Always 0."]


def test_compact_entries_without_caveats_have_no_caveats_key():
    from src.semantic_context import get_semantic_context
    from tests.test_semantic_addresses import DOC

    result = get_semantic_context(DOC["semantic_model"], [{"semantic_type": "dataset"}])
    assert "caveats" not in result["results"][0]["objects"][0]
```

Before relying on the selection dict, check its key name in `get_semantic_context`'s signature (`selections: list[dict]`). If the key is not `semantic_type`, use the one the existing tests in that file use.

- [ ] **Step 2: Write the static guard**

`tests/test_semantic_effective_reads.py`:

```python
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ("app", "cli", "services", "src", "connectors")

RAW_READERS: dict[tuple[str, str], str] = {
    ("src/semantic/effective.py", "_effective"): "builds the effective row",
    ("src/semantic/scope_projection.py", "project_source_scope"): "feeds the stored document to effective_scope_documents",
    ("src/semantic/importer.py", "import_documents"): "sync: stores the source's document",
    ("connectors/keboola/semantic_layer.py", "_store_ossie_documents"): "sync: stores the source's document",
    ("src/semantic/projection.py", "_sibling_column_claims"): "prune scoping over stored documents",
    ("app/api/semantic_models.py", "update_semantic_model"): "admin edit of an Agnes-owned document",
    ("app/api/semantic_models.py", "delete_semantic_model"): "prune of the stored document on delete",
    ("app/web/semantic_layer_view.py", "projected_metric_ids"): "metric ids only; annotations never change names",
    ("src/semantic/cache_render.py", "render_semantic_cache"): "receives rows its callers made effective",
    ("src/claude_md.py", "_model_instructions"): "receives the effective document from _semantic_layer_models",
}


def _reads(node: ast.AST) -> bool:
    if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) and node.slice.value == "document_json":
        return True
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
        and bool(node.args)
        and isinstance(node.args[0], ast.Constant)
        and node.args[0].value == "document_json"
    )


def _calls_effective(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
    return name.startswith("effective_")


def _own_nodes(func: ast.AST):
    stack = list(ast.iter_child_nodes(func))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _hits() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for directory in SCAN_DIRS:
        for path in (ROOT / directory).rglob("*.py"):
            rel = path.relative_to(ROOT).as_posix()
            if "/tests/" in f"/{rel}" or "/repositories/" in rel:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for func in ast.walk(tree):
                if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                nodes = list(_own_nodes(func))
                if any(_reads(n) for n in nodes) and not any(_calls_effective(n) for n in nodes):
                    found.add((rel, func.name))
    return found


def test_document_readers_go_through_the_effective_document():
    unexplained = sorted(_hits() - set(RAW_READERS))
    assert not unexplained, (
        "These functions read a semantic model's document_json without calling an effective_* helper. "
        "Serve the effective document (src/semantic/effective.py), or add the function to RAW_READERS "
        f"with the reason it must see the source's own document: {unexplained}"
    )


def test_raw_reader_allowlist_has_no_stale_entries():
    stale = sorted(set(RAW_READERS) - _hits())
    assert not stale, f"Remove these RAW_READERS entries; they no longer read document_json raw: {stale}"
```

- [ ] **Step 3: Run both to verify they fail**

Run: `.venv/bin/pytest tests/test_semantic_context.py tests/test_semantic_effective_reads.py -q`
Expected: the caveat test fails with `KeyError: 'caveats'`. The guard fails and lists the unexplained functions. Save that list; Step 5 classifies it.

- [ ] **Step 4: Move the choke points**

Make each of these edits:

1. **`app/api/semantic_models.py::_accessible_valid_documents`:** change `for row in semantic_model_repo().list_all():` to `for row in effective_rows(semantic_model_repo().list_all()):`.
2. **`_accessible_valid_rows`:** same change to its loop header.
3. **`search_semantic_models`:** same change to its loop header.
4. **`export_semantic_model`:**
   - Add a parameter `layer: Literal["effective", "source"] = Query("effective", description="effective: with approved annotations; source: the stored document, reviewers only")`.
   - Replace everything from `headers = ...` to the `return` with:

```python
    if layer == "source":
        if not is_user_admin(user):
            raise HTTPException(status_code=403, detail={"error": "source_layer_restricted"})
        served = row
    else:
        served = effective_row(row)
    body = served["document"]
    headers = {"ETag": f'"{served["content_hash"]}"'}
    updated_at = row.get("updated_at")
    if updated_at:
        headers["X-Semantic-Model-Updated-At"] = updated_at.isoformat()
    return Response(content=body, media_type="text/yaml", headers=headers)
```

   - Update the route docstring's first sentence to: `Export the model's document: the stored bytes, byte-for-byte, unless approved semantic annotations apply, in which case the effective document re-serialised as YAML.`
   - Import `effective_row` and `effective_rows` from `src.semantic.effective`, and `is_user_admin` from `app.auth.access`. The effective row already carries the re-serialised YAML in `document` (Task 5), which is also what keeps `search_semantic_models` and the bundle from returning replaced source text.
5. **`app/web/semantic_layer_view.py::model_of`:** make its first line `row = effective_row(row)`, imported from `src.semantic.effective`.
6. **`app/api/v2_schema.py::_ossie_field_descriptions`:** change its loop to `for row in effective_rows(semantic_model_repo().list_all()):`.
7. **`src/claude_md.py::_semantic_layer_models`:** change `rows = semantic_model_repo().list_all()` to `rows = effective_rows(semantic_model_repo().list_all())`.
8. **`connectors/sharepoint/facts_extraction.py::_ontology_models`:** change its loop to `for row in effective_rows(semantic_model_repo().list_all()):`.

In `src/semantic_context.py`, change the compact branch where the entry is built:

```python
                entry: dict[str, Any] = dict(obj) if mode == "full" else _compact(obj, semantic_type)
```

Add this helper above `get_semantic_context`. Use the loop variable that holds the requested type in that function; the existing code names it where it calls `results.append({"semantic_type": semantic_type, ...})`.

```python
def _compact(obj: dict[str, Any], semantic_type: str) -> dict[str, Any]:
    from src.semantic.effective import caveats_of

    entry: dict[str, Any] = {"name": obj["name"], "summary": _summary(obj)}
    caveats = list(caveats_of(obj))
    if semantic_type == "dataset":
        for field in obj.get("fields") or []:
            if isinstance(field, dict):
                caveats.extend(f"{field.get('name')}: {c}" for c in caveats_of(field))
    if caveats:
        entry["caveats"] = caveats
    return entry
```

- [ ] **Step 5: Classify every remaining guard hit**

Run: `.venv/bin/pytest tests/test_semantic_effective_reads.py -q`

For each `(file, function)` still listed, read the function and decide:

- **It serves content** to a user, an agent, or a prompt (a page, an API response, a rendered file, an LLM prompt). Route its row read through `effective_rows`/`effective_row`, as in Step 4.
- **It is source management:** sync, detach, reattach, prune, coverage and health bookkeeping, counts, the admin edit routes for Agnes-owned models, or a function that only receives rows a caller already made effective. Add it to `RAW_READERS` with a one-line reason.

Expected entries in the second group include the coverage functions in `src/semantic/coverage.py` and `src/semantic_coverage.py`, `app/api/authoring_suggestions.py` and `src/semantic_autodraft.py` (pending-suggestion bookkeeping), `app/resource_types.py`, `app/api/admin_source_connections.py`, `app/web/spa.py` and `src/semantic/ownership.py` (counts and metadata). Remove any pre-filled `RAW_READERS` entry that `test_raw_reader_allowlist_has_no_stale_entries` reports.

- [ ] **Step 6: Run the readers' tests**

Run: `.venv/bin/pytest tests/test_semantic_context.py tests/test_semantic_effective_reads.py tests/test_semantic_models_api.py tests/test_v2_schema_descriptions.py tests/test_semantic_cache_render.py tests/test_claude_md_renderer.py tests/test_web_semantic_layer_browse.py tests/test_mcp_semantic_model_get.py tests/test_facts_extraction.py -q`
Expected: PASS. The switch is off by default, so every existing test must pass unchanged.

- [ ] **Step 7: Commit**

```bash
git add app/api/semantic_models.py app/web/semantic_layer_view.py app/api/v2_schema.py src/claude_md.py connectors/sharepoint/facts_extraction.py src/semantic_context.py tests/test_semantic_context.py tests/test_semantic_effective_reads.py
git commit -m "feat(semantic): serve effective documents from every semantic-model reader"
```

---

### Task 8: Semantic proposals in M2's review path

**Files:**
- Modify: `src/repositories/improvement_proposals_pg.py` (`create(target_kind=)`, `list(target_kind=)`, new `open_with_payload_value`)
- Modify: `src/corporate_memory/policy.py` (`policy_decision` refuses non-memory kinds)
- Modify: `src/corporate_memory/review.py` (`decide` dispatches on `target_kind`)
- Create: `src/semantic/annotation_review.py`
- Modify: `src/audit_events.py` (`semantic_annotation.apply|supersede|retire`)
- Test: `tests/db_pg/test_semantic_annotation_review_pg.py`
- Test: `tests/corporate_memory/test_policy.py` (add)

**Interfaces:**
- Consumes: Tasks 2–6.
- Produces:
  - `TARGET_KIND = "semantic_model"`
  - `AnnotationReviewError(code, status, detail=None)`
  - `submit_finding(*, actor_id, address, action, op, new_text, statement, annotation_id, supersedes_memory_item_ids) -> dict`, which returns the proposal row
  - `decide_locked(conn, proposal, *, decision, actor_id, note, edits) -> SemanticOutcome`
  - `after_decision(outcome, *, actor_id) -> None`
  - `SemanticOutcome(payload: dict, findings: list[dict], annotation: dict | None, scope: tuple[str, str | None] | None, audit_action: str | None)`
  - `decide()` returns `{"proposal", "item", "annotation"}`.

- [ ] **Step 1: Write the failing tests**

`tests/db_pg/test_semantic_annotation_review_pg.py`:

```python
from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest
import yaml

pytestmark = pytest.mark.pg

from tests.test_semantic_addresses import DOC

MODEL_ID = "git/repo-a/retail"


def _setup(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("src.semantic.effective.annotations_enabled", lambda: True)
    monkeypatch.setattr("src.semantic.scope_projection.annotations_enabled", lambda: True)
    monkeypatch.setattr("src.semantic.annotation_review.annotations_enabled", lambda: True)
    from src.repositories import semantic_model_repo
    from src.semantic.document_validation import SPEC_VERSION

    text = yaml.safe_dump(DOC, sort_keys=False)
    semantic_model_repo().upsert(
        id=MODEL_ID,
        slug="retail",
        name="retail",
        description=None,
        document=text,
        document_json=DOC,
        spec_version=SPEC_VERSION,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        source="git",
        source_ref="repo-a",
        status="valid",
        validation_errors=None,
        validated_at=datetime.now(UTC),
    )
    return client, token


def _submit(**overrides):
    from src.semantic.annotation_review import submit_finding

    args = {
        "actor_id": "admin",
        "address": f"{MODEL_ID}#dataset:orders/ai_context",
        "action": "create",
        "op": "append_caveat",
        "new_text": "Sentinel 'N/A' stands in for null.",
        "statement": "Text columns use a sentinel instead of null.",
        "annotation_id": None,
        "supersedes_memory_item_ids": [],
    }
    args.update(overrides)
    return submit_finding(**args)


def _decide(proposal_id, **kw):
    from src.corporate_memory.review import decide

    return decide(proposal_id, actor_id="admin", **kw)


def test_finding_opens_a_semantic_proposal(tmp_path, monkeypatch, pg_engine):
    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    assert proposal["target_kind"] == "semantic_model"
    assert proposal["status"] == "unverified"
    assert proposal["payload"]["base_text"] == "Use for sales."
    assert proposal["payload"]["probe_verdict"] == "not_runnable"
    assert proposal["evidence"][0]["evidence_kind"] == "reviewer"


def test_approval_needs_a_verification_note(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="  ")
    assert exc.value.code == "verification_note_required"


def test_approval_writes_an_annotation_readers_see(tmp_path, monkeypatch, pg_engine):
    from src.repositories import semantic_model_repo
    from src.semantic.effective import caveats_of, effective_row

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    result = _decide(proposal["id"], decision="approve", note="Checked: 4 columns hold 'N/A', none hold NULL.")
    assert result["annotation"]["status"] == "active"
    assert result["proposal"]["status"] == "applied"
    row = effective_row(semantic_model_repo().get(MODEL_ID))
    assert caveats_of(row["document_json"]["semantic_model"][0]["datasets"][0]) == [
        "Sentinel 'N/A' stands in for null."
    ]


def test_edit_then_approve_uses_the_edited_text(tmp_path, monkeypatch, pg_engine):
    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    result = _decide(proposal["id"], decision="approve", note="checked", edits={"new_text": "Edited caveat."})
    assert result["annotation"]["text"] == "Edited caveat."


def test_memory_fields_cannot_edit_a_semantic_proposal(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="checked", edits={"statement": "x"})
    assert exc.value.code == "fields_not_editable"


def test_volatile_counts_are_refused_at_submit_and_at_edit(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError
    from src.semantic.annotation_review import AnnotationReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(new_text="There are 62 current orders.")
    assert exc.value.code == "volatile_count"
    proposal = _submit()
    with pytest.raises(ReviewError) as exc2:
        _decide(proposal["id"], decision="approve", note="checked", edits={"new_text": "Only 62 orders."})
    assert exc2.value.code == "volatile_count"


def test_a_changed_base_makes_the_proposal_stale(tmp_path, monkeypatch, pg_engine):
    import copy

    from src.corporate_memory.review import ReviewError
    from src.repositories import semantic_model_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    changed = copy.deepcopy(DOC)
    changed["semantic_model"][0]["datasets"][0]["ai_context"] = "Rewritten upstream."
    row = semantic_model_repo().get(MODEL_ID)
    semantic_model_repo().upsert(**{**{k: row[k] for k in (
        "id", "slug", "name", "description", "document", "spec_version", "content_hash", "source",
        "source_ref", "status", "validation_errors", "validated_at")}, "document_json": changed})
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="checked")
    assert exc.value.code == "base_changed"


def test_two_spellings_of_one_object_are_one_address(tmp_path, monkeypatch, pg_engine):
    from src.semantic.annotation_review import AnnotationReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    first = _submit(address=f"{MODEL_ID}#dataset:orders/description", op="replace_text", new_text="A")
    assert first["payload"]["address"] == f"{MODEL_ID}#dataset:orders/description"
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(address=f"{MODEL_ID}#dataset:ORDERS/description", op="replace_text", new_text="B")
    assert exc.value.code == "duplicate_open_proposal"


def test_replace_on_a_structured_ai_context_is_refused_at_submit(tmp_path, monkeypatch, pg_engine):
    from src.semantic.annotation_review import AnnotationReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(address=f"{MODEL_ID}#dataset:orders/field:status/ai_context", op="replace_text", new_text="x")
    assert exc.value.code == "op_not_allowed_for_attribute"


def test_a_second_live_replace_on_one_address_is_refused(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError
    from src.semantic.annotation_review import AnnotationReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    address = f"{MODEL_ID}#dataset:orders/description"
    first = _submit(address=address, op="replace_text", new_text="Orders, all channels")
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(address=address, op="replace_text", new_text="Other")
    assert exc.value.code == "duplicate_open_proposal"
    _decide(first["id"], decision="approve", note="checked")
    second = _submit(address=address, op="replace_text", new_text="Other")
    with pytest.raises(ReviewError) as exc2:
        _decide(second["id"], decision="approve", note="checked")
    assert exc2.value.code == "duplicate_live_annotation"


def test_update_supersedes_and_retire_retires(tmp_path, monkeypatch, pg_engine):
    from src.repositories import semantic_annotations_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    created = _decide(_submit()["id"], decision="approve", note="checked")["annotation"]
    update = _submit(action="update", annotation_id=created["id"], new_text="Sentinel 'N/A' or '-' means null.")
    updated = _decide(update["id"], decision="approve", note="checked")["annotation"]
    assert updated["supersedes_id"] == created["id"]
    assert semantic_annotations_repo().get(created["id"])["status"] == "superseded"
    retire = _submit(action="retire", annotation_id=updated["id"], op=None, new_text=None)
    _decide(retire["id"], decision="approve", note="source fixed upstream")
    assert semantic_annotations_repo().get(updated["id"])["status"] == "retired"


def test_agnes_owned_models_are_refused(tmp_path, monkeypatch, pg_engine):
    from src.repositories import semantic_model_repo
    from src.semantic.annotation_review import AnnotationReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    row = semantic_model_repo().get(MODEL_ID)
    semantic_model_repo().upsert(**{**{k: row[k] for k in (
        "slug", "name", "description", "document", "document_json", "spec_version", "content_hash",
        "status", "validation_errors", "validated_at")}, "id": "manual/_/retail", "source": "manual", "source_ref": None})
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(address="manual/_/retail#dataset:orders/ai_context")
    assert exc.value.code == "model_not_source_owned"


def test_semantic_proposals_are_never_auto_applied(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="checked", policy_decision="auto")
    assert exc.value.code == "policy_declined"
```

Append to `tests/corporate_memory/test_policy.py`:

```python
def test_non_memory_proposals_always_wait_for_review():
    from src.corporate_memory.policy import policy_decision

    proposal = {
        "target_kind": "semantic_model",
        "action": "create",
        "status": "verified",
        "support_distinct_users": 9,
        "directive_findings": [],
        "payload": {"domain_ids": ["d1"], "conflict_item_ids": []},
    }
    assert policy_decision(proposal, {"approval_policy": "auto", "min_distinct_users": 1}) == "review"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_semantic_annotation_review_pg.py tests/corporate_memory/test_policy.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.semantic.annotation_review'`, and the policy test fails.

- [ ] **Step 3: Extend M2's proposals repository**

In `src/repositories/improvement_proposals_pg.py`:

1. Add a keyword `target_kind: str = "memory"` to `create`, and pass `target_kind=target_kind` in its `.values(...)`.
2. Add `target_kind: str | None = None` to `list`, with `if target_kind is not None: stmt = stmt.where(proposals.c.target_kind == target_kind)`.
3. Add:

```python
    def open_with_payload_value(self, *, target_kind: str, key: str, value: str) -> list[dict]:
        proposals = self._proposals
        stmt = sa.select(proposals).where(
            proposals.c.target_kind == target_kind,
            proposals.c.status.in_(OPEN_STATUSES),
            proposals.c.payload[key].astext == value,
        )
        with self._engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(stmt)]
```

In `src/corporate_memory/policy.py`, make the first line of `policy_decision`:

```python
    if (proposal.get("target_kind") or "memory") != "memory":
        return "review"
```

- [ ] **Step 4: Write `annotation_review`**

`src/semantic/annotation_review.py`:

```python
from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field
from typing import Any

import yaml
from sqlalchemy.engine import Connection

from src.audit_helpers import log_safe
from src.knowledge_directive_scan import scan_for_agent_directives
from src.semantic.addresses import AddressError, canonical, check_op, parse_address, read_text, text_hash, write_text
from src.semantic.effective import annotations_enabled, apply_annotations, effective_row
from src.semantic.ownership import is_source_owned
from src.semantic.volatile_counts import find_volatile_counts, nouns_from_document

logger = logging.getLogger(__name__)

TARGET_KIND = "semantic_model"
_ACTIONS = ("create", "update", "retire")
_EDITABLE = frozenset({"new_text"})
_MAX_TEXT = {"append_caveat": 2000, "replace_text": 4000}


class AnnotationReviewError(Exception):
    def __init__(self, code: str, status: int, detail: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail or {}


@dataclass
class SemanticOutcome:
    payload: dict[str, Any]
    findings: list[dict] = field(default_factory=list)
    annotation: dict | None = None
    scope: tuple[str, str | None] | None = None
    audit_action: str | None = None


def _repos():
    from src.repositories import improvement_proposals_repo, semantic_annotations_repo, semantic_model_repo

    return improvement_proposals_repo(), semantic_annotations_repo(), semantic_model_repo()


def _source_owned_model(model_repo, model_id: str) -> dict:
    row = model_repo.get(model_id)
    if row is None or row.get("status") != "valid" or not row.get("document_json"):
        raise AnnotationReviewError("model_not_found", 404)
    if not is_source_owned(row):
        raise AnnotationReviewError("model_not_source_owned", 422)
    return row


def _checked_text(op: str, text: str | None, document_json: dict) -> str:
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        raise AnnotationReviewError("empty_text", 422)
    if len(cleaned) > _MAX_TEXT[op]:
        raise AnnotationReviewError("text_too_long", 422)
    counts = find_volatile_counts(cleaned, nouns_from_document(document_json))
    if counts:
        raise AnnotationReviewError("volatile_count", 422, {"counts": [c.to_dict() for c in counts]})
    return cleaned


def submit_finding(
    *,
    actor_id: str,
    address: str,
    action: str,
    op: str | None,
    new_text: str | None,
    statement: str,
    annotation_id: str | None,
    supersedes_memory_item_ids: list[str],
) -> dict:
    proposals, annotations, models = _repos()
    if not annotations_enabled():
        raise AnnotationReviewError("feature_disabled", 409)
    if action not in _ACTIONS:
        raise AnnotationReviewError("invalid_action", 422)
    try:
        parsed = parse_address(address)
    except AddressError as exc:
        raise AnnotationReviewError(exc.code, 422) from exc
    row = _source_owned_model(models, parsed.model_id)
    shown = effective_row(row)["document_json"]
    try:
        parsed = canonical(row["document_json"], parsed)
        source_text = read_text(row["document_json"], parsed)
        shown_text = read_text(shown, parsed)
    except AddressError as exc:
        raise AnnotationReviewError(exc.code, 404) from exc
    target = None
    if action in ("update", "retire"):
        target = annotations.get(annotation_id) if annotation_id else None
        if target is None or target["status"] not in ("active", "suspended"):
            raise AnnotationReviewError("annotation_not_live", 409)
        if target["address"] != str(parsed):
            raise AnnotationReviewError("address_mismatch", 422)
        op = target["op"]
    if op is None:
        raise AnnotationReviewError("op_required", 422)
    try:
        check_op(parsed, op)
    except AddressError as exc:
        raise AnnotationReviewError(exc.code, 422) from exc
    text = "" if action == "retire" else _checked_text(op, new_text, row["document_json"])
    if action != "retire":
        _dry_run(shown, parsed, op, text)
    if op == "replace_text" and action == "create":
        if proposals.open_with_payload_value(target_kind=TARGET_KIND, key="address", value=str(parsed)):
            raise AnnotationReviewError("duplicate_open_proposal", 409)
    payload = {
        "model_id": row["id"],
        "model_source": row["source"],
        "model_source_ref": row.get("source_ref"),
        "model_slug": row["slug"],
        "address": str(parsed),
        "op": op,
        "base_text": shown_text,
        "base_hash": text_hash(source_text),
        "base_document_hash": row["content_hash"],
        "new_text": text,
        "statement": " ".join(statement.split()),
        "title": str(parsed.path),
        "claim": {"type": "definitional"},
        "probe_verdict": "not_runnable",
        "probe_reason": "no_probe_runner",
        "supersedes_memory_item_ids": list(dict.fromkeys(supersedes_memory_item_ids)),
        "domain_ids": [],
    }
    findings = [f.to_dict() for f in scan_for_agent_directives(text)]
    return proposals.create(
        target_kind=TARGET_KIND,
        action=action,
        subject=payload["statement"][:200] or str(parsed),
        payload=payload,
        target_id=target["id"] if target else None,
        created_by=actor_id,
        directive_findings=findings,
        evidence=[{"evidence_kind": "reviewer", "user_id": actor_id, "statement": payload["statement"]}],
    )


def _dry_run(document_json: dict, address, op: str, text: str) -> None:
    try:
        write_text(copy.deepcopy(document_json), address, op, text)
    except AddressError as exc:
        raise AnnotationReviewError(exc.code, 422) from exc


def _validate_effective(document_json: dict, live: list[dict], candidate: dict) -> None:
    from src.semantic.document_validation import validate_document

    document = apply_annotations(document_json, live)
    try:
        write_text(document, parse_address(candidate["address"]), candidate["op"], candidate["text"])
    except AddressError as exc:
        raise AnnotationReviewError(exc.code, 422) from exc
    if not validate_document(yaml.safe_dump(document, sort_keys=False, allow_unicode=True)).ok:
        raise AnnotationReviewError("effective_document_invalid", 422)


def decide_locked(
    conn: Connection,
    proposal: dict,
    *,
    decision: str,
    actor_id: str | None,
    note: str | None,
    edits: dict[str, Any] | None,
) -> SemanticOutcome:
    _, annotations, models = _repos()
    payload = dict(proposal["payload"] or {})
    if decision == "reject":
        return SemanticOutcome(payload=payload, findings=list(proposal.get("directive_findings") or []))
    unknown = set(edits or {}) - _EDITABLE
    if unknown:
        raise AnnotationReviewError("fields_not_editable", 422)
    if payload.get("probe_verdict") != "supports" and not (note or "").strip():
        raise AnnotationReviewError("verification_note_required", 422)
    row = _source_owned_model(models, payload["model_id"])
    parsed = parse_address(payload["address"])
    try:
        current = read_text(row["document_json"], parsed)
    except AddressError as exc:
        raise AnnotationReviewError("address_not_found", 409) from exc
    if text_hash(current) != payload["base_hash"]:
        raise AnnotationReviewError("base_changed", 409)
    action = proposal["action"]
    target = annotations.lock(proposal["target_id"], conn=conn) if proposal.get("target_id") else None
    if action in ("update", "retire") and (target is None or target["status"] not in ("active", "suspended")):
        raise AnnotationReviewError("annotation_not_live", 409)
    scope = (row["source"], row.get("source_ref"))
    if action == "retire":
        annotations.set_status(target["id"], status="retired", reason="retired_by_proposal", conn=conn)
        return SemanticOutcome(payload=payload, annotation={**target, "status": "retired"}, scope=scope,
                               audit_action="semantic_annotation.retire")
    if edits and "new_text" in edits:
        payload["new_text"] = _checked_text(payload["op"], edits["new_text"], row["document_json"])
    else:
        payload["new_text"] = _checked_text(payload["op"], payload.get("new_text"), row["document_json"])
    findings = [f.to_dict() for f in scan_for_agent_directives(payload["new_text"])]
    if action == "update":
        annotations.set_status(target["id"], status="superseded", reason="superseded_by_proposal", conn=conn)
    elif payload["op"] == "replace_text" and annotations.has_live_replace(payload["address"], conn=conn):
        raise AnnotationReviewError("duplicate_live_annotation", 409)
    live = [a for a in annotations.live_by_model([row["id"]]).get(row["id"], []) if not target or a["id"] != target["id"]]
    candidate = {"id": "candidate", "address": payload["address"], "op": payload["op"], "text": payload["new_text"]}
    _validate_effective(row["document_json"], live, candidate)
    created = annotations.create(
        model_id=row["id"],
        model_source=row["source"],
        model_source_ref=row.get("source_ref"),
        model_slug=row["slug"],
        address=payload["address"],
        upstream_id=None,
        op=payload["op"],
        text=payload["new_text"],
        base_text=payload.get("base_text") or "",
        base_hash=payload["base_hash"],
        proposal_id=proposal["id"],
        created_by=actor_id,
        supersedes_id=target["id"] if action == "update" else None,
        conn=conn,
    )
    return SemanticOutcome(
        payload=payload,
        findings=findings,
        annotation=created,
        scope=scope,
        audit_action="semantic_annotation.supersede" if action == "update" else "semantic_annotation.apply",
    )


def after_decision(outcome: SemanticOutcome, *, actor_id: str | None) -> None:
    if outcome.annotation is None or outcome.scope is None:
        return
    log_safe(
        user_id=actor_id,
        action=outcome.audit_action,
        resource=f"semantic_annotation:{outcome.annotation['id']}",
        params={"address": outcome.annotation["address"], "proposal_id": outcome.annotation.get("proposal_id")},
        result="success",
    )
    from src.semantic.scope_projection import project_source_scope

    try:
        project_source_scope(*outcome.scope)
    except Exception:
        logger.exception("re-projection after a semantic annotation failed for %s; the next sync retries it", outcome.scope)
```

`decide_locked` reads `annotations.live_by_model`, which opens its own connection. That is safe: it only reads committed rows, and the candidate is validated alongside them. The partial unique index is the last line of defence if two approvals race. Catch `sqlalchemy.exc.IntegrityError` around `annotations.create` and re-raise it as `AnnotationReviewError("duplicate_live_annotation", 409)`.

Add to `CATALOG` in `src/audit_events.py`:

```python
    "semantic_annotation.apply": AuditEvent(
        "semantic_annotation.apply", "mutation", "An approved proposal added a semantic annotation."
    ),
    "semantic_annotation.supersede": AuditEvent(
        "semantic_annotation.supersede", "mutation", "An approved proposal replaced a semantic annotation."
    ),
    "semantic_annotation.retire": AuditEvent(
        "semantic_annotation.retire", "mutation", "An approved proposal retired a semantic annotation."
    ),
```

- [ ] **Step 5: Dispatch in `decide()`**

In `src/corporate_memory/review.py`:

1. Import `from src.semantic import annotation_review`.
2. Inside `decide`, right after `proposal = proposals.lock_open(...)` and its `None` check, add:

```python
        if (proposal.get("target_kind") or "memory") == annotation_review.TARGET_KIND:
            if policy_decision == "auto":
                raise ReviewError("policy_declined", 409)
            try:
                outcome = annotation_review.decide_locked(
                    conn, proposal, decision=decision, actor_id=actor_id, note=note, edits=edits
                )
            except annotation_review.AnnotationReviewError as exc:
                raise ReviewError(exc.code, exc.status) from exc
            proposals.mark_decided(
                proposal_id,
                status=STATUS_APPLIED if decision == "approve" else STATUS_REJECTED,
                decided_by=actor_id,
                note=note,
                policy_decision=policy_decision,
                payload=outcome.payload,
                directive_findings=outcome.findings,
                conn=conn,
            )
            semantic = outcome
```

3. Initialise `semantic = None` and `item = None` before the `with` block (the existing `item = None` inside it moves up). Indent the existing memory path under `else:`. In that memory path, add as the first line `if edits and "new_text" in edits: raise ReviewError("fields_not_editable", 422)`.
4. After the `with` block:

```python
    if semantic is not None:
        annotation_review.after_decision(semantic, actor_id=actor_id)
    return {"proposal": proposals.get(proposal_id), "item": item, "annotation": semantic.annotation if semantic else None}
```

`ReviewError` gains no new constructor arguments. Error detail such as volatile counts is lost at this boundary, and the route re-derives it (Task 9).

- [ ] **Step 6: Run the tests**

Run: `.venv/bin/pytest tests/db_pg/test_semantic_annotation_review_pg.py tests/corporate_memory -q && .venv/bin/pytest tests/db_pg -k "memory_review or improvement_proposals" -q`
Expected: PASS. M2's own tests must stay green.

- [ ] **Step 7: Commit**

```bash
git add src/repositories/improvement_proposals_pg.py src/corporate_memory/policy.py src/corporate_memory/review.py src/semantic/annotation_review.py src/audit_events.py tests/db_pg/test_semantic_annotation_review_pg.py tests/corporate_memory/test_policy.py
git commit -m "feat(semantic): decide semantic proposals by writing annotations"
```

---

### Task 9: REST routes

**Files:**
- Create: `app/api/semantic_annotations.py`
- Modify: `app/main.py` (import and `include_router`)
- Modify: `app/api/memory_review.py` (`target_kind` filter, `new_text`, `target_kind` + `semantic` in summaries, `annotation` in the decision response)
- Modify: `src/audit_events.py` (`semantic_finding.submit`, `semantic_annotations.browse`)
- Modify: `src/audit_posture.py`
- Test: `tests/db_pg/test_semantic_annotations_api_pg.py`

**Interfaces:**
- Consumes: Task 8.
- Produces:
  - `POST /api/admin/semantic-findings`, returning 201 `SemanticFindingOut`
  - `GET /api/admin/semantic-annotations?model_id=&status=&limit=`, returning `SemanticAnnotationAdminListOut`
  - `GET /api/admin/semantic-annotations/{annotation_id}`, returning `SemanticAnnotationAdminOut`
  - `GET /api/semantic-models/{slug}/annotations`, returning `SemanticAnnotationListOut`
  - `GET /api/memory/proposals?target_kind=`
  - `PATCH /api/memory/proposals/{id}` accepting `new_text`

- [ ] **Step 1: Write the failing tests**

```python
from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg

from tests.db_pg.test_semantic_annotation_review_pg import MODEL_ID
from tests.db_pg.test_semantic_annotation_review_pg import _setup as _seed


def _setup(tmp_path, monkeypatch, pg_engine):
    client, token = _seed(tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: True)
    return client, token


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _finding(client, token, **overrides):
    body = {
        "address": f"{MODEL_ID}#dataset:orders/ai_context",
        "op": "append_caveat",
        "new_text": "Sentinel 'N/A' stands in for null.",
        "statement": "Text columns use a sentinel instead of null.",
    }
    body.update(overrides)
    return client.post("/api/admin/semantic-findings", json=body, headers=_auth(token))


def _approve(client, token, proposal_id, **body):
    return client.patch(
        f"/api/memory/proposals/{proposal_id}",
        json={"decision": "approve", "note": "checked against the data", **body},
        headers=_auth(token),
    )


def test_finding_to_annotation_to_reader(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    created = _finding(client, token)
    assert created.status_code == 201, created.text
    proposal_id = created.json()["proposal_id"]
    listed = client.get("/api/memory/proposals", params={"target_kind": "semantic_model"}, headers=_auth(token))
    assert [p["id"] for p in listed.json()["proposals"]] == [proposal_id]
    assert listed.json()["proposals"][0]["semantic"]["address"].endswith("dataset:orders/ai_context")
    decided = _approve(client, token, proposal_id)
    assert decided.status_code == 200, decided.text
    assert decided.json()["annotation"]["status"] == "active"
    context = client.get("/api/semantic-models/context", params={"semantic_type": "dataset"}, headers=_auth(token))
    assert "Sentinel 'N/A' stands in for null." in str(context.json())
    reader = client.get("/api/semantic-models/retail/annotations", headers=_auth(token))
    assert reader.status_code == 200
    assert "base_text" not in reader.json()["annotations"][0]


def test_volatile_count_is_a_typed_422(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    resp = _finding(client, token, new_text="There are 62 current orders.")
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "volatile_count"
    assert resp.json()["detail"]["counts"][0]["number"] == "62"


def test_approval_without_note_is_refused(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    proposal_id = _finding(client, token).json()["proposal_id"]
    resp = client.patch(f"/api/memory/proposals/{proposal_id}", json={"decision": "approve"}, headers=_auth(token))
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "verification_note_required"


def test_export_serves_effective_yaml_for_an_annotated_model(tmp_path, monkeypatch, pg_engine):
    import yaml

    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    before = client.get("/api/semantic-models/retail.yaml", headers=_auth(token))
    _approve(client, token, _finding(client, token, new_text='Key: "value" # é').json()["proposal_id"])
    after = client.get("/api/semantic-models/retail.yaml", headers=_auth(token))
    assert after.headers["ETag"] != before.headers["ETag"]
    doc = yaml.safe_load(after.text)
    assert 'Key: "value" # é' in doc["semantic_model"][0]["datasets"][0]["ai_context"]
    source = client.get("/api/semantic-models/retail.yaml", params={"layer": "source"}, headers=_auth(token))
    assert source.text == before.text


def test_search_never_returns_replaced_source_text(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    proposal_id = _finding(
        client, token, address=f"{MODEL_ID}#dataset:orders/description", op="replace_text", new_text="Orders, all channels"
    ).json()["proposal_id"]
    _approve(client, token, proposal_id)
    [model] = client.get("/api/semantic-models/search", params={"q": "retail"}, headers=_auth(token)).json()["models"]
    assert "Orders, all channels" in model["document"]
    assert "description: Orders\n" not in model["document"]


def test_switch_off_hides_annotations_from_readers(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    before = client.get("/api/semantic-models/retail.yaml", headers=_auth(token))
    _approve(client, token, _finding(client, token).json()["proposal_id"])
    monkeypatch.setattr("src.semantic.effective.annotations_enabled", lambda: False)
    off = client.get("/api/semantic-models/retail.yaml", headers=_auth(token))
    assert off.text == before.text
    assert off.headers["ETag"] == before.headers["ETag"]


def test_admin_list_includes_base_text(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    _approve(client, token, _finding(client, token).json()["proposal_id"])
    resp = client.get("/api/admin/semantic-annotations", headers=_auth(token))
    assert resp.status_code == 200
    [annotation] = resp.json()["annotations"]
    assert annotation["base_text"] == "Use for sales."
    one = client.get(f"/api/admin/semantic-annotations/{annotation['id']}", headers=_auth(token))
    assert one.json()["id"] == annotation["id"]


def test_switch_off_answers_feature_disabled(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("src.semantic.annotation_review.annotations_enabled", lambda: False)
    monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: False)
    assert _finding(client, token).status_code == 409
    assert client.get("/api/admin/semantic-annotations", headers=_auth(token)).json()["detail"]["error"] == "feature_disabled"
```

`/api/semantic-models/context` builds its selections from query params. Check how `tests/test_cli_semantic_model_context.py` calls it, and use the same parameter names.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/db_pg/test_semantic_annotations_api_pg.py -q`
Expected: FAIL with 404 on `/api/admin/semantic-findings`.

- [ ] **Step 3: Write the routes**

`app/api/semantic_annotations.py`:

```python
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.semantic_models import _can_read_model
from app.auth.access import require_admin
from app.auth.dependencies import _get_db, get_current_user
from src.audit_helpers import log_safe
from src.semantic.annotation_review import AnnotationReviewError, submit_finding
from src.semantic.effective import annotations_enabled

router = APIRouter(tags=["semantic"])

AnnotationStatus = Literal["active", "suspended", "orphaned", "retired", "superseded"]


class SemanticFindingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: str = Field(..., min_length=3, max_length=1000)
    action: Literal["create", "update", "retire"] = "create"
    op: Literal["append_caveat", "replace_text"] | None = None
    new_text: str | None = Field(None, max_length=4000)
    statement: str = Field(..., min_length=1, max_length=2000)
    annotation_id: str | None = Field(None, max_length=100)
    supersedes_memory_item_ids: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=50)


class SemanticFindingOut(BaseModel):
    proposal_id: str
    status: str
    action: str
    address: str
    directive_findings: list[dict[str, Any]]


class SemanticAnnotationOut(BaseModel):
    id: str
    model_id: str
    address: str
    op: str
    text: str
    status: str
    status_reason: str | None
    proposal_id: str | None
    supersedes_id: str | None
    created_by: str | None
    created_at: datetime
    status_changed_at: datetime


class SemanticAnnotationAdminOut(SemanticAnnotationOut):
    base_text: str


class SemanticAnnotationListOut(BaseModel):
    annotations: list[SemanticAnnotationOut]


class SemanticAnnotationAdminListOut(BaseModel):
    annotations: list[SemanticAnnotationAdminOut]


def _repo():
    from src.repositories import semantic_annotations_repo

    repo = semantic_annotations_repo()
    if not annotations_enabled():
        raise HTTPException(status_code=409, detail={"error": "feature_disabled"})
    return repo


def _error(exc: AnnotationReviewError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code, **exc.detail})


@router.post("/api/admin/semantic-findings", status_code=201, response_model=SemanticFindingOut)
def submit_semantic_finding(body: SemanticFindingIn, user: dict = Depends(require_admin)) -> SemanticFindingOut:
    """Submit a finding about one attribute of a source-owned semantic model. It opens a proposal in the review queue."""
    _repo()
    try:
        proposal = submit_finding(
            actor_id=str(user["id"]),
            address=body.address,
            action=body.action,
            op=body.op,
            new_text=body.new_text,
            statement=body.statement,
            annotation_id=body.annotation_id,
            supersedes_memory_item_ids=body.supersedes_memory_item_ids,
        )
    except AnnotationReviewError as exc:
        raise _error(exc) from exc
    log_safe(
        user_id=str(user["id"]),
        action="semantic_finding.submit",
        resource=f"improvement_proposal:{proposal['id']}",
        params={"address": proposal["payload"]["address"], "action": body.action, "op": proposal["payload"]["op"]},
        result="success",
    )
    return SemanticFindingOut(
        proposal_id=proposal["id"],
        status=proposal["status"],
        action=proposal["action"],
        address=proposal["payload"]["address"],
        directive_findings=list(proposal.get("directive_findings") or []),
    )


@router.get("/api/admin/semantic-annotations", response_model=SemanticAnnotationAdminListOut)
def list_semantic_annotations(
    model_id: str | None = Query(None, max_length=500),
    status: AnnotationStatus | None = Query(None),
    limit: int = Query(200, ge=1, le=500),
    user: dict = Depends(require_admin),
) -> SemanticAnnotationAdminListOut:
    """Every semantic annotation, with the source text it was drafted against."""
    rows = _repo().list(model_id=model_id, status=status, limit=limit)
    log_safe(user_id=str(user["id"]), action="semantic_annotations.browse", resource="semantic_annotations",
             params={"model_id": model_id, "status": status}, result="success")
    return SemanticAnnotationAdminListOut(annotations=[SemanticAnnotationAdminOut.model_validate(r) for r in rows])


@router.get("/api/admin/semantic-annotations/{annotation_id}", response_model=SemanticAnnotationAdminOut)
def get_semantic_annotation(annotation_id: str, user: dict = Depends(require_admin)) -> SemanticAnnotationAdminOut:
    """One semantic annotation, with the source text it was drafted against."""
    row = _repo().get(annotation_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "annotation_not_found"})
    log_safe(user_id=str(user["id"]), action="semantic_annotations.browse",
             resource=f"semantic_annotation:{annotation_id}", params={}, result="success")
    return SemanticAnnotationAdminOut.model_validate(row)


@router.get("/api/semantic-models/{slug}/annotations", response_model=SemanticAnnotationListOut)
def list_model_annotations(
    slug: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> SemanticAnnotationListOut:
    """The annotations every reader of this semantic model currently receives."""
    from src.repositories import semantic_model_repo

    repo = _repo()
    row = semantic_model_repo().get_by_slug(slug)
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "model_not_found"})
    if not _can_read_model(user, row, conn):
        raise HTTPException(status_code=403, detail={"error": "model_not_readable"})
    rows = repo.list(model_id=row["id"], status="active")
    return SemanticAnnotationListOut(annotations=[SemanticAnnotationOut.model_validate(r) for r in rows])
```

Register it in `app/main.py`: `from app.api.semantic_annotations import router as semantic_annotations_router` and `app.include_router(semantic_annotations_router)`. Put it **before** the semantic-models router, so `/api/semantic-models/{slug}/annotations` is matched before any catch-all route of that module.

Add to `CATALOG`:

```python
    "semantic_finding.submit": AuditEvent(
        "semantic_finding.submit", "mutation", "An admin submitted a semantic-layer finding as an improvement proposal."
    ),
    "semantic_annotations.browse": AuditEvent(
        "semantic_annotations.browse", "read", "An admin listed or opened semantic annotations."
    ),
```

Add to `src/audit_posture.py`, under a `# -- app.api.semantic_annotations --` header (the existing grouping convention; the header is a section label the file already uses for every module):
- `POSTURE`: `"POST /api/admin/semantic-findings": "semantic_finding.submit",`
- `READ_POSTURE`:
  - `"GET /api/admin/semantic-annotations": "semantic_annotations.browse",`
  - `"GET /api/admin/semantic-annotations/{annotation_id}": "semantic_annotations.browse",`
  - `"GET /api/semantic-models/{slug}/annotations": "exempt:ui_support",`

- [ ] **Step 4: Extend M2's review routes**

In `app/api/memory_review.py`:

```python
class SemanticEditOut(BaseModel):
    model_id: str
    address: str
    op: str
    base_text: str
    new_text: str
    probe_verdict: str
    probe_reason: str | None
    supersedes_memory_item_ids: list[str]
```

1. Add `target_kind: str` and `semantic: SemanticEditOut | None` to `MemoryProposalSummaryOut`.
2. In `_summary`, add:

```python
        "target_kind": row.get("target_kind") or "memory",
        "semantic": _semantic(payload) if (row.get("target_kind") or "memory") == "semantic_model" else None,
```

   with this helper:

```python
def _semantic(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "model_id": str(payload.get("model_id") or ""),
        "address": str(payload.get("address") or ""),
        "op": str(payload.get("op") or ""),
        "base_text": str(payload.get("base_text") or ""),
        "new_text": str(payload.get("new_text") or ""),
        "probe_verdict": str(payload.get("probe_verdict") or ""),
        "probe_reason": payload.get("probe_reason"),
        "supersedes_memory_item_ids": list(payload.get("supersedes_memory_item_ids") or []),
    }
```

3. Add `target_kind: Literal["memory", "semantic_model"] | None = Query(None)` to `list_memory_proposals`, and pass `target_kind=target_kind` to `improvement_proposals_repo().list(...)`.
4. Add `new_text: str | None = Field(None, max_length=4000)` to `MemoryProposalDecisionIn`.
5. Add `annotation: SemanticAnnotationOut | None = None` to `MemoryDecisionOut`, importing `SemanticAnnotationOut` from `app.api.semantic_annotations`. In `decide_memory_proposal`, build the response with `annotation=SemanticAnnotationOut.model_validate(result["annotation"]) if result.get("annotation") else None`, and add `"target_kind": row.get("target_kind") or "memory"` to the audit `params`.
6. Restore the volatile-count detail that `ReviewError` cannot carry. In the `except ReviewError` branch:

```python
    except ReviewError as exc:
        if exc.code == "volatile_count" and body.new_text:
            from src.semantic.volatile_counts import find_volatile_counts, nouns_from_document
            from src.repositories import semantic_model_repo

            model = semantic_model_repo().get((row.get("payload") or {}).get("model_id") or "") or {}
            counts = find_volatile_counts(body.new_text, nouns_from_document(model.get("document_json") or {}))
            raise HTTPException(status_code=422, detail={"error": exc.code, "counts": [c.to_dict() for c in counts]}) from exc
        raise _review_error(exc) from exc
```

- [ ] **Step 5: Run the tests**

Run: `.venv/bin/pytest tests/db_pg/test_semantic_annotations_api_pg.py tests/db_pg -k "memory_review" tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add app/api/semantic_annotations.py app/main.py app/api/memory_review.py src/audit_events.py src/audit_posture.py tests/db_pg/test_semantic_annotations_api_pg.py
git commit -m "feat(semantic): routes for findings and annotations, semantic proposals in the review queue"
```

---

### Task 10: CLI

**Files:**
- Modify: `cli/commands/admin_semantic.py` (`findings submit`, `annotations list|show`)
- Modify: `cli/commands/semantic_model.py` (`annotations`, `export --layer`)
- Modify: `cli/commands/memory_admin.py` (`proposals list --target`, `proposals approve --text`)
- Test: `tests/test_cli_semantic_annotations.py`

**Interfaces:**
- Consumes: the Task 9 routes.

- [ ] **Step 1: Write the failing test**

```python
from __future__ import annotations

import json

from typer.testing import CliRunner

runner = CliRunner()


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def test_findings_submit_posts_the_body(monkeypatch):
    from cli.commands import admin_semantic

    sent = {}

    def fake_post(path, json=None, **kw):
        sent.update(path=path, body=json)
        return FakeResponse(201, {"proposal_id": "prop_1", "status": "unverified", "action": "create",
                                  "address": json["address"], "directive_findings": []})

    monkeypatch.setattr(admin_semantic, "api_post", fake_post)
    result = runner.invoke(
        admin_semantic.admin_semantic_app,
        ["findings", "submit", "git/repo-a/retail#dataset:orders/ai_context", "--op", "append_caveat",
         "--text", "Sentinel rows.", "--statement", "Sentinel instead of null."],
    )
    assert result.exit_code == 0, result.output
    assert sent["path"] == "/api/admin/semantic-findings"
    assert sent["body"]["new_text"] == "Sentinel rows."
    assert "prop_1" in result.output


def test_findings_submit_shows_volatile_counts(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(admin_semantic, "api_post", lambda *a, **k: FakeResponse(
        422, {"detail": {"error": "volatile_count", "counts": [{"number": "62", "noun": "orders", "excerpt": "62 orders"}]}}))
    result = runner.invoke(
        admin_semantic.admin_semantic_app,
        ["findings", "submit", "git/repo-a/retail#dataset:orders/ai_context", "--op", "append_caveat",
         "--text", "62 orders.", "--statement", "s"],
    )
    assert result.exit_code == 1
    assert "62 orders" in result.output


def test_annotations_list_as_json(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(admin_semantic, "api_get", lambda *a, **k: FakeResponse(200, {"annotations": []}))
    result = runner.invoke(admin_semantic.admin_semantic_app, ["annotations", "list", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output) == {"annotations": []}


def test_postgres_only_message_on_501(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(admin_semantic, "api_get", lambda *a, **k: FakeResponse(501, {"error": "requires_postgres_backend"}))
    result = runner.invoke(admin_semantic.admin_semantic_app, ["annotations", "list"])
    assert result.exit_code == 1
    assert "Postgres" in result.output
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_cli_semantic_annotations.py -q`
Expected: FAIL with `No such command 'findings'`.

- [ ] **Step 3: Write the commands**

Append to `cli/commands/admin_semantic.py`, reusing its existing imports of `api_get`, `api_post`, `render_error`, `json` and `typer` (add any that are missing):

```python
_PG_ONLY = "This command needs the Postgres app-state backend — this instance still runs the frozen DuckDB backend."

findings_app = typer.Typer(help="Findings about a semantic model, submitted as proposals for review")
admin_semantic_app.add_typer(findings_app, name="findings")
annotations_app = typer.Typer(help="Approved caveats and corrections layered over source-owned semantic models")
admin_semantic_app.add_typer(annotations_app, name="annotations")


def _fail(resp) -> None:
    if resp.status_code == 501:
        typer.echo(_PG_ONLY, err=True)
        raise typer.Exit(1)
    try:
        body = resp.json()
    except ValueError:
        body = {"detail": resp.text}
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict) and detail.get("error") == "volatile_count":
        for count in detail.get("counts") or []:
            typer.echo(f"Hard-coded count: '{count['excerpt']}'. Point to a metric or a query instead.", err=True)
        raise typer.Exit(1)
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


@findings_app.command("submit")
def findings_submit(
    address: str = typer.Argument(..., help="<model id>#<path>/<attribute>, e.g. git/repo-a/retail#dataset:orders/field:status/ai_context"),
    statement: str = typer.Option(..., "--statement", help="What you found, in one sentence"),
    text: str | None = typer.Option(None, "--text", help="The caveat, or the full replacement text"),
    op: str | None = typer.Option(None, "--op", help="append_caveat or replace_text"),
    action: str = typer.Option("create", "--action", help="create, update or retire"),
    annotation_id: str | None = typer.Option(None, "--annotation", help="The annotation an update or retire acts on"),
    supersedes: list[str] = typer.Option([], "--supersedes", help="A memory item this finding replaces (repeatable)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Submit a finding about a source-owned semantic model; it opens a proposal for review."""
    body = {"address": address, "statement": statement, "action": action, "new_text": text, "op": op,
            "annotation_id": annotation_id, "supersedes_memory_item_ids": supersedes}
    resp = api_post("/api/admin/semantic-findings", json={k: v for k, v in body.items() if v is not None})
    if resp.status_code != 201:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo(f"Proposal {data['proposal_id']} opened for {data['address']}.")
    typer.echo(f"Review it: agnes admin memory proposals show {data['proposal_id']}")


@annotations_app.command("list")
def annotations_list(
    model_id: str | None = typer.Option(None, "--model", help="Only this semantic model id"),
    status: str | None = typer.Option(None, "--status", help="active, suspended, orphaned, retired or superseded"),
    limit: int = typer.Option(200, "--limit"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """List semantic annotations."""
    params = {k: v for k, v in {"model_id": model_id, "status": status, "limit": limit}.items() if v is not None}
    resp = api_get("/api/admin/semantic-annotations", params=params)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    if not data["annotations"]:
        typer.echo("No semantic annotations.")
        return
    for a in data["annotations"]:
        typer.echo(f"{a['id']}  {a['status']:<10}  {a['op']:<13}  {a['address']}")


@annotations_app.command("show")
def annotations_show(
    annotation_id: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show one semantic annotation and the source text it was drafted against."""
    resp = api_get(f"/api/admin/semantic-annotations/{annotation_id}")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo(f"{data['address']}  ({data['status']}, {data['op']})")
    typer.echo(f"Source text: {data['base_text'] or '(empty)'}")
    typer.echo(f"Annotation:  {data['text']}")
```

In `cli/commands/semantic_model.py`:

1. Add `annotations`:

```python
@semantic_model_app.command("annotations")
def annotations(slug: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """The approved caveats and corrections every reader of this model receives."""
    resp = api_get(f"/api/semantic-models/{slug}/annotations")
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json() if resp.text else {}), err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    for a in data["annotations"]:
        typer.echo(f"{a['address'].split('#', 1)[1]}: {a['text']}")
```

2. Add `layer: str = typer.Option("effective", "--layer", help="effective, or source (admins only)")` to `export`, and pass `params={"layer": layer}` on its `api_get`.

In `cli/commands/memory_admin.py`:

1. Add `target: str | None = typer.Option(None, "--target", help="memory or semantic_model")` to `proposals list`, sent as `target_kind`.
2. Add `text: str | None = typer.Option(None, "--text", help="Edited text for a semantic proposal")` to `proposals approve`, sent as `new_text`.
3. When a proposal's `target_kind` is `semantic_model`, `show` prints `semantic.address`, `semantic.base_text` and `semantic.new_text`.

- [ ] **Step 4: Run it to verify it passes**

Run: `.venv/bin/pytest tests/test_cli_semantic_annotations.py tests/test_cli_memory_review.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add cli/commands/admin_semantic.py cli/commands/semantic_model.py cli/commands/memory_admin.py tests/test_cli_semantic_annotations.py
git commit -m "feat(semantic): CLI for findings, annotations and the source layer"
```

---

### Task 11: Repo-wide gates, docs and changelog

**Files:**
- Modify: `tests/test_documentation_api_triple_surface.py` (`_EXEMPT`)
- Modify: `docs/api-reference.md` (sections and the "Endpoint inventory" appendix)
- Modify: `tests/snapshots/openapi.json` (regenerated) and `web/src/api/schema.d.ts` (regenerated)
- Modify: `tests/db_pg/test_get_status_parity_sweep.py`, `tests/db_pg/test_mutation_status_parity_sweep.py` (`_PG_ONLY_ROUTE_EXEMPTIONS`)
- Modify: `tests/db_pg/test_endpoints_smoke.py` (a smoke class)
- Modify: `GLOSSARY.md` (a new *Semantic Layer* area)
- Modify: `docs/semantic-layer.md` (a "Semantic annotations" section)
- Create: `changelog.d/semantic-annotations.md`

- [ ] **Step 1: Classify the routes for MCP**

Add to `_EXEMPT`:

```python
    "/api/admin/semantic-findings": (
        "admin write that opens a review proposal, CLI-reachable (agnes admin semantic findings submit) "
        "but deliberately not MCP-exposed: an agent never files and lands its own changes to what agents read"
    ),
    "/api/admin/semantic-annotations": (
        "admin review data, CLI-reachable (agnes admin semantic annotations list); not MCP-exposed, "
        "agents receive annotations already merged into semantic_model_get and get_semantic_context"
    ),
    "/api/admin/semantic-annotations/{annotation_id}": (
        "admin review data, CLI-reachable (agnes admin semantic annotations show); not MCP-exposed, "
        "agents receive annotations already merged into semantic_model_get and get_semantic_context"
    ),
    "/api/semantic-models/{slug}/annotations": (
        "CLI-reachable (agnes semantic-model annotations); not a separate MCP tool because the same text "
        "already reaches agents merged into semantic_model_get and get_semantic_context"
    ),
```

- [ ] **Step 2: Document the routes**

In `docs/api-reference.md`, add a "Semantic annotations" section. Give each route its method, path, auth, body, response and error codes:

- `feature_disabled` 409
- `model_not_found` 404
- `model_not_source_owned` 422
- `invalid_address` / `op_not_allowed_for_attribute` 422
- `address_not_found` 404 / 409
- `volatile_count` 422 with `counts`
- `duplicate_open_proposal` 409
- `annotation_not_live` 409
- `requires_postgres_backend` 501

Also document `GET /api/semantic-models/{slug}.yaml?layer=` (403 `source_layer_restricted`), and the review changes: `?target_kind=`, `new_text`, `verification_note_required`, `base_changed`, `duplicate_live_annotation`, `fields_not_editable`, `effective_document_invalid`. Add the four new paths verbatim to the "Endpoint inventory" appendix.

- [ ] **Step 3: Regenerate the OpenAPI snapshot**

Run: `make update-openapi-snapshot`
Expected: `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts` change; nothing is removed.

- [ ] **Step 4: Run the sweeps and add exactly what they name**

Run: `.venv/bin/pytest tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py -q`

For each route a sweep reports, add an entry to that file's `_PG_ONLY_ROUTE_EXEMPTIONS`:

`"GET /api/admin/semantic-annotations": "semantic_annotations is a Postgres-only table; DuckDB answers the typed 501",`

Use the same reason for `POST /api/admin/semantic-findings`. Re-run until both pass.

- [ ] **Step 5: Add the smoke class**

In `tests/db_pg/test_endpoints_smoke.py`:

```python
class TestSemanticAnnotationsSmoke:
    COVERED_ROUTES = {
        "POST /api/admin/semantic-findings",
        "GET /api/admin/semantic-annotations",
        "GET /api/admin/semantic-annotations/{annotation_id}",
        "GET /api/semantic-models/{slug}/annotations",
    }

    def test_list(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: True)
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = c.get("/api/admin/semantic-annotations", headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            assert r.json()["error"] == "requires_postgres_backend"
            return
        assert r.status_code == 200, r.text
        assert c.get("/api/admin/semantic-annotations/sann_missing", headers=h).status_code == 404
        assert c.get("/api/semantic-models/missing/annotations", headers=h).status_code == 404

    def test_submit_validates(self, seeded_app_both, monkeypatch):
        monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: True)
        monkeypatch.setattr("src.semantic.annotation_review.annotations_enabled", lambda: True)
        c, h = seeded_app_both["client"], _admin_headers(seeded_app_both)
        r = c.post("/api/admin/semantic-findings", json={"address": "bad", "statement": "s"}, headers=h)
        if seeded_app_both["backend"] == "duckdb":
            assert r.status_code == 501, r.text
            return
        assert r.status_code == 422
        assert r.json()["detail"]["error"] == "invalid_address"

    def test_requires_admin(self, seeded_app_both):
        c, h = seeded_app_both["client"], _analyst_headers(seeded_app_both)
        assert c.get("/api/admin/semantic-annotations", headers=h).status_code == 403
        assert c.post("/api/admin/semantic-findings", json={"address": "x#y", "statement": "s"}, headers=h).status_code == 403
```

- [ ] **Step 6: Glossary and reference doc**

Add to `GLOSSARY.md` a `## Semantic Layer` area, placed after `## Ontology`'s parent area (or wherever the area order the file uses puts it). It holds the three terms from spec §13: **Semantic Annotation**, **Data Probe** (marked _(not built yet)_, since probes arrive in slice 2) and **Effective Document**, each with its _Avoid_ line exactly as the spec words it.

Add a "Semantic annotations" section to `docs/semantic-layer.md`. Cover:

- what an annotation is;
- that the source's document is never edited;
- the address grammar and the two ops;
- the switch;
- the drift rule (a changed base suspends, a missing object orphans);
- that readers get the effective document, and `?layer=source` is admin-only;
- the review flow (`agnes admin semantic findings submit` → `agnes admin memory proposals approve --note …`);
- a pointer to the spec.

- [ ] **Step 7: Changelog fragment**

`changelog.d/semantic-annotations.md`:

```markdown
### Added
- Admins can correct or add a caveat to a semantic model that a sync source owns, without detaching it:
  `agnes admin semantic findings submit` opens a proposal, and approving it in the memory review queue applies
  it as a semantic annotation that every reader of the model receives (semantic-layer context, the YAML
  export, `agnes pull`, CLAUDE.md and projected glossary, metric and column descriptions). A sync never deletes
  an annotation; when the source's own text under it changes, the annotation stops being served until it is
  reviewed again. Off by default (`semantic_layer.annotations_enabled`); Postgres only.
```

- [ ] **Step 8: Run the gates**

```bash
source .venv/bin/activate
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py tests/test_openapi_snapshot.py tests/test_changelog_integrity.py tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py tests/test_document_links.py -q
.venv/bin/pytest tests/db_pg/test_endpoints_smoke.py -k SemanticAnnotations -q
.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q
```

Expected: all PASS. A failure in code this plan did not touch: reproduce it on a detached worktree at `origin/main` before blaming the diff (never a bare `git stash`).

- [ ] **Step 9: Commit**

```bash
git add tests/test_documentation_api_triple_surface.py docs/api-reference.md tests/snapshots/openapi.json web/src/api/schema.d.ts tests/db_pg/test_get_status_parity_sweep.py tests/db_pg/test_mutation_status_parity_sweep.py tests/db_pg/test_endpoints_smoke.py GLOSSARY.md docs/semantic-layer.md changelog.d/semantic-annotations.md
git commit -m "docs(semantic): document semantic annotations; register routes with the repo-wide gates"
```

---

### Task 12: Review and open the PR

- [ ] **Step 1: Run `/agnes-review` on the branch** and fix what it finds.
- [ ] **Step 2: Scan the diff of shipped files** for customer-specific tokens: `git diff origin/main --stat`, then read every changed file outside `docs/`, `tests/` and `.claude/`.
- [ ] **Step 3: Open the PR ready (not draft).**
  - Title: `feat(semantic): semantic annotations, slice 1`.
  - The body says:
    - it implements slice 1 of the spec;
    - it depends on M2;
    - the two deliberate limits: admins only, source-owned models only;
    - the gate it adds: `tests/test_semantic_effective_reads.py`;
    - the guard's allowlist classification from Task 7 Step 5, with one line per entry.
  - End the body with `Refs #3258, TEAG-293`.
- [ ] **Step 4: Arm auto-fix and auto-merge** per `CLAUDE.md` → *Git commits & pull requests*.

## Out of scope (later slices)

- Data probes, the claim vocabulary beyond `definitional`, the verification identity and budgets (slice 2).
- Landing detection, re-addressing by upstream id, handoff export, notifications, health findings (slice 3).
- The improvement agent's routing, `flag_semantic_issue` writing signals, curators reviewing semantic proposals, proposals against Agnes-owned models, `retarget`, stopgap conversion and `supersedes_memory_item_ids` opening proposals on memory items (slice 4).
- The `layer` parameter on MCP `semantic_model_get`. Slice 1 adds it on REST and CLI only, because the source layer is admin-only and the MCP tool serves agents.
- The user-documentation page under `app/user_docs/`. It changes in the PR that turns the switch on for an instance, per the spec.
