# M13 Moving between scopes: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** plan, 2026-10-21. Rulings Q1–Q5 decided the same day (below). PR 1 is built on `fix/memory-auto-never-widens`. Migrations go one at a time: PR 2 and PR 3 name their revision to the coordinator before they queue. Every PR body carries `Refs TEAG-293`, `Refs #3258` and `Refs #3113`.

**Goal:** Knowledge leaves a person's or an agent's scope only through one guarded door. A person, or an agent's owner, can turn an active Memory Note into a generalised statement for the organisation, which then goes through review, while keeping their note. Sharing a note with every caller of an agent, and taking it back, become guarded scope changes within that agent. Nothing narrower than the whole organisation is widened to it without a person's review.

**Architecture:** One module, `src/corporate_memory/scope_moves.py`, is the only code that changes where a note lives or sends it out of its scope. It holds the refusals and issues a `ScopeMovePermit` only once they pass. The repository methods that change scope or record a promotion require that permit, so no caller can skip the checks. `write_memory` calls the same refusal function for new writes. A promotion is a new `explicit_capture` signal holding only the person's generalised statement. It goes through the M5a pipeline, and a private `memory_item_links` row ties it to the note. A separate fix stops the organisation's auto-apply policy from widening a group's item.

**Tech stack:** Python 3.13, FastAPI, Postgres app-state (Alembic), the scoped `memory_items` store with `MemoryReader`, React (`web/`).

**Spec:** [`docs/superpowers/specs/2026-10-12-unified-memory-scopes-design.md`](../specs/2026-10-12-unified-memory-scopes-design.md) §4.1, §5.5, §6, §7, §8.4, §9, §14 (M13), decisions U11, U15, U18, U19. [`docs/superpowers/specs/2026-10-20-scout-in-agnes-design.md`](../specs/2026-10-20-scout-in-agnes-design.md) §11–§12 (repository-derived and private-sourced notes). This plan replaces the outline [`2026-10-14-unified-memory-m13-moving-between-scopes.md`](2026-10-14-unified-memory-m13-moving-between-scopes.md). The outline's rulings R1–R19 stand unless this plan names a change.

## In plain words

There are three ways knowledge could leave the place it was written. M13 guards all three.

1. **A person's note becomes organisation knowledge.** Example: Petra's note says "Jana sends me the churn report every Monday". She clicks **Suggest for everyone**. Agnes drafts "The churn report is sent every Monday"; Petra edits it and submits. Only that sentence goes to the reviewers, never her note, and her note stays as it is. Her note then shows "Under review", and later "Shared with your organization" or nothing. She can withdraw the suggestion while it waits.
2. **An agent's note is shared with every caller.** Example: the owner of the "Deal Desk" agent shares a note written in their own conversation, so every caller of Deal Desk receives it. This is a scope change inside the one agent, and the owner can take it back. A note in a person's own scope can never be shared this way: today the default agent's Share button silently does nothing on it, and from M13 it answers `409 memory_not_shareable`.
3. **A group's item becomes everyone's.** Example: a reviewed item "Discounts above 10% need the CFO" is kept for the Sales group. Today, under the `auto` approval policy, an automatic update to that item can apply to the whole organisation with nobody looking. The improvement agent writes `scope: "all"` on every proposal ([`improvement_agent.py:223`](../../../src/corporate_memory/improvement_agent.py)), and `policy_decision` never compares that scope with the target item's current one. #5043 closed this only for contradictions. M13 closes it everywhere.

Two kinds of note can never leave their owner:

- **Private-sourced** (`422 private_source_note`): the note came from a Scout note that was marked private when it was captured, or has been marked private since.
- **Repository-derived** (`422 repository_derived_note`): the note came from the person's Personal Knowledge Repository. It can still be promoted through review as a generalised statement, unless it is private-sourced, but it can never be shared with an agent's callers.

## What changed on main since the outline

