# M9a Agent Lessons Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A lesson session analysis finds in a named agent's conversation stays with that agent, as a pending note for the agent's owner, and reaches the organisation only when the owner submits it for review.

**Architecture:** The conversation export already carries the session's `agent_id`; `ConversationRecord` keeps it. Capture runs the same organisation signal pass, but when the conversation is a named agent's and the `agent_memory_capture` switch is on, the organisation-kind drafts are stored under a new origin, `agent_capture`, with `memory_signals.agent_id`, outside the conversation's organisation set. A code router, a sibling of M9's personal router, de-duplicates them and writes pending notes into the agent's notebook through `write_memory`, shared to every caller (`agent:<id>` from M11). The organisation pipeline's reads exclude the agent-capture origins. `suggest_note` carries `agent_id` so a promoted lesson's evidence names the agent it was learned in. The store does not change until M11.

**Tech Stack:** Python 3.13, FastAPI, SQLAlchemy and Alembic (Postgres only), pytest with the `pg` marker.

**Spec:** [`docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md`](../specs/2026-10-12-unified-memory-scopes-design.md): §5.5 (per-agent loop), §4.1 (`memory_signals`, `improvement_proposal_evidence` rows), §6, §14 (M9a), §17 U16–U19, §18 Q13–Q15. Ruling of 2026-10-14 (Jordan Burger, relayed by the memory coordinator): each agent is treated separately in the improvement loop by default.

## Global Constraints

- **Cross-plan review of 2026-10-14** (supersedes anything below that contradicts it):
  - **Retention, as M9's.** A dropped lesson's signal (duplicate, declined, refused) is deleted, unconsumed ones older than 14 days are deleted at each routing, and deleting an agent's note deletes the signal behind it. `src/session_purge.py::purge_user` also deletes `memory_signals` with `origin = 'agent_capture' AND user_id = :user` (the caller's words). Task 3's test asserts the `agent_capture` rows left after the duplicate, the stale and the deleted cases, as M9's `test_a_personal_subject_never_lingers_after_routing_expiry_or_deletion` does.
  - **No lesson is lost to a failed write** (Devin review). The agent lessons are stored in the same transaction as the conversation's organisation set: `replace_for_conversation` gains a keyword `agent_rows: list[dict] = ()` and inserts them under `origin='agent_capture'` (idempotent, as `record_agent_signals`) before it commits, so either both are stored or neither is and the capture stays pending for its retry. Only routing runs outside that transaction, and a routing failure leaves the signals unconsumed: `route_pending_agents()` (in `agent_capture.py`, routing every agent with unconsumed signals inside the window) runs at the end of every improvement run, so a lesson whose routing failed is routed within one run. Task 4's test gains one case: when `route_agent` raises, the capture is still `STORED` with its lessons in `agent_rows`; `route_pending_agents()` (Task 3) routes them at the end of the next improvement run.
  - **The organisation reads keep `owner_user_id IS NULL`** beside the routed-origin exclusion.
  - **Vašek Nosek's review of 2026-10-14** (#4481; supersedes the tasks below where they differ):
    - **Only an org-wide lesson with no personal data goes to the agent** (his point 2). A lesson is kept with the agent only when its draft's `audience_hint` is `org-wide` and its `pii_findings` is empty. A `team` or `personal` audience, or any finding, leaves the draft in the conversation's organisation set, where review handles audiences and contact details as today. An approved agent note reaches every caller, so it must hold nothing narrower than everyone. Task 4's split adds both conditions (`_stays_with_agent`), and its test adds one `team` lesson that stays in `organisation`. Facts drawn from a source only that caller can read stay an open question for Jordan Burger's ruling on the agent loop (below).
    - **Clean-up runs every improvement run, whatever the switch** (his point 6). `route_pending_agents()` calls `delete_stale_agent_signals(before=_lookback_start())` first, before it checks `agent_capture_on()`, so a lesson whose switch was turned off, or whose agent was deleted, is still deleted after 14 days. `route_agent` keeps its own call.
    - **Erasing a person erases what was built from their words** (his point 6). `purge_user` first deletes every pending agent note whose id is the `capture_id` of one of the person's `agent_capture` signals (through `agent_memories_repo()`), then the signals. An active note stays: the owner approved it, and it names no caller.
    - **An agent set to `off`, or a conversation started without memory, keeps today's behaviour** (his point 7, a ruling). `off` refuses the agent's notebook, as for the agent's own writes; it does not take the conversation out of the organisation's loop, which never read the agent's setting. So `capturing_agent` returns `None` and the conversation's lessons go to organisation review exactly as a default-agent conversation's do. Spec §5.5 point 4 now says so. Cost if wrong: an owner who turned memory off expects the agent's conversations to teach nothing at all; the alternative is to drop the lessons, one line in `capture_signals`.
    - **Under the U5 hold, an agent set to `auto` still waits** (his point 8). The guide's section (Task 5) says so, and spec §14's M9b row covers agent lessons.
    - **Deferral at the pending cap is not silent** (his point 3, part). A lesson deferred because the owner's notebook holds `agent_memory_max_pending` notes logs `memory.agent_capture` with `status="deferred"` once per routing, so a full queue shows in the audit log. Whether an unread queue falls back to organisation review is for Jordan Burger (below).
  - **Ruled 2026-10-15 (Jordan Burger; supersedes U17/U19 below where they differ):**
    - **A1(b): an organisation-relevant lesson also goes to organisation review.** A lesson that stays with the agent (`_stays_with_agent`: an organisation kind, audience everyone, no personal data) is also kept in the conversation's organisation set, stamped with the agent's `agent_id`, so it reaches review like any signal, with "learned in agent *name*" shown from the evidence's `agent_id`. An unread owner queue therefore never loses a lesson. A narrower lesson stays in the organisation set only, as before. Task 4's split changes accordingly (below). Cost: if review approves the lesson and the owner approves the agent note too, the agent's runs get it twice (once from the organisation, once from the notebook); the router's `_known` check stops that whenever the organisation item already exists when the lesson routes.
    - **A1(b): the agent's owner gets an Inbox item.** After `route_agent` writes, it calls `app/services/rolling_notify.py::announce_count(owner_id, payload, pending_count, resolution=...)` (#4464's per-person rolling item) with `event_key = "agent_lessons:<agent_id>"`, the title "N lessons from <agent name> wait on you", the URL of the agent's page, and the count of the agent's pending captured notes; a count of 0 closes it. If `rolling_notify` is not on `main` when this milestone is built, the Inbox item moves to the agent notes panel's milestone (spec §14, M14) and this plan only records the count.
    - **A2: build M9a now**, after #4481 merges; its migration joins the session-analysis migration order (SA2-1, SA2-18, SA2-17, then memory), and the coordinator is told before it is queued.
    - The review card shows "learned in agent *name*": `app/api/memory_review.py` resolves `MemoryEvidenceOut.agent_id` to the agent's name for the card (Task 2), and the web review card renders it beside the evidence (one label, through the existing evidence row pattern).
  - **Readers.** Once M10 lands, the router's reads take `MemoryReader.agent_router(agent_id)` (M10 adds it).

- **Order.** Build after M9 (#4314) merges: this plan reuses M9's router module layout, `content_hash`, the lookback constant and M9's migration pattern. Until then, build on M9's branch.
- **Which conversations are an agent's** (U16): a chat session whose `agent_id` is a named agent (`agents.is_default` false) — web chat with a named agent, the agent API's sessions and one-shot responses, scheduled runs, and a delegated child session (the delegate's). The default agent's conversations and uploaded analyst sessions stay in the organisation loop, unchanged.
- **Where signals go** (U17): organisation-kind signals (`user_taught`, `user_corrected`, `source_gap`) from an agent's conversation become pending notes in the agent's notebook; `user_stated_self` stays personal (M9); `knowledge_missing` stays in the organisation's Open Knowledge Questions (§18 Q14).
- **What the owner sees** (U18): the note's statement and the conversation's date; never the caller's identity or the evidence quote unless the caller is the owner. The router writes the note with `written_by_user_id` = the agent's owner and no session id, so no caller id reaches the notebook.
- **Promotion** (U19): only the owner's **Suggest for everyone** (`suggest_note`) moves a lesson to the organisation; the note becomes `suggested`, as today.
- **Every captured note waits** (U5 hold): `write_memory(..., always_pending=True)`; the agent's `memory_write_mode = off` refuses.
- **Switch:** `agent_memory_capture`, default off, requires corporate memory and agent profiles (§18 Q13). Off: today's behaviour exactly.
- **The organisation reads filter on origin, not on `agent_id`:** a promoted signal keeps `agent_id` as provenance and must still reach review (§5.5 point 2).
- **Session-analysis seam** (agreed 2026-10-14): the session-analysis slice SA2-18 (#4479) owns `ConversationRecord.agent_id` (after `user_id`, default `None`), `record_from_conversation` mapping the export's `agent_id`, and a nullable `session_facets.agent_id`. Capture reads `record.agent_id`, never the facet row. Task 1 is the fallback if SA2-18 has not landed when M9a is built.
- **Prompt version:** M9a changes no prompt. The `user_stated_self` kind and its capture guard ride the combined v5 bump (commit `ae89380d18` on `memory/m9-prompt-hunk`); M9a needs only the organisation kinds, which exist today.
- **Postgres only.** One Alembic revision with a `migrations/shipped/<revision>` marker, numbered by `scripts/dev/renumber_migration.py` at build time (never hard-code a number). No `src/db.py` step, no DuckDB sibling.
- **No comments in code; tests only under the named exceptions.** The PR description names each test's exception. Copy is not tested.
- **Workload tagging:** unchanged — the organisation signal pass runs as today under `workload="corporate_memory"`; the router makes no LLM call.
- **No new environment variable or setting** beyond the one switch.
- **CHANGELOG:** one `changelog.d/` fragment. **User guide:** the `app/user_docs/` page for agents' notes in the same PR.
- **PR body:** `Refs #3258`, `Refs #3113`, `Refs TEAG-293`.
- **Paid runs are gated** on Jordan Burger's approval and a working bench key. This plan has none.

## Review Focus

1. **A promoted lesson disappears from review.** `suggest_note` on an agent note writes an `explicit_capture` signal that now carries `agent_id`; if any organisation read filtered on `agent_id IS NULL`, the promotion would vanish. Pinned in Task 2's test (a promoted signal is claimed by `claim_direct`).
2. **The default agent is treated as named.** A web chat on the person's default agent must stay in the organisation loop. Pinned in Task 3's test.
3. **A caller's identity reaches the owner.** The router's note must carry the owner as writer and no session id. Pinned in Task 3's test (`written_by_user_id == owner`).
4. **A re-capture of the same conversation proposes the lesson twice.** Agent signals are idempotent on `(agent_id, source, thread_id, content_hash)`, and the router skips a lesson already active, pending, archived or declined in the agent's notebook. Pinned in Tasks 2 and 3.
5. **Turning the switch on floods the agent's owner with history.** Only conversations that arrived in the last 14 days route, as for M9. Pinned in Task 3's test (an old arrival writes nothing).

---

### Task 1: The record keeps the conversation's agent (fallback for SA2-18)

If SA2-18 has landed (`grep -n "agent_id" src/session_analysis/record.py` shows the field and `record_from_conversation` maps it), skip this task and record that in the PR description.

**Files:**
- Modify: `src/session_analysis/record.py` (`ConversationRecord` gains `agent_id: str | None = None`, after `user_id`)
- Modify: `app/worker/kinds_session_facets.py::record_from_conversation` (passes `agent_id=conv.get("agent_id")`)
- Test: `tests/test_session_facets_worker.py` (extend the existing `record_from_conversation` mapping test with one assertion)

**Interfaces:**
- Produces: `ConversationRecord.agent_id: str | None` — the chat session's `agent_id`, or `None` for an analyst upload or a legacy session.

- [ ] **Step 1: Extend the mapping test**

Find the test in `tests/test_session_facets_worker.py` that builds a conversation dict and calls `record_from_conversation` (`grep -n "record_from_conversation(" tests/test_session_facets_worker.py`). Add `"agent_id": "agent_7"` to its conversation dict and assert:

```python
    assert record.agent_id == "agent_7"
```

- [ ] **Step 2: Run it to verify it fails**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/test_session_facets_worker.py -q -k record_from_conversation`
Expected: FAIL with `AttributeError: 'ConversationRecord' object has no attribute 'agent_id'`. If it passes, the session-analysis side already landed the field: skip to Step 5.

- [ ] **Step 3: Implement**

`src/session_analysis/record.py`, in `ConversationRecord` after `user_id: str | None = None`:

```python
    agent_id: str | None = None
```

`app/worker/kinds_session_facets.py::record_from_conversation`, in the `ConversationRecord(...)` call beside `user_id=...`:

```python
        agent_id=conv.get("agent_id"),
```

The analyst driver (`services/session_processors/facets.py::record_from_turns`) is unchanged: an upload has no agent.

- [ ] **Step 4: Run it to verify it passes**

Run: `.venv/bin/pytest tests/test_session_facets_worker.py tests/session_analysis/ -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/session_analysis/record.py app/worker/kinds_session_facets.py tests/test_session_facets_worker.py
git commit -m "feat(session-analysis): a conversation record keeps its agent"
```

### Task 2: Store: agent signals, agent declines, and organisation reads that never see them

**Files:**
- Create: the Alembic revision `migrations/versions/<NNNN>_memory_signals_agent.py` and its empty marker `migrations/shipped/<NNNN>_memory_signals_agent`; `migrations/HEAD`
- Modify: `src/models/memory_signals.py` (column and two partial indexes), `src/models/improvement_proposals.py` (`ImprovementProposalEvidence.agent_id`)
- Modify: `src/repositories/memory_signals_pg.py` (origins, organisation-read exclusion, agent methods, `record_direct`, `suggest_note`)
- Modify: `src/repositories/improvement_proposals_pg.py:69-80` (`_EVIDENCE_FIELDS` gains `agent_id`), `src/corporate_memory/improvement_agent.py:68-80` (`_evidence` copies `agent_id`)
- Modify: `app/api/memory_review.py:48-60` (`MemoryEvidenceOut.agent_id: str | None = None`); regenerate `tests/snapshots/openapi.json` and `web/src/api/schema.d.ts`
- Test: `tests/db_pg/test_memory_signals_pg.py` (one new test)

**Interfaces:**
- Produces, on `MemorySignalsPgRepository`:
  - `ORIGIN_AGENT_CAPTURE = "agent_capture"`, `ORIGIN_AGENT_DECLINE = "agent_decline"`, and `ROUTED_ORIGINS = frozenset({ORIGIN_PERSONAL_CAPTURE, ORIGIN_PERSONAL_DECLINE, ORIGIN_AGENT_CAPTURE, ORIGIN_AGENT_DECLINE})`
  - `record_agent_signals(*, source: str, thread_id: str, conversation_end: datetime | None, prompt_version: int, rows: list[dict]) -> int` — idempotent on `(agent_id, source, thread_id, content_hash)` where `origin = 'agent_capture'`; returns how many were new
  - `replace_for_conversation(..., agent_rows: Sequence[dict] = ())` — stores `agent_rows` under `origin='agent_capture'` in the same transaction as the organisation set, with the same idempotency as `record_agent_signals`
  - `unconsumed_agent_signals(*, agent_id: str, since: datetime, limit: int = 50) -> list[dict]`
  - `agents_with_unconsumed_signals(*, since: datetime) -> list[str]`
  - `mark_agent_routed(signal_id: str, *, note_id: str | None) -> None`
  - `record_agent_decline(*, agent_id: str, content_hash: str) -> None` (idempotent), `agent_declined(*, agent_id: str, content_hash: str) -> bool`
  - `agent_routing_lock(agent_id: str) -> ContextManager[None]`
  - `record_direct(..., agent_id: str | None = None)`; `suggest_note(...)` writes the note's `agent_memories.agent_id` on the signal it creates
- Every organisation read that admits non-session origins (`list_signals(include_direct=True)`, `counts_by_kind(include_direct=True)`, `claim_direct`, `volume_since`) excludes `ROUTED_ORIGINS`, beside M9's `owner_user_id IS NULL` conditions, which stay.
  - `delete_stale_agent_signals(*, before: datetime) -> int` and `delete_agent_signal_for_note(note_id: str) -> int`; `mark_agent_routed(..., note_id=None)` deletes the signal instead of marking it (as M9's personal ones do, so a dropped lesson's text never lingers).

- [ ] **Step 1: Write the failing test** (exception 2: a security property)

Append to `tests/db_pg/test_memory_signals_pg.py`:

```python
def test_agent_signals_and_declines_are_invisible_to_the_organisation_but_a_promoted_one_is_not(
    pg_engine, monkeypatch
):
    repo = _make_repo(pg_engine, monkeypatch)
    lesson = {**_row(1, "definition of churn"), "agent_id": "agent_7", "content_hash": "h-churn"}
    assert _replace(repo, [_row(0, "active customer")], version=4) is True
    assert (
        repo.record_agent_signals(source="chat", thread_id="c1", conversation_end=T0, prompt_version=4, rows=[lesson])
        == 1
    )
    assert (
        repo.record_agent_signals(source="chat", thread_id="c1", conversation_end=T0, prompt_version=4, rows=[lesson])
        == 0
    )
    repo.record_agent_decline(agent_id="agent_7", content_hash="h-other")
    repo.record_agent_decline(agent_id="agent_7", content_hash="h-other")

    assert {r["subject"] for r in repo.list_signals(limit=10, prompt_version=4, include_direct=True)} == {
        "active customer"
    }
    assert repo.counts_by_kind(prompt_version=4, include_direct=True) == {"user_taught": 1}
    assert repo.claim_direct(limit=10, lease_seconds=60, max_attempts=3) == []
    assert [
        r["subject"] for r in repo.unconsumed_agent_signals(agent_id="agent_7", since=T0 - timedelta(days=1))
    ] == ["definition of churn"]
    assert repo.agent_declined(agent_id="agent_7", content_hash="h-other") is True
    assert repo.agent_declined(agent_id="agent_8", content_hash="h-other") is False

    promoted = repo.record_direct(
        origin="explicit_capture",
        source="chat",
        thread_id="note:n1",
        user_id="owner",
        subject="definition of churn",
        statement="Churn counts accounts with no order in 90 days.",
        pii_findings=[],
        confirmed_by_user=True,
        capture_id="n1",
        agent_id="agent_7",
    )
    claimed = repo.claim_direct(limit=10, lease_seconds=60, max_attempts=3)
    assert [row["id"] for row in claimed] == [promoted["id"]] and claimed[0]["agent_id"] == "agent_7"
```

Check `record_direct`'s keyword list (`grep -n "def record_direct" -A20 src/repositories/memory_signals_pg.py`) and pass the arguments its existing callers pass for the ones this call omits. `T0`, `_row`, `_replace` and `timedelta` are already defined or imported by the file.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_memory_signals_pg.py -q -m pg -k agent_signals`
Expected: FAIL with `AttributeError: 'MemorySignalsPgRepository' object has no attribute 'record_agent_signals'`.

- [ ] **Step 3: The model and the migration**

`src/models/memory_signals.py`, on `MemorySignal` after `owner_user_id`:

```python
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
```

and in `__table_args__`:

```python
        Index(
            "uq_memory_signals_agent_capture",
            "agent_id",
            "source",
            "thread_id",
            "content_hash",
            unique=True,
            postgresql_where=text("origin = 'agent_capture'"),
        ),
        Index(
            "uq_memory_signals_agent_decline",
            "agent_id",
            "content_hash",
            unique=True,
            postgresql_where=text("origin = 'agent_decline'"),
        ),
        Index("idx_memory_signals_agent", "agent_id", postgresql_where=text("agent_id IS NOT NULL")),
```

`src/models/improvement_proposals.py`, on `ImprovementProposalEvidence` after `approved_upstream`:

```python
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
```

Write the revision in the header style of the newest file in `migrations/versions/`, named `<NNNN>_memory_signals_agent`, then run `scripts/dev/renumber_migration.py` so it takes the next free number on `main`'s head:

```python
def upgrade() -> None:
    op.add_column("memory_signals", sa.Column("agent_id", sa.String(), nullable=True))
    op.create_index(
        "uq_memory_signals_agent_capture",
        "memory_signals",
        ["agent_id", "source", "thread_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("origin = 'agent_capture'"),
    )
    op.create_index(
        "uq_memory_signals_agent_decline",
        "memory_signals",
        ["agent_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("origin = 'agent_decline'"),
    )
    op.create_index(
        "idx_memory_signals_agent", "memory_signals", ["agent_id"], postgresql_where=sa.text("agent_id IS NOT NULL")
    )
    op.add_column("improvement_proposal_evidence", sa.Column("agent_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("improvement_proposal_evidence", "agent_id")
    op.drop_index("idx_memory_signals_agent", table_name="memory_signals")
    op.drop_index("uq_memory_signals_agent_decline", table_name="memory_signals")
    op.drop_index("uq_memory_signals_agent_capture", table_name="memory_signals")
    op.drop_column("memory_signals", "agent_id")
```

Create the empty marker `migrations/shipped/<revision>`. The tool checks there is a single head.

- [ ] **Step 4: The repository**

In `src/repositories/memory_signals_pg.py`, beside M9's origin constants:

```python
ORIGIN_AGENT_CAPTURE = "agent_capture"
ORIGIN_AGENT_DECLINE = "agent_decline"
ROUTED_ORIGINS = frozenset(
    {ORIGIN_PERSONAL_CAPTURE, ORIGIN_PERSONAL_DECLINE, ORIGIN_AGENT_CAPTURE, ORIGIN_AGENT_DECLINE}
)
```

Add `ORIGIN_AGENT_CAPTURE: (("agent_id", "source", "thread_id", "content_hash"), "origin = 'agent_capture'")` and `ORIGIN_AGENT_DECLINE: (("agent_id", "content_hash"), "origin = 'agent_decline'")` to `_CONFLICT_KEYS`.

Give `replace_for_conversation` a keyword `agent_rows: Sequence[dict[str, Any]] = ()` after `rows`, and store them inside its existing `with self._engine.begin() as conn:` block, after the loop that inserts the organisation `rows` and before the block ends:

```python
            self._insert_agent_rows(
                conn,
                source=source,
                thread_id=thread_id,
                conversation_end=conversation_end,
                prompt_version=prompt_version,
                rows=agent_rows,
            )
```

The stale branch returns before it, so a stale capture stores neither set; a failure anywhere rolls both back and the capture stays pending for its retry. `Connection` comes from `sqlalchemy.engine` and `Sequence` from `collections.abc`, if the module does not import them already.

Add `table.c.origin.notin_(ROUTED_ORIGINS)` beside the `table.c.owner_user_id.is_(None)` conditions M9 added to `list_signals`, `counts_by_kind`, `claim_direct` and `volume_since`; keep both. Leave `signals_for_conversation` as it is: it reads only `origin = 'session_analysis'`, and its `owner_user_id IS NULL` and `consumed_at IS NULL` filters stay.

Add the agent methods, mirroring M9's personal ones with `agent_id` in place of `owner_user_id`:

```python
    def record_agent_signals(
        self,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime | None,
        prompt_version: int,
        rows: list[dict[str, Any]],
    ) -> int:
        with self._engine.begin() as conn:
            return self._insert_agent_rows(
                conn,
                source=source,
                thread_id=thread_id,
                conversation_end=conversation_end,
                prompt_version=prompt_version,
                rows=rows,
            )

    def _insert_agent_rows(
        self,
        conn: Connection,
        *,
        source: str,
        thread_id: str,
        conversation_end: datetime | None,
        prompt_version: int,
        rows: Sequence[dict[str, Any]],
    ) -> int:
        inserted = 0
        for row in rows:
            stmt = pg_insert(self._table).values(
                id="msig_" + secrets.token_hex(8),
                origin=ORIGIN_AGENT_CAPTURE,
                source=source,
                thread_id=thread_id,
                prompt_version=prompt_version,
                conversation_end=conversation_end,
                **row,
            )
            created = conn.execute(
                stmt.on_conflict_do_nothing(
                    index_elements=["agent_id", "source", "thread_id", "content_hash"],
                    index_where=sa.text("origin = 'agent_capture'"),
                ).returning(self._table.c.id)
            ).first()
            inserted += created is not None
        return inserted

    def agents_with_unconsumed_signals(self, *, since: datetime) -> list[str]:
        table = self._table
        stmt = (
            sa.select(table.c.agent_id)
            .where(
                table.c.origin == ORIGIN_AGENT_CAPTURE,
                table.c.consumed_at.is_(None),
                table.c.created_at >= since,
            )
            .distinct()
            .order_by(table.c.agent_id)
        )
        with self._engine.connect() as conn:
            return [str(agent_id) for agent_id in conn.execute(stmt).scalars()]

    def unconsumed_agent_signals(self, *, agent_id: str, since: datetime, limit: int = 50) -> list[dict[str, Any]]:
        table = self._table
        stmt = (
            sa.select(table)
            .where(
                table.c.origin == ORIGIN_AGENT_CAPTURE,
                table.c.agent_id == agent_id,
                table.c.consumed_at.is_(None),
                table.c.created_at >= since,
            )
            .order_by(table.c.created_at, table.c.id)
            .limit(limit)
        )
        with self._engine.connect() as conn:
            return [_decode(dict(r._mapping)) for r in conn.execute(stmt)]

    def mark_agent_routed(self, signal_id: str, *, note_id: str | None) -> None:
        table = self._table
        mine = sa.and_(table.c.id == signal_id, table.c.origin == ORIGIN_AGENT_CAPTURE)
        with self._engine.begin() as conn:
            if note_id is None:
                conn.execute(sa.delete(table).where(mine))
            else:
                conn.execute(sa.update(table).where(mine).values(consumed_at=sa.func.now(), capture_id=note_id))

    def delete_stale_agent_signals(self, *, before: datetime) -> int:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(table).where(
                    table.c.origin == ORIGIN_AGENT_CAPTURE, table.c.consumed_at.is_(None), table.c.created_at < before
                )
            )
        return int(result.rowcount or 0)

    def delete_agent_signal_for_note(self, note_id: str) -> int:
        table = self._table
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.delete(table).where(table.c.origin == ORIGIN_AGENT_CAPTURE, table.c.capture_id == note_id)
            )
        return int(result.rowcount or 0)

    def record_agent_decline(self, *, agent_id: str, content_hash: str) -> None:
        stmt = pg_insert(self._table).values(
            id="msig_" + secrets.token_hex(8),
            origin=ORIGIN_AGENT_DECLINE,
            source="agent",
            thread_id="decline",
            signal_ordinal=0,
            prompt_version=DIRECT_PROMPT_VERSION,
            signal_kind=EXPLICIT_SIGNAL_KIND,
            subject="",
            statement="",
            evidence_quote="",
            evidence_turn_ids=[],
            entities=[],
            pii_findings=[],
            agent_id=agent_id,
            content_hash=content_hash,
        )
        with self._engine.begin() as conn:
            conn.execute(
                stmt.on_conflict_do_nothing(
                    index_elements=["agent_id", "content_hash"],
                    index_where=sa.text("origin = 'agent_decline'"),
                )
            )

    def agent_declined(self, *, agent_id: str, content_hash: str) -> bool:
        table = self._table
        stmt = sa.select(sa.literal(1)).where(
            table.c.origin == ORIGIN_AGENT_DECLINE,
            table.c.agent_id == agent_id,
            table.c.content_hash == content_hash,
        )
        with self._engine.connect() as conn:
            return conn.execute(stmt).first() is not None

    @contextmanager
    def agent_routing_lock(self, agent_id: str) -> Iterator[None]:
        key = sa.func.hashtext(f"agent-routing:{agent_id}")
        with self._engine.connect() as conn:
            conn.execute(sa.select(sa.func.pg_advisory_lock(key)))
            try:
                yield
            finally:
                conn.execute(sa.select(sa.func.pg_advisory_unlock(key)))
```

`record_direct`: add the keyword `agent_id: str | None = None` and pass it into `_direct_values`. `suggest_note`: add `agent_id` to its `SELECT` (`SELECT id, owner_user_id, agent_id, source_session_id, source_turn_id FROM agent_memories ...`) and `agent_id=note.agent_id` to its `_direct_values(...)` call.

`src/repositories/improvement_proposals_pg.py:69-80`: add `"agent_id"` to `_EVIDENCE_FIELDS`. `src/corporate_memory/improvement_agent.py::_evidence`: add `"agent_id": signal.get("agent_id"),`. `app/api/memory_review.py::MemoryEvidenceOut`: add `agent_id: str | None = None` after `withdrawn_at`; check how the evidence rows are turned into the model (`grep -n "MemoryEvidenceOut" app/api/memory_review.py`) and pass `agent_id=row.get("agent_id")` if the model is built field by field. Then `make update-openapi-snapshot` and `pnpm --dir web check`.

- [ ] **Step 5: Run the store tests**

Run: `.venv/bin/pytest tests/db_pg/test_memory_signals_pg.py tests/db_pg/test_memory_signals_direct_pg.py tests/db_pg/test_memory_signal_consumption_pg.py tests/db_pg/test_memory_signals_api_pg.py tests/test_alembic_revision_ratchet.py tests/db_pg/test_personal_capture_pg.py -q`
Expected: PASS. Run `tests/db_pg/test_alembic_roundtrip.py` and `tests/db_pg/test_schema_parity.py` by path (slow; the PG lane).

- [ ] **Step 6: Commit**

```bash
git add migrations/ src/models/ src/repositories/memory_signals_pg.py src/repositories/improvement_proposals_pg.py src/corporate_memory/improvement_agent.py app/api/memory_review.py tests/ web/src/api/schema.d.ts
git commit -m "feat(memory): agent signals and declines in memory_signals, hidden from the organisation; promotions keep their agent"
```

### Task 3: The agent router and the switch

**Files:**
- Create: `src/corporate_memory/agent_capture.py`
- Modify: `app/switches.py` (`agent_memory_capture`, after `personal_memory_capture`), `app/api/admin.py` (the `features` field), `app/api/server_config_layout.py` (its layout entry), `docs/feature-flags.md` (one row)
- Modify: `app/api/agents_admin.py::_record_personal_decline` (also records an agent decline when a named agent's note is deleted)
- Modify: `src/audit_events.py` (`memory.agent_capture`)
- Test: `tests/db_pg/test_agent_capture_pg.py` (new; one test)

**Interfaces:**
- Consumes: Task 2's repository methods; `write_memory`, `MemoryWriteRefused`, `current_memory_config` (`app/api/agent_memory.py`); `agents_repo().get_by_id`; `agent_memories_repo().list_active / list_for_agent / set_shared`; M9's `content_hash`, `NEAR_DUPLICATE_SCORE`, `TEMPORARY_REFUSALS`, `PERSONAL_LOOKBACK_DAYS` (`src/corporate_memory/personal_capture.py`); `lexical_score`; `normalise_statement`; `select_items`, `audience_for` (`src/corporate_memory/delivery.py`); `users_repo().get_by_id`.
- Produces:
  - `agent_capture_on() -> bool`
  - `capturing_agent(record: ConversationRecord, *, arrived_at: datetime | None) -> dict | None` — the named agent whose conversation this is, when its lessons stay with it
  - `route_agent(agent_id: str) -> dict[str, int]` — counts `written`, `duplicate`, `declined`, `refused`, `deferred`
  - `route_pending_agents() -> dict[str, int]` — routes every agent with unconsumed signals inside the lookback window and sums the counts; never raises

- [ ] **Step 1: Write the failing test** (basic coverage of a new feature: the main case, the refusals and the boundary)

`tests/db_pg/test_agent_capture_pg.py`. The fixture copies `world` from `tests/db_pg/test_personal_capture_pg.py` (do not import across test modules) and adds a named agent:

```python
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.db_pg._schema_replay import migrate_to_head

pytestmark = pytest.mark.pg

REPO_ROOT = Path(__file__).resolve().parents[2]
END = datetime.now(UTC)


@pytest.fixture
def world(pg_engine, monkeypatch, tmp_path):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    from src.repositories import agents_repo, users_repo

    users_repo().create(id="owner", email="owner@example.com", name="Owner")
    users_repo().create(id="caller", email="caller@example.com", name="Caller")
    default = agents_repo().get_or_create_default("owner")
    named = agents_repo().create(id="agent_named", owner_user_id="owner", name="Pricing analyst", slug="pricing-analyst")
    return {"default": default, "named": named}


def _store(agent_id, thread, *statements):
    from src.corporate_memory.personal_capture import content_hash
    from src.repositories import memory_signals_repo

    rows = [
        {
            "signal_ordinal": ordinal,
            "user_id": "caller",
            "agent_id": agent_id,
            "signal_kind": "user_taught",
            "subject": "s",
            "statement": text,
            "evidence_quote": "the caller said it",
            "evidence_turn_ids": [0],
            "audience_hint": "org-wide",
            "entities": [],
            "pii_findings": [],
            "model": "m",
            "content_hash": content_hash(text),
        }
        for ordinal, text in enumerate(statements)
    ]
    memory_signals_repo().record_agent_signals(
        source="chat", thread_id=thread, conversation_end=END, prompt_version=4, rows=rows
    )


def _record(agent_id, end=END):
    from src.session_analysis.record import ConversationRecord

    return ConversationRecord(
        source="chat",
        thread_id="t9",
        conversation_start=end,
        conversation_end=end,
        transcript="",
        messages=(),
        turn_count=1,
        message_count=2,
        tool_call_count=0,
        tool_names=(),
        tool_error_count=0,
        last_run_status=None,
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=0,
        total_cost=None,
        primary_model=None,
        user_id="caller",
        agent_id=agent_id,
    )


def test_an_agents_lessons_wait_in_its_notebook_shared_and_never_name_the_caller(world, monkeypatch):
    import src.corporate_memory.agent_capture as agent_capture
    from app.api.agents_admin import _record_personal_decline
    from src.corporate_memory.agent_capture import capturing_agent, route_agent
    from src.repositories import agent_memories_repo, agents_repo

    named = world["named"]
    _store(named["id"], "t1", "Churn counts accounts with no order in 90 days.", "Revenue excludes test orders.")
    assert route_agent(named["id"]) == {"written": 2, "duplicate": 0, "declined": 0, "refused": 0, "deferred": 0}
    notes = [agent_memories_repo().get(n["id"]) for n in agent_memories_repo().list_for_agent(named["id"], status="pending")]
    assert {note["written_by_user_id"] for note in notes} == {"owner"}
    assert all(note["shared_at"] is not None and note["source_session_id"] is None for note in notes)
    assert all(END.date().isoformat() in note["reason"] for note in notes)

    _store(named["id"], "t1", "Churn counts accounts with no order in 90 days.")
    _store(named["id"], "t2", "churn counts accounts with NO order in 90 days.")
    assert route_agent(named["id"])["duplicate"] == 1

    dismissed = next(note for note in notes if "Revenue" in note["content"])
    agent_memories_repo().delete(dismissed["id"])
    _record_personal_decline(named["id"], dismissed)
    _store(named["id"], "t3", dismissed["content"])
    assert route_agent(named["id"])["declined"] == 1

    agents_repo().update(named["id"], memory_write_mode="off")
    _store(named["id"], "t4", "Margin is revenue minus cost of goods.")
    assert route_agent(named["id"])["refused"] == 1

    monkeypatch.setattr(agent_capture, "agent_capture_on", lambda: True)
    monkeypatch.setattr(agent_capture, "_shared_or_memory_off", lambda thread_id: False)
    assert capturing_agent(_record(named["id"]), arrived_at=END) is None
    agents_repo().update(named["id"], memory_write_mode="propose")
    assert capturing_agent(_record(named["id"]), arrived_at=END)["id"] == named["id"]
    assert capturing_agent(_record(world["default"]["id"]), arrived_at=END) is None
    assert capturing_agent(_record(None), arrived_at=END) is None
    assert capturing_agent(_record(named["id"]), arrived_at=END - timedelta(days=15)) is None
```

Check `agents_repo().create`'s signature (`grep -n "def create" -A15 src/repositories/agents_pg.py`) and adapt the fixture's call to its required arguments.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_agent_capture_pg.py -q -m pg`
Expected: FAIL with `ModuleNotFoundError: No module named 'src.corporate_memory.agent_capture'`.

- [ ] **Step 3: The switch**

`app/switches.py`, after the `personal_memory_capture` entry:

```python
    Switch(
        name="agent_memory_capture",
        config_keys=("features", "agent_memory_capture"),
        env_var="",
        kind="bool",
        default=False,
        effect="live",
        category="product",
        editable=True,
        description=(
            "Lessons session analysis finds in a named agent's conversations stay with that agent: each waits "
            "in the agent's notes for its owner to approve, and reaches the organisation only when the owner "
            "suggests it for everyone. Requires corporate memory and agent profiles, and a Postgres-backed "
            "instance. Off: lessons from named agents enter the organisation's review as today."
        ),
    ),
```

`app/api/admin.py`, in the `features` field block after `personal_memory_capture`:

```python
        "agent_memory_capture": {
            "kind": "bool",
            "default": _flag_default("features", "agent_memory_capture", False),
            "hint": (
                "Lessons from a named agent's conversations wait in that agent's notes for its "
                "owner, instead of entering the organisation's review. OFF by default. "
                "Requires corporate memory and agent profiles."
            ),
        },
```

`app/api/server_config_layout.py`, an entry after `features.personal_memory_capture` (`tests/test_server_config_layout.py` fails without it):

```python
    "features.agent_memory_capture": {
        "label": "Keep each agent's lessons with the agent",
        "area": "chat",
        "group": "Chat",
        "tier": "advanced",
        "help": "Lessons from a named agent's conversations wait in that agent's notes for its owner instead of entering the organisation's review. Needs corporate memory and agent profiles.",
        "control": "toggle",
    },
```

`docs/feature-flags.md`, a row after `personal_memory_capture`:

```markdown
| `agent_memory_capture` | `features.agent_memory_capture` | — (no environment override; the overlay and `instance.yaml` are its only sources) | `false` | yes | Lessons session analysis finds in a named agent's conversation (web chat, the agent API, schedules, delegated runs) wait in that agent's notes for its owner, shared to every caller once approved; the owner's **Suggest for everyone** hands one to the organisation's review. The default agent's and uploaded sessions are unaffected. Requires `corporate_memory_v2` and `agent_profiles`, and a Postgres-backed instance. Off: named agents' lessons enter the organisation's review, as before. See `docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md` §5.5. |
```

`src/audit_events.py`, after `memory.personal_capture`:

```python
    "memory.agent_capture": AuditEvent(
        "memory.agent_capture",
        "mutation",
        "Session analysis wrote a lesson it captured from a named agent's conversation into that agent's notes.",
    ),
```

Check the switch name for agent profiles (`grep -n 'name="agent_profiles' app/switches.py`); if agent profiles are gated by `require_agent_profiles_enabled` rather than a switch, use the helper that function calls.

- [ ] **Step 4: The router module**

`src/corporate_memory/agent_capture.py`:

```python
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from app.switches import switch_value
from src.audit_helpers import log_safe
from src.corporate_memory.personal_capture import (
    NEAR_DUPLICATE_SCORE,
    PERSONAL_LOOKBACK_DAYS,
    TEMPORARY_REFUSALS,
    content_hash,
)
from src.corporate_memory.retrieval import lexical_score
from src.repositories import agent_memories_repo, agents_repo, chat_session_repo, memory_signals_repo, users_repo
from src.repositories.improvement_proposals_pg import normalise_statement
from src.session_analysis.record import ConversationRecord

logger = logging.getLogger(__name__)


def agent_capture_on() -> bool:
    from app.instance_config import get_memory_config

    return (
        bool(switch_value("agent_memory_capture"))
        and bool(switch_value("agent_profiles"))
        and get_memory_config() is not None
    )


def _lookback_start() -> datetime:
    return datetime.now(UTC) - timedelta(days=PERSONAL_LOOKBACK_DAYS)


def _shared_or_memory_off(thread_id: str) -> bool:
    session = chat_session_repo().get_session(thread_id)
    return session is None or bool(session.memory_off) or bool(session.is_co_session)


def capturing_agent(record: ConversationRecord, *, arrived_at: datetime | None) -> dict | None:
    if record.source != "chat" or not record.agent_id or arrived_at is None or not agent_capture_on():
        return None
    if arrived_at < _lookback_start():
        return None
    agent = agents_repo().get_by_id(record.agent_id)
    if not agent or agent.get("is_default") or (agent.get("memory_write_mode") or "propose") == "off":
        return None
    return None if _shared_or_memory_off(record.thread_id) else agent


def _known(statement: str, agent: dict) -> bool:
    from src.corporate_memory.delivery import audience_for, select_items

    repo = agent_memories_repo()
    notes = (
        repo.list_active(agent["id"])
        + repo.list_for_agent(agent["id"], status="pending")
        + repo.list_for_agent(agent["id"], status="archived")
    )
    texts = [str(note.get("content") or "") for note in notes]
    owner = users_repo().get_by_id(str(agent["owner_user_id"]))
    if owner:
        texts += [str(item.get("statement") or "") for item in select_items(audience_for(owner))]
    wanted = normalise_statement(statement)
    return any(
        normalise_statement(text) == wanted or lexical_score(statement, text) >= NEAR_DUPLICATE_SCORE for text in texts
    )


def route_agent(agent_id: str) -> dict[str, int]:
    from app.api.agent_memory import current_memory_config

    counts = {"written": 0, "duplicate": 0, "declined": 0, "refused": 0, "deferred": 0}
    signals = memory_signals_repo()
    agent = agents_repo().get_by_id(agent_id)
    if not agent:
        return counts
    signals.delete_stale_agent_signals(before=_lookback_start())
    with signals.agent_routing_lock(agent_id):
        cfg = current_memory_config()
        while True:
            pending = signals.unconsumed_agent_signals(agent_id=agent_id, since=_lookback_start())
            if not pending:
                return counts
            if _route_batch(signals, pending, agent, cfg, counts):
                return counts


def route_pending_agents() -> dict[str, int]:
    totals = {"written": 0, "duplicate": 0, "declined": 0, "refused": 0, "deferred": 0}
    if not agent_capture_on():
        return totals
    try:
        agent_ids = memory_signals_repo().agents_with_unconsumed_signals(since=_lookback_start())
    except Exception:
        logger.exception("agent-capture: listing agents with pending lessons failed")
        return totals
    for agent_id in agent_ids:
        try:
            counts = route_agent(agent_id)
        except Exception:
            logger.exception("agent-capture: routing failed for %s; the next improvement run retries", agent_id)
            continue
        for key, value in counts.items():
            totals[key] += value
    return totals


def _route_batch(signals, pending, agent, cfg, counts) -> bool:
    from app.api.agent_memory import MemoryWriteRefused, write_memory

    owner = str(agent["owner_user_id"])
    for row in pending:
        statement = str(row.get("statement") or "")
        if _known(statement, agent):
            counts["duplicate"] += 1
            signals.mark_agent_routed(row["id"], note_id=None)
            continue
        if signals.agent_declined(agent_id=agent["id"], content_hash=content_hash(statement)):
            counts["declined"] += 1
            signals.mark_agent_routed(row["id"], note_id=None)
            continue
        when = (row.get("conversation_end") or row["created_at"]).date().isoformat()
        try:
            note = write_memory(
                user_id=owner,
                agent=agent,
                session=None,
                session_id=None,
                content=statement,
                cfg=cfg,
                origin="observed",
                reason=f"From a conversation with this agent on {when}",
                always_pending=True,
            )
        except MemoryWriteRefused as refusal:
            if refusal.code in TEMPORARY_REFUSALS:
                counts["deferred"] += 1
                logger.info("agent-capture: %s, deferring the rest for %s", refusal.code, agent["id"])
                return True
            counts["refused"] += 1
            signals.mark_agent_routed(row["id"], note_id=None)
            continue
        agent_memories_repo().set_shared(note["id"], True)
        counts["written"] += 1
        signals.mark_agent_routed(row["id"], note_id=note["id"])
        log_safe(
            user_id=owner,
            action="memory.agent_capture",
            resource=note["id"],
            params={"signal_id": row["id"], "note_id": note["id"], "agent_id": agent["id"], "status": note.get("status")},
            result="ok",
        )
    return False
```

Why these choices (they go in the PR description, not in code):
- `session_id=None`: the note never names the caller's conversation, so neither the owner's notes list nor a later `suggest_note` thread points at a session the owner cannot open, and `write_memory` cannot stamp an unrelated open turn on it (a deferred finding of M9's review). `suggest_note` then uses `note:<id>` as the signal's thread.
- `_known` checks organisation items through the owner's own audience, because the router runs as no particular caller: a lesson the owner's organisation already receives is not proposed again.
- `_shared_or_memory_off` treats a missing session as shared, and checks `is_co_session` explicitly: a co-session row carries no agent, but the manager can still resolve one for it, so the check does not rely on that.

- [ ] **Step 5: Record a decline when an agent's note is deleted**

`app/api/agents_admin.py::_record_personal_decline` returns early unless the agent is the default. Change it to record a decline for either kind, and never fail the delete:

```python
def _record_personal_decline(agent_id: str, note: dict) -> None:
    from src.corporate_memory.personal_capture import content_hash

    agent = agents_repo().get_by_id(agent_id)
    if not agent:
        return
    digest = content_hash(str(note.get("content") or ""))
    try:
        if agent.get("is_default"):
            memory_signals_repo().record_personal_decline(owner_user_id=str(agent["owner_user_id"]), content_hash=digest)
        else:
            memory_signals_repo().record_agent_decline(agent_id=agent_id, content_hash=digest)
            memory_signals_repo().delete_agent_signal_for_note(str(note.get("id") or ""))
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("agent memory: decline not recorded for %s", agent_id)
```

The broad `except` also closes another deferred M9 review finding: a decline write that fails no longer turns a completed delete into a 500.

- [ ] **Step 6: Run the router tests and the switch guards**

Run: `.venv/bin/pytest tests/db_pg/test_agent_capture_pg.py tests/db_pg/test_personal_capture_pg.py tests/test_server_config_layout.py tests/test_switches.py tests/test_feature_flags.py tests/test_admin_configure_api.py tests/test_agent_memory_admin_api.py tests/test_audit_catalog.py -q`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add src/corporate_memory/agent_capture.py app/switches.py app/api/admin.py app/api/server_config_layout.py docs/feature-flags.md app/api/agents_admin.py src/audit_events.py tests/db_pg/test_agent_capture_pg.py
git commit -m "feat(memory): route a named agent's lessons to its notebook behind agent_memory_capture"
```

### Task 4: Wiring: capture keeps an agent's lessons with the agent

**Files:**
- Modify: `src/corporate_memory/signal_pass.py` (`MemorySignalDraft.agent_id: str | None = None`; `to_row` writes it)
- Modify: `src/corporate_memory/capture.py` (`capture_signals`)
- Modify: `src/corporate_memory/improvement_agent.py` (`run_improvement` calls `route_pending_agents`)
- Test: `tests/corporate_memory/test_capture.py` (one new test; `FakeRepo.replace_for_conversation` already records its keyword arguments, `agent_rows` among them)

**Interfaces:**
- Consumes: Task 1's `ConversationRecord.agent_id`; Task 3's `capturing_agent`, `route_agent`, `route_pending_agents`; Task 2's `replace_for_conversation(..., agent_rows=...)`.
- Produces: no new public name. `capture_signals` keeps its signature.

- [ ] **Step 1: Write the failing test** (basic coverage of the new feature's wiring)

In `tests/corporate_memory/test_capture.py`, add:

```python
def test_a_named_agents_lesson_goes_to_the_agent_and_its_open_question_to_the_organisation(memory_on, monkeypatch):
    facets_reply = dict(
        FACETS_REPLY,
        knowledge_signals=[
            {"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [2]},
            {"kind": "knowledge_missing", "subject": "who owns pricing?", "turn_ids": [2]},
        ],
    )
    routed = []
    monkeypatch.setattr(capture_mod, "personal_owner", lambda record, *, arrived_at: None)
    monkeypatch.setattr(capture_mod, "capturing_agent", lambda record, *, arrived_at: {"id": "agent_7"})
    monkeypatch.setattr(capture_mod, "route_agent", lambda agent_id: routed.append(agent_id) or {})
    extractor = Sequenced(facets_reply, SIGNAL_REPLY)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(
        _facets(extractor), extractor, model="m", arrived_at=datetime.now(UTC), repo_factory=lambda: repo
    )
    assert status is capture_mod.CaptureStatus.STORED
    assert sorted((row["signal_kind"], row["agent_id"]) for row in repo.calls[0]["rows"]) == [
        ("knowledge_missing", "agent_7"),
        ("user_corrected", "agent_7"),
    ]
    assert [(row["signal_kind"], row["agent_id"]) for row in repo.calls[0]["agent_rows"]] == [
        ("user_corrected", "agent_7")
    ]
    assert routed == ["agent_7"]

    def fail(agent_id):
        raise RuntimeError("router down")

    monkeypatch.setattr(capture_mod, "route_agent", fail)
    extractor = Sequenced(facets_reply, SIGNAL_REPLY)
    repo = FakeRepo()
    status = capture_mod.capture_memory_signals(
        _facets(extractor), extractor, model="m", arrived_at=datetime.now(UTC), repo_factory=lambda: repo
    )
    assert status is capture_mod.CaptureStatus.STORED
    assert [row["signal_kind"] for row in repo.calls[0]["agent_rows"]] == ["user_corrected"]

    monkeypatch.setattr(capture_mod, "capturing_agent", lambda record, *, arrived_at: None)
    extractor = Sequenced(facets_reply, SIGNAL_REPLY)
    repo = FakeRepo()
    capture_mod.capture_memory_signals(_facets(extractor), extractor, model="m", repo_factory=lambda: repo)
    assert sorted(row["signal_kind"] for row in repo.calls[0]["rows"]) == ["knowledge_missing", "user_corrected"]
    assert list(repo.calls[0]["agent_rows"]) == []
```

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/corporate_memory/test_capture.py -q -k named_agents`
Expected: FAIL with `AttributeError: <module 'src.corporate_memory.capture'> does not have the attribute 'capturing_agent'`.

- [ ] **Step 3: Implement**

`src/corporate_memory/signal_pass.py::MemorySignalDraft`: add `agent_id: str | None = None` after `owner_user_id`, and `"agent_id": self.agent_id,` to `to_row`.

`src/corporate_memory/capture.py`: import `capturing_agent` and `route_agent` from `src.corporate_memory.agent_capture` at module level (the test monkeypatches them on `capture_mod`), and `replace` from `dataclasses`. Resolve the agent beside the personal owner, guarded so a failing lookup never costs the organisation signals (as M9's review required for the owner lookup):

```python
def _capturing_agent_or_none(record: ConversationRecord, arrived_at: datetime | None) -> dict | None:
    try:
        return capturing_agent(record, arrived_at=arrived_at)
    except Exception:
        logger.exception("agent-capture: agent lookup failed for %s/%s", record.source, record.thread_id)
        return None
```

In `capture_signals`, after the incomplete branch, split the organisation drafts:

```python
    agent = _capturing_agent_or_none(record, arrived_at)
    organisation = [draft for draft in drafts if draft.owner_user_id is None]
    lessons: list[MemorySignalDraft] = []
    if agent is not None:
        organisation = [replace(d, agent_id=agent["id"]) for d in organisation]
        lessons = [d for d in organisation if _stays_with_agent(d)]
```

The `replace_for_conversation` call stores `organisation` as `rows` and the lessons as `agent_rows`, in one transaction, so a lesson is never lost while its conversation is marked stored:

```python
    row_model = extractor_model(extractor) or model
    stored = repo.replace_for_conversation(
        source=record.source,
        thread_id=record.thread_id,
        conversation_end=record.conversation_end,
        prompt_version=prompt_version,
        rows=[draft.to_row(record, model=row_model) for draft in organisation],
        agent_rows=[
            {**draft.to_row(record, model=row_model), "content_hash": content_hash(draft.statement)}
            for draft in lessons
        ],
    )
```

Only routing runs after it, guarded, beside M9's personal block and under the same `if stored` guard. A routing failure leaves the lessons stored and unconsumed:

```python
    if stored and agent is not None and lessons:
        try:
            logger.info("agent-capture: %s %s", agent["id"], route_agent(agent["id"]))
        except Exception:
            logger.exception("agent-capture: routing failed for %s/%s; the next improvement run routes it", record.source, record.thread_id)
```

`src/corporate_memory/improvement_agent.py::run_improvement`, after `stats = run.snapshot()`, routes whatever a failed routing left behind:

```python
    from src.corporate_memory.agent_capture import route_pending_agents

    stats["agent_lessons_routed"] = route_pending_agents()["written"]
```

The import is inside the function because `agent_capture` imports `app.api.agent_memory`, which imports the improvement modules.

with, beside `_capturing_agent_or_none`:

```python
def _stays_with_agent(draft: MemorySignalDraft) -> bool:
    return draft.signal_kind in EXCERPTABLE_KINDS and draft.audience_hint == "org-wide" and not draft.pii_findings
```

`EXCERPTABLE_KINDS` is `user_taught`, `user_corrected`, `source_gap`: exactly U17's organisation-kind lessons. `knowledge_missing` drafts stay in `organisation`.

- [ ] **Step 4: Run the capture and driver tests**

Run: `.venv/bin/pytest tests/corporate_memory/ tests/test_session_facets_worker.py tests/test_session_facets_processor.py tests/db_pg/test_memory_signals_end_to_end.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/corporate_memory/signal_pass.py src/corporate_memory/capture.py src/corporate_memory/improvement_agent.py tests/corporate_memory/test_capture.py
git commit -m "feat(memory): capture keeps a named agent's lessons with the agent"
```

### Task 5: User guide, CHANGELOG, verification

**Files:**
- Modify: the user-guide page that describes an agent's notes (`grep -rln "agent" app/user_docs/ | xargs grep -l -i "memor"`); if none describes them, add a section to `app/user_docs/chat-memory.md`
- Create: `changelog.d/agent-memory-capture.md`

- [ ] **Step 1: The guide**

```markdown
## Lessons your agents learn

When your organization has turned it on, {{ brand }} learns from conversations with the agents you own and keeps what it learns with that agent: a correction someone made, a definition someone taught it. Each lesson waits in the agent's notes for you to approve, with the date of the conversation it came from; once approved, every run of the agent uses it. Each lesson waits for you even when the agent saves on its own (Automatic), while your organization holds every automatically found note for review. You see the lesson itself, never who said it. To share a lesson with the whole organization, choose **Suggest for everyone**: it goes to your organization's review, and the agent stops keeping it as its own note. Conversations with your own default chat are not affected.
```

Use the label the agent builder gives an agent's notes (`grep -rni "memor" web/src/routes/agents* | head`).

- [ ] **Step 2: The fragment**

```markdown
### Added
- **Named agents keep their own lessons.** With the new `agent_memory_capture` switch on (it needs
  corporate memory and agent profiles), a correction or definition session analysis finds in a named
  agent's conversation waits in that agent's notes for its owner, instead of entering the organisation's
  review. The owner sees the lesson, never who said it; approving it makes every run of the agent use it,
  and **Suggest for everyone** hands it to the organisation's review, which shows the agent it came from.
```

- [ ] **Step 3: The lanes**

```bash
source .venv/bin/activate
python3 scripts/verify_syncmap.py
.venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py tests/test_user_docs.py -q
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q
```

Expected: all clean. Run the PG-lane round-trip and schema-parity tests by path.

- [ ] **Step 4: Verification without model calls**

With `corporate_memory_v2`, `session_analysis`, agent profiles and `agent_memory_capture` on locally, use `tests/corporate_memory/test_capture.py`'s `Sequenced` fake: feed a facet reply with one `user_taught` entry and an organisation-pass reply, then call `capture_signals(record, ..., arrived_at=datetime.now(UTC))` for a record whose `agent_id` is a named agent, against a local Postgres. Check:
- a pending, shared note on the named agent, written by its owner, with no session id;
- `GET /api/memory/signals` does not list the signal;
- **Suggest for everyone** on the note (`PATCH /api/v1/agents/{id}/memories/{note}` with `{"action": "suggest"}`) creates a signal the improvement agent claims, and its proposal's evidence carries the agent's id.

- [ ] **Step 5: Commit, push, open the PR**

```bash
git add app/user_docs/ changelog.d/agent-memory-capture.md
git commit -m "docs(memory): the guide describes lessons agents keep"
git push -u origin HEAD
```

The PR body carries `Refs #3258`, `Refs #3113`, `Refs TEAG-293`, names each test's exception (Task 1: an existing test extended for an intended change; Task 2: exception 2; Task 3: basic coverage of a new feature; Task 4: basic coverage of the new feature's wiring), and says the default agent and analyst sessions are unchanged. Arm the CI monitor; merging waits for Jordan Burger's OK through the memory coordinator.

## Self-review

- **Spec coverage.**
  - §5.5 which conversations (U16): Task 3 `capturing_agent` (named, chat, not memory-off, window, consent); Task 1 (the record's agent).
  - Where signals go (U17): Task 4 (lessons diverted, open questions kept); Task 2 (own origin, organisation reads exclude it); Task 3 (router, pending, shared).
  - What the owner sees (U18): Task 3 (owner as writer, no session id).
  - Promotion (U19): Task 2 (`suggest_note` and `record_direct` carry `agent_id`; evidence copies it; the review API exposes it).
  - Consent and switch (§18 Q13): Task 3 Step 3 and `capturing_agent`'s `memory_write_mode` check.
  - Delivery: unchanged by design; approved shared notes reach every run through today's notebook delivery.
- **Not in M9a:** the review page showing the agent's name (the API carries `agent_id`; the page uses it in M14); M13's linked promotion, which keeps the source note; agent-scoped open questions (§18 Q14); the channel scope (#4465 R3, M10 if ruled).
- **Type consistency.** `replace_for_conversation(..., agent_rows=...)` and `agents_with_unconsumed_signals` are defined in Task 2 and used in Task 4 and Task 3; `route_pending_agents` is defined in Task 3 and used in Task 4. `record_agent_signals`, `unconsumed_agent_signals`, `mark_agent_routed`, `record_agent_decline`, `agent_declined`, `agent_routing_lock` are defined in Task 2 and used under those names in Task 3; `capturing_agent` and `route_agent` are defined in Task 3 and used in Task 4; `MemorySignalDraft.agent_id` and `ConversationRecord.agent_id` are used as defined.
- **Review Focus.** Line 1 is pinned in Task 2's test (a promoted signal is claimed); line 2 in Task 3's test (the default agent returns `None`); line 3 in Task 3's test (`written_by_user_id == owner`, no session id); line 4 in Tasks 2 and 3 (idempotent insert, duplicate count); line 5 in Task 3's test (a 15-day-old arrival returns `None`).