| Outline assumed | Main today |
|---|---|
| M11's `set_shared(id, shared, *, reader)` | Exists at `src/repositories/memory_notes_pg.py:384`. On a `user:` note it toggles `shared_at` and does nothing else, with no refusal. It has two callers: the façade (`app/api/agents_admin.py:2824`) and the agent-capture router (`src/corporate_memory/agent_capture.py:170`), which shares every lesson it writes. |
| `write_memory` in `app/api/agent_memory.py` | `app/api/agent_memory.py:248`, the one write sink. It has four callers: the `remember` route, `me_memory.write_personal_note`, `app/chat/user_memory.py::_write` and `signal_routing.route_batch` (#5040). |
| A personal-repository source | `signal_routing.SignalSource = Literal["conversation", "personal_repo"]`, `PERSONAL_ONLY_SOURCES` (#5040). Production never passes `personal_repo` yet; Scout slice A7 will. |
| Repository-derived notes have a marker | **None on main.** No column, flag or source value. #5101 (the index, which adds file `visibility` and `chat_sessions.knowledge_repository_touched_at`) is still open. |
| Isolation sweep `READ_CALLS` | The sweep is `tests/db_pg/test_memory_isolation_sweep_pg.py`. It auto-discovers every read from `REPOSITORIES` in `tests/test_memory_reader_guard.py`. A new read needs an `_argument` entry or an `EXEMPT_READS` reason, and a new repository joins `REPOSITORIES` and `instances`. |
| Contradictions' owner path | `conflict_owner.py`: `TYPED_DIRECT_ORIGINS` includes `explicit_capture`, so a confirmed promotion signal would name its submitter as author and could auto-resolve a contradiction (#5043). See Q4. |
| Groups have owners | **No group owner or group admin exists.** `UserGroupMember` has no role column. See Q5. |
| Migration head | `migrations/HEAD` = `0374_knowledge_repository_leases`; #5101 claims 0375. Number with `scripts/dev/renumber_migration.py`, never by hand. |
| Audit | `DYNAMIC_ACTION_PREFIXES` covers `agent.memory.*`; posture `agent.memory.dynamic` (`src/audit_posture.py:518`). |

## Where each move starts, who decides, what is stored, how it is audited

| Move | Starts from | Who decides | What is stored | Audit (`log_safe`) |
|---|---|---|---|---|
| Share / unshare within one agent (`agent:<A>/user:<c>` ⇄ `agent:<A>`) | Façade PATCH `share`/`unshare` (the `/me/memories` page and `agnes agent memory share\|unshare`); the agent-capture router after it writes a lesson (M9a, unchanged in effect) | The agent's owner, one click (or an admin on an admin-manageable system agent) | A new revision on the same item with the new scope and `created_by` = the actor; earlier revisions keep their scope | `agent.memory.share` / `.unshare`, `success` or `denied:<code>` |
| Promote a note to the organisation | Façade PATCH `promote` with a draft from `POST …/promotion-draft` (the page dialog, `agnes agent memory promote`). The person route is M14. **No MCP tool and no automatic trigger.** | The note's curator writes and submits the statement; the organisation's reviewers decide in `/admin/improvement`; a proposal holding a promotion never auto-applies (Q4) | `memory_item_links` row (note → signal, status, outcome); an `explicit_capture` signal with `source="promotion"`, `thread_id="promotion:<link id>"`; `promotion` evidence (user, statement, `agent_id`), never the note's id, text or revisions | `agent.memory.promote` (`memory_id`, `statement_length`; no link or signal id), `agent.memory.promotion_draft`, `agent.memory.promotion_withdraw` |
| Suggest a pending note (M5a, U19) | Façade PATCH `suggest` on a pending note | As promotion (Q3) | As today (`mark_suggested`), behind the same refusals | `agent.memory.suggest` |
| Widen an organisation item (`group:<g>` → `all` or another group) | A proposal's scope, through review only | A reviewer allowed by Q5; never the `auto` policy | The revision's new scope; the proposal's `decided_by` | `memory.proposal_decide` gains `widened_from` |
| Write a new note | `remember`, the person routes, capture routers | `write_memory`'s own rules | The note's provenance columns (PR 2) | `agent.memory.write denied:private_source_note \| repository_derived_note` |

## Global constraints

- `Refs TEAG-293`, `Refs #3258`, `Refs #3113` in every PR body.
- No comments in code. No new environment variable, Terraform variable or secret.
- **Postgres only.** Two Alembic revisions (PR 2 and PR 3), each with a `migrations/shipped/` marker, numbered by `scripts/dev/renumber_migration.py`. No `src/db.py` step. On the frozen DuckDB backend every new route answers the typed `501 requires_postgres_backend`.
- **Rollout switch** `memory_promotion` (`purpose="rollout"`, `default=False`, `issue=3258`, `introduced` = the PR 3 merge date) in `app/switches.py`. It gates promote, the draft, withdraw and the conflict card. The guards (PR 1, PR 2) are security fixes and are not gated (CONTRIBUTING "Not a feature"). This replaces the outline's "no new switch", which predates rule 19.
- Statement cap: `signal_pass.MAX_STATEMENT_CHARS` (600), refused with `413 statement_too_long`. Promotions share `agent_memory_writes_per_hour` (20) and refuse with `429 memory_rate_limited`.
- Refusal codes, exactly: `422 private_source_note`, `422 repository_derived_note`, `409 memory_not_shareable`, `409 promotion_pending`, `409 promotion_settled`, `409 promotion_not_submitted`, `413 statement_too_long`, `429 memory_rate_limited`, `403 promotion_needs_session`.
- Reads take a `MemoryReader`. New repository methods are classified in `tests/test_memory_reader_guard.py` (`WRITES` or a reader parameter), and every new read gets an `_argument` in the sweep.
- LLM calls are tagged `workload="corporate_memory"`, `purpose="promotion_draft"`. Tests use scripted extractors. No paid run, benchmark or eval.
- Cross-owner delivery of personal notes stays off. M13 adds no reader that admits another person's `user:` scope.

## Review Focus

1. **A path that changes a note's scope without `scope_moves`:** the agent-capture router, a future caller, or an admin tool. The permit type makes this a type error; the sweep proves the result.
2. **A repository-derived or private-sourced note reaching anyone but its owner** by any route: a share, a promotion, a `replaces` that turns it into a new note in another scope, the line's **Suggest for everyone**, or `remember(scope="organization")`.
3. **The `auto` policy widening any item:** an update, a `resolve_conflict` target, or a reviewer's retarget carrying `scope: all` onto a group's item.
4. **What the organisation side receives from a promotion:** the submitter, the statement and `agent_id`, and nothing that leads back to the note.
5. **A link left `submitted` with nothing behind it,** whatever path deleted or withdrew its signal.

## Pull requests

| PR | What | Migration | Gated | Waits on |
|---|---|---|---|---|
| 0 | This plan and the spec amendments (docs only) | — | — | — |
| 1 | Nothing widens a group's item without review | none | no (security fix) | — |
| 2 | One way out: provenance columns, `scope_moves`, refusals in `write_memory` | `<rev>_memory_item_source` | no (security fix) | PR 1; the migration queue |
| 3 | Promotion: links, signal, settle, draft, withdraw, routes, CLI | `<rev>_memory_item_links` | `memory_promotion` | PR 2; the migration queue |
| 4 | Web: the dialog, the marks, the conflict card, the reviewer's label | none | `memory_promotion` | PR 3 |

PR 1 is independent and can land first. PR 2 does not need #5101; its session check (Q2) reads `knowledge_repository_touched_at` once #5101 merges, and is the last task of PR 2 or a follow-up if #5101 is later.

---

## PR 1: nothing widens a group's item without review

### Task 1: The widening guard

**Files:**
- Modify: `src/corporate_memory/scope.py` (add `widens`)
- Modify: `src/corporate_memory/policy.py` (`policy_decision` gains `target_scope`)
- Modify: `src/corporate_memory/review.py:175` `_policy_allows`, `:472` `auto_apply_if_allowed`, `decide` (Q5 check, audit param)
- Modify: `src/corporate_memory/improvement_agent.py:223` (`_write` keeps the target's scope)
- Test: `tests/corporate_memory/test_policy.py`, `tests/db_pg/test_decision_requests_api.py` (extend)

**Interfaces:**
- Produces: `widens(current: str, proposed: str) -> bool` in `scope.py`. It is True when `proposed` admits a reader `current` does not: `group:x`→`all`, and `group:x`→`group:y`. `all`→`group:x` and equal scopes are False.
- Produces: `policy_decision(proposal, config, *, manifest_unknown=False, conflict_owner=None, target_scope: str | None = None) -> str`. It returns `"review"` when `proposal["action"] in ("update", "resolve_conflict")` and `widens(target_scope, payload["scope"])`.

- [ ] **Step 1: Replay the gap (exception 1).** `test_an_auto_update_never_widens_a_group_item`: seed an active item at `group:<g>`, set `approval_policy=auto` and `min_distinct_users=2`, add a verified `update` proposal from the improvement agent with two distinct users and one domain, then call `auto_apply_if_allowed`. Assert the result is `None` and the item's current scope is still `group:<g>`. Run it on main first and record that it fails there (the item becomes `all`).
- [ ] **Step 2:** Add `widens` and `target_scope`. `auto_apply_if_allowed` and `_policy_allows` read the target with `memory_items_repo().get(target_id, reader=MemoryReader.organisation())["scope"]`.
- [ ] **Step 3:** In `ImprovementAgent._write`, use the target item's current scope for `update` and `resolve_conflict`; `create` keeps `"all"`. A widening is then only ever a reviewer's edit of `payload.scope`.
- [ ] **Step 4:** In `review.decide`, when the approved scope widens the target's, only an admin may approve (Q5): `admin = curated is None`, read before the metric-owner override; anyone else gets `403 widening_needs_admin`. `decide` returns `widened_from`, and the route adds it to the `memory.proposal_decide` audit params. Proposal summaries carry `target_scope` (`MemoryItemsPgRepository.current_scopes(item_ids, *, reader)`), and the approve dialog shows "Widens: <group> → Everyone" with "Keep it in <group>".
- [ ] **Step 5:** `test_only_an_admin_widens_a_group_item_and_a_curator_may_keep_it_in_the_group` (exception 2): a curator is refused, the same curator approves it kept in the group, and an admin widens it.
- [ ] **Step 6:** Run `.venv/bin/pytest tests/corporate_memory/test_policy.py tests/db_pg/test_decision_requests_api.py -q`, then the smoke lane. Expected: pass.
- [ ] **Step 7:** Add `docs/corporate-memory-v2.md` (auto policy: never widens) and the `changelog.d/memory-no-silent-widening.md` fragment, then commit.

---

## PR 2: one way out

### Task 2: Where a note came from

**Files:**
- Create: `migrations/versions/<rev>_memory_item_source.py`, `migrations/shipped/<rev>_memory_item_source`
- Modify: `src/models/memory_items.py` (`MemoryItem`)
- Modify: `src/repositories/memory_notes_pg.py` (`_notes_select`, `create`, new `pin_private`)
- Test: `tests/db_pg/test_memory_notes_migration_pg.py` (extend; exception 3)

**Interfaces:**
- Produces: columns on `memory_items`, all nullable, none on the organisation path:
  - `source_kind TEXT` (`personal_repo`, or null);
  - `source_ref JSONB` (`{path, commit_sha, visibility_at_capture}`);
  - `private_source_at TIMESTAMPTZ`, which is sticky: set once and never cleared (default D2).
- Produces: `MemoryNotesPgRepository.create(..., source_kind: str | None = None, source_ref: dict | None = None, private_source: bool = False)`. Note rows gain `source_kind`, `source_ref` and `private_source_at`.
- Produces: `MemoryNotesPgRepository.pin_private(id: str, *, reader: MemoryReader) -> bool` (a write) for Scout A7's label diff. It sets `private_source_at` if null and withdraws a `submitted` promotion (PR 3 wires the withdrawal; until then it only sets the flag).

- [ ] **Step 1:** Write the revision and model, then run the migration test. A note keeps all three columns through `approve`, `update_content`, `archive` and `restore`.
- [ ] **Step 2:** Add `pin_private` to `WRITES` in `tests/test_memory_reader_guard.py`.
- [ ] **Step 3:** Commit.

### Task 3: `scope_moves`, the one entry point

**Files:**
- Create: `src/corporate_memory/scope_moves.py`
- Modify: `src/repositories/memory_notes_pg.py`: `set_shared` becomes `rescope(id: str, *, scope: str, actor_user_id: str | None, permit: ScopeMovePermit, reader: MemoryReader) -> dict`
- Test: `tests/db_pg/test_memory_notes_pg.py::test_sharing_moves_a_callers_note_between_the_agents_scopes` and `tests/db_pg/test_agent_memory_caller_scope_pg.py` (extend)

**Interfaces:**
- Produces:
  - `class ScopeMoveRefused(Exception)` with `status: int` and `code: str`.
  - `ORGANISATION_REVIEW = "organisation-review"`, the target of a promotion or a pending suggest.
  - `ORGANISATION_CAPTURE = "organisation-capture"`, the target of the assistant's `remember(scope="organization")` and of `write_memory`'s organisation path.
  - `refuse_leaving(note: Mapping[str, Any], target: str, *, private_now: Callable[[Mapping[str, Any]], bool] = live_private) -> None`, a no-op when `target == note["scope"]`. Otherwise, in order:
    1. `source_kind == "personal_repo"` and `target != ORGANISATION_REVIEW` → `422 repository_derived_note`. This covers both agent scopes and `ORGANISATION_CAPTURE`, so a repository-derived note never reaches the organisation through the assistant's capture or a pending suggest. It leaves only through a reviewed promotion of a generalised statement.
    2. `private_source_at` set, or `private_now(note)` → `422 private_source_note`.
  - `move()` refuses a note outside an agent's two scopes with `409 memory_not_shareable`, and calls `refuse_leaving` only for a share (an unshare only narrows).
  - `rescope_target(note: Mapping[str, Any]) -> str | None`:
    - `agent:<A>/user:<w>` → `agent:<A>`;
    - `agent:<A>` → `agent:<A>/user:<w>`, where `w` is the note's original writer (revision 1's `created_by`, or the agent's owner when it has none), never the person who unshares it;
    - `None` for any `user:` note.
  - `live_private(note) -> bool`: False when `source_kind` is null. For `personal_repo` it reads the cited path's current label from the repository index once it exists (#5101), and fails closed (True) when the index cannot be read (default D3).
  - `@dataclass(frozen=True) class ScopeMovePermit: note_id: str; source: str; target: str; issuer: object; actor_user_id: str | None`. Its constructor refuses any `issuer` but the module's private `_ISSUER`, so only `scope_moves` builds one, and only after `refuse_leaving` passes. The repository methods that move a note (`rescope`, and in PR 3 `claim_note` and `create`) refuse anything else and repeat the provenance checks under the note's row lock.
  - `move(note_id: str, action: Literal["share", "unshare"], *, actor_user_id: str | None, reader: MemoryReader) -> dict`, the only caller of `rescope`. PR 3 adds `"promote"` and `"withdraw"`, and Q3 adds `"suggest"`.

- [ ] **Step 1: Write the failing tests (exception 2).**

```python
def test_a_share_moves_a_note_only_inside_its_agent(...):
    # writer's note at agent:A/user:w -> share -> agent:A, one new revision, created_by=owner
    # unshare -> agent:A/user:w; earlier revisions keep their own scope
    # default agent: share on a user: note -> 409 memory_not_shareable, scope unchanged

def test_a_repository_derived_or_private_note_never_leaves_its_owner(...):
    # note with source_kind=personal_repo at agent:A/user:owner -> share -> 422 repository_derived_note
    # note with private_source_at set -> share -> 422 private_source_note
    # neither call adds a revision
```

- [ ] **Step 2:** Run them and confirm they fail (`set_shared` accepts all three).
- [ ] **Step 3:** Implement `scope_moves.py` and `rescope`. Delete `set_shared`. The façade (`agents_admin.py:2824`) maps `ScopeMoveRefused` onto the response and audits `denied:<code>`. The agent-capture router (`agent_capture.py:170`) calls `move(note["id"], "share", actor_user_id=None, reader=MemoryReader.notebook_of_agent(agent_id))`.
- [ ] **Step 4:** Update the existing test that shared a note on a default agent and expected success; it now expects `409`. Name it in the PR.
- [ ] **Step 5:** Run the tests above and the smoke lane. Expected: pass.

### Task 4: The same refusals in `write_memory`

**Files:**
- Modify: `app/api/agent_memory.py:248` `write_memory`
- Modify: `src/corporate_memory/signal_routing.py:87` `route_batch` (passes the source through)
- Test: `tests/db_pg/test_agent_memory_write_api_pg.py` (extend)

**Interfaces:**
- Consumes: `refuse_leaving`, `ScopeMoveRefused`, `ORGANISATION_CAPTURE`.
- Produces: `write_memory(..., source_kind: str | None = None, source_ref: dict | None = None, private_source: bool = False)`. Its rules:
  - Before the reader check, it calls `refuse_leaving({"source_kind": source_kind, "private_source_at": now if private_source else None, "scope": f"user:{user_id}"}, target)`, where `target` is the notebook scope, or `ORGANISATION_CAPTURE` for `scope="organization"` (so a repository-derived note is refused there too).
  - A `replaces` note's `source_kind`, `source_ref` and `private_source_at` are inherited by the new note and checked the same way, so a replacement never launders provenance.
  - A refusal raises `MemoryWriteRefused(422, code)` and is audited `agent.memory.write denied:<code>`.
- Produces (Q2, once #5101 is on main): in a session with `knowledge_repository_touched_at` set, a new note is written with `source_kind="personal_repo"`, and `scope="organization"` is refused with `422 repository_derived_note`.

- [ ] **Step 1: Write the failing test (exception 2).** `test_write_memory_keeps_repository_notes_with_their_owner`:
  - `source_kind="personal_repo"` on a named agent → `422 repository_derived_note`;
  - `private_source=True` with `scope="organization"` → `422 private_source_note`;
  - a `replaces` of a repository-derived note on a default agent keeps `source_kind` on the new note.
- [ ] **Step 2:** Implement it, then run the test and the smoke lane.

### Task 5: Sweep, docs, commit

- [ ] **Step 1:** In `tests/db_pg/test_memory_isolation_sweep_pg.py`, seed one repository-derived note and one private-sourced note for person A in `world`. Assert that after a share attempt and a `write_memory` attempt neither appears to an `agent_shared`, `agent_run` (another caller), `member` or `organisation` reader (exception 5).
- [ ] **Step 2:** Docs:
  - `docs/corporate-memory-v2.md` (the entry point and its codes);
  - `docs/api-reference.md` (the new 409 and 422 codes on the façade PATCH and `remember`);
  - `app/user_docs/agents.md` (Share works only on an agent's notes);
  - `GLOSSARY.md` through `agnes-domain-language`, if "repository-derived note" is user-visible (it is, as a refusal);
  - `changelog.d/memory-scope-moves.md`.
- [ ] **Step 3:** Run `python3 scripts/verify_syncmap.py` and the smoke lane, then commit.

---

## PR 3: promotion

The outline's tasks for this PR stand as written, with the names below. Only what changes is spelled out.

### Task 6: `memory_item_links` and its withdrawal trigger

As the outline ("The `memory_item_links` table and its withdrawal trigger", R5, R6). Revision `<rev>_memory_item_links`.

- Produces: `MemoryItemLinksPgRepository` with:
  - `create(*, permit: ScopeMovePermit, signal_id: str, conn: Connection) -> dict`;
  - `latest_for_items(item_ids, *, reader) -> dict[str, dict]`;
  - `reconcile(*, after: tuple[datetime, str] | None, limit: int) -> ReconcileResult`, a write;
  - `submitted_for_item(item_id, *, reader) -> dict | None`.
- Registered behind `memory_item_links_repo()`; added to `REPOSITORIES`, `instances` and the sweep's `_argument`.
- The migration test is the outline's (exception 3).

### Task 7: Submitting, withdrawing and the policy hold

**Files:** `src/corporate_memory/promotion.py`, `src/repositories/memory_signals_pg.py`, `src/repositories/improvement_proposals_pg.py`, `src/corporate_memory/policy.py`, `src/corporate_memory/conflict_owner.py`, `src/corporate_memory/scope_moves.py`, `src/session_purge.py`.

**Interfaces:**
- `scope_moves.promote(note_id, statement, *, actor_user_id, writes_per_hour, reader)` → `promotion.check_promotable(note, actor_user_id)` and `refuse_leaving(note, ORGANISATION_REVIEW)`, then `promotion.submit(permit, note, statement, actor_user_id=..., writes_per_hour=...) -> dict`. `submit` re-checks the note under its row lock (`MemoryItemLinksPgRepository.claim_note`) before writing: its scope still equals the permit's, it is active, its provenance allows it, and the permit's actor still curates it. That means the person in the note's own or caller scope, or for an agent's shared note the agent's owner (its row read-locked) or an admin on an admin-manageable system agent. Otherwise `409 memory_not_shareable`. `scope_moves.withdraw(note_id, *, reader)` is the other entry.
- Who may promote is default D5:
  - for a `user:` note, its owner;
  - for `agent:<A>` and `agent:<A>/user:<owner>`, the agent's owner, or an admin on an admin-manageable system agent for `agent:<A>` only;
  - a note in another caller's scope `agent:<A>/user:<c>` answers `409 memory_not_shareable` until it is shared.
- `promotion.submit` runs in one transaction:
  1. `explicit_capture.prepare_statement` (PII and directive scan);
  2. the 600-character cap;
  3. the shared hourly cap;
  4. the link (`submitted`);
  5. `MemorySignalsPgRepository.record_promotion(link_id, statement, user_id, agent_id, conn) -> str`, which writes `origin="explicit_capture"`, `source=PROMOTION_SOURCE="promotion"`, `thread_id=f"promotion:{link_id}"`, `capture_id=link_id`, `confirmed_by_user=True` (outline R12).
  Then it calls `enqueue_direct_improvement()`.
- `move(..., action="withdraw")`: the outline's withdraw, in one transaction. `promotion_settled` and `promotion_not_submitted` as the outline.
- `pin_private` (Task 2) now also withdraws a `submitted` link the same way. An `applied` one stays (default D4).
- `EVIDENCE_KINDS` gains `"promotion"`. The improvement agent's `_evidence` records a promotion signal as that kind.
- `ImprovementProposalsPgRepository.has_live_evidence_kind(proposal_id: str, kind: str, *, reader: MemoryReader) -> bool` (a read).
- `policy_decision(..., holds_promotion: bool = False)` → `"review"` when True. `conflict_owner.signal_author` returns `None` for `source == "promotion"` (Q4).
- `purge_user` deletes the person's promotion signals and their evidence by thread (outline R13).

- [ ] **Step 1: Failing tests:**
  - the outline's "An agent's promoted note reaches review as its statement alone…" (exception 2);
  - its route test (basic coverage);
  - new `test_a_promotion_never_applies_by_itself`: under `approval_policy=auto`, a verified `create` with a promotion and one other user's signal (two distinct users, one domain) stays `review`. A contradiction whose only typed author is the promotion's submitter names no owner (exception 2).
- [ ] **Step 2:** Implement, run the tests and the smoke lane, then commit.

### Task 8: Settling outcomes

As the outline ("Promotion through the improvement loop", R4, R7, R8, "Reconcile pages by key"). `settle_promotions()` runs at the end of `review.decide` and `run_improvement`. The test is the outline's per-outcome test (exception 3).

### Task 9: The generalising draft

As the outline (R9). `src/corporate_memory/promotion_prompt.py`, and `draft_statement(note_text: str, *, user_id: str, extractor=None) -> Draft` in `promotion.py`, with `Draft(statement: str | None, reason: str | None)`. It never raises. When there is no usable draft the field is empty, never the note's text. The test is the outline's (exception 3), with scripted extractors.

### Task 10: Routes, CLI, audit, switch

**Files:** `app/api/agents_admin.py`, `cli/commands/agent.py`, `src/audit_events.py`, `src/audit_posture.py`, `app/switches.py`, `tests/test_cli_web_sign_in_help.py`, `docs/api-reference.md`, the OpenAPI snapshot and the web types.

- `_MEMORY_ACTIONS` gains `promote` and `withdraw`.
- `POST /api/v1/agents/{agent_id}/memories/{memory_id}/promotion-draft`.
- All three answer `404` while `memory_promotion` is off.
- `promote` and the draft need an interactive sign-in (`403 promotion_needs_session` for a personal access token). `withdraw` accepts a token, because it lowers what is shared (default D6).
- `MemoryRow` gains `promotion` (`status`, `target_kind`, `mark`), shown only to the curator (outline R14, R15). `MemoryListResponse` gains `can_suggest`.
- `agnes agent memory promote <slug> <memory_id> [--statement TEXT] [--yes] [--json]` and `agnes agent memory withdraw <slug> <memory_id>`. With no `--statement`, the command fetches the draft and asks for confirmation unless `--yes` is given. With no draft and no `--statement`, it exits 2.
- Audit rows:
  - `agent.memory.promote` with params `memory_id` and `statement_length` only;
  - `agent.memory.promotion_draft`;
  - `agent.memory.promotion_withdraw`;
  - the draft route's posture declared.
- The triple-surface map gives the draft route `_AGENT_MEMORY_ADMIN_REASON`. There is no MCP tool.
- [ ] Run the triple-surface classification and the api-reference inventory by hand; the lanes deselect them.

### Task 11: Docs and the live check

- `GLOSSARY.md` (Memory Note, Memory Signal; no new term).
- `app/user_docs/chat-memory.md` and `agents.md`.
- `docs/corporate-memory-v2.md`: the evidence kind, the signal identity, the link outcomes, the settle, the trigger, and the never-auto rule.
- The C4 agents API component (`python3 scripts/c4.py generate`).
- `changelog.d/memory-promotion.md`.
- A live check on a local instance with a scripted extractor and no model calls: promote, settle `applied` through a reviewer, withdraw a second one, and check the audit rows carry no link or signal id.

---

## PR 4: the page, the marks and the conflict card

As the outline ("The conflict card" R11, "The notes page and the reviewer's evidence label"):

- `src/corporate_memory/note_context.py::organization_statements_for(rows, user) -> dict[str, dict]`. It is lexical, at `SAME_LESSON_LEXICAL`, and takes items from the person's own `select_session_memory` selection only.
- On `/me/memories`:
  - `PromoteNoteDialog` (`DialogShell`), showing the draft, the waiting state and the could-not-draft note;
  - the marks as `Badge`s;
  - **Suggest for everyone** / **Under review**;
  - the organisation line under a waiting note.
- On `/admin/improvement`, a promotion's evidence reads "Suggested for everyone" and shows no conversation for its thread.

All of it is behind `memory_promotion`. The test is the outline's conflict-card test (exception 2). There is no web test; verify by running the page.

## PR 0: spec amendments

The outline's list ("Open questions" → spec amendments), plus:

- §9 names the entry point and the two 422s;
- §6 adds "never auto-applies" for promotions and "never widens" for the `auto` policy;
- §4.1 adds the three provenance columns.

Docs only. It lands before PR 2.

---

## Rulings (decided 2026-10-21)

Q1–Q4 were settled as recommended. Q5 was ruled by Jordan: **only an admin may approve a widening**, not the curator-in-group option recommended below. The spec records them as U20–U24. The questions are kept as they were asked.

**Q1. Who adds the "came from my repository" marker: M13 or Scout slice A7?**
*Concept.* The refusals need to know which notes came from the Personal Knowledge Repository and which were private. Main has no such marker yet. Scout's A7 slice is what will write these notes, and it could add the columns itself.
*Example.* If A7 ships first without the guard, a repository note "I agreed 8% with Vendor X" written into a named agent could be shared to every caller before M13 lands.
*Recommendation:* **M13 adds the columns and the guard (PR 2); A7 only fills them.** The guard then exists before the first repository note does. The Scout coordinator needs telling, so A7 uses `write_memory(source_kind="personal_repo", source_ref=…, private_source=…)` and `pin_private`.

**Q2. Does a note the assistant writes in a conversation that read your repository count as repository-derived?**
*Concept.* A repository note can be laundered. The assistant reads it, paraphrases it into a new note with `remember`, and the new note has no repository marker.
*Example.* In your private chat with your own "Deal Desk" agent, Agnes reads your Scout note and calls `remember("Vendor X discount is 8%")`. Later you click Share, and every Deal Desk caller gets it.
*Recommendation:* **Yes.** A note written in a session marked as having touched the repository (#5101's `knowledge_repository_touched_at`) is stored as repository-derived. So Share refuses it, and the assistant's `remember(scope="organization")` in that session is refused. You can still promote the note yourself through the dialog. This starts once #5101 is on main.

**Q3. Does "Suggest for everyone" on a *pending* note go through the same door?**
*Concept.* Today a pending note (and a pending agent lesson, U19) can be suggested with its own text, optionally edited, and it then leaves the notebook. Your rule says every move out is generalised.
*Example.* A pending lesson "Petra at Acme wants figures in EUR" is suggested as written, and reviewers see a named person.
*Recommendation:* **Yes, the same door.** The same refusals apply, and the same dialog opens with the generalised draft prefilled (CLI: `--statement`, or the draft). The note still leaves the notebook, as today (U19), so only the gate changes, not the outcome.

**Q4. Can a promotion ever apply without a reviewer clicking?**
*Concept.* Two existing paths apply knowledge with no click:
- the `auto` policy, once two distinct people support a statement;
- #5043's owner path, where a contradiction is resolved automatically when its typed author owns every domain involved.

A promotion is a confirmed `explicit_capture` signal, so both paths would treat it like any other signal.
*Example.* You own the Finance domain and promote "Revenue is booked on invoice date". It contradicts an existing item, and it would replace that item with nobody else looking.
*Recommendation:* **Never.** A proposal holding live promotion evidence always waits for a reviewer. A promotion names no author for the owner path, even when the submitter owns the domain; they can still approve it themselves in review. This narrows #5043's "a note a person shared to the organisation can [auto-resolve]".

**Q5. Who may approve widening a group's item to everyone?**
*Concept.* Groups have no owner in Agnes. Only admins manage membership, and a domain's curators may not be members of the group whose item they review.
*Example.* "Discounts above 10% need the CFO" is kept for Sales. A Finance curator who is not in Sales approves an edit that makes it `all`, and the whole company now receives a Sales-only rule.
*Recommendation:* **An admin, or a curator of every one of the item's domains who is also a member of that group.** The review screen shows "Widens: Sales → everyone". The `auto` policy never widens (PR 1). The alternative, any curator of the item's domains, is today's rule and simpler, but it lets an outsider widen.
*Ruled:* **only an admin.** A curator may approve the same proposal kept in the group. "Admin" is the existing admin gate: an admin who paused admin mode reviews in that browser as a curator, while their CLI and token calls stay elevated.

## Defaults settled (say if any is wrong)

- **D1. No automatic moves and no nudges.** Agnes never moves or proposes moving a note out of its scope by itself, and in M13 it never suggests "this looks like company knowledge". A nudge would be a later, owner-only notice.
- **D2. "Private" is sticky.** Once a note's source was private, at capture or later, it stays pinned to its owner, even if the Scout note is made normal again. This is stricter than Scout §12's "private now", and can be relaxed later.
- **D3. When the index cannot be read, a repository-derived note is treated as private** for promotion.
- **D4. A promoted statement already applied stays when its note turns private.** A submitted one is withdrawn. The applied statement is a different, reviewed text, and retiring organisation knowledge on a personal label change would surprise reviewers. The person can report it.
- **D5. An agent's owner promotes only shared notes and their own;** a caller's private note must be shared first. That is two deliberate clicks, and the reviewer still sees only the generalised statement (U18).
- **D6. Withdraw accepts a personal access token; promote and the draft do not.**
- **D7. The organisation copy of an agent lesson (ruling A1(b)) is unchanged.** It is a capture from the conversation, not a move of a note, and it is reviewed by the organisation.
- **D8. A promotion's scope is `all`,** as every new proposal's; a reviewer may narrow it to a group. The dialog offers no scope choice.
- **D9. Rollout switch `memory_promotion`**, default off. The guards are not gated.
- **D10. The person's own route** (`PATCH /api/me/memory/notes/{id}` with `promote` and `withdraw`) is M14, over `scope_moves.move`. Until then the page uses the façade on the default agent, as it does today.

## Not in M13

- Cross-owner delivery of personal notes, and any read boundary (Scout §11).
- Per-note `federation_scope` sharing.
- The merged page and `/api/me/memory/*` (M14).
- A notes panel on the agent's own page.
- A company-brain benchmark slice: M13 changes no delivery.
