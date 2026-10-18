# Company Decision Log D3 (Decision Requests) Implementation Plan

**Goal:** When the organization hasn't decided something, anyone can ask for a decision. The request goes to the people with decision rights on its domain. Deciding it records (or links) a Company Decision and marks the Open Knowledge Question it came from as decided.

**Spec:** `docs/superpowers/specs/2026-10-14-company-decision-log-design.md` §6, §7.3, §8 seams 1 and 4, §11, §12, §18 D3.

**Split:**
- **D3a (this plan, one PR, carries the migration):** tables, repository, service, router, REST, CLI, MCP, audit, inbox kinds, the `memory_open_questions` extension, retire proposals, docs.
- **D3b (separate PR, no migration):** the web. A Requests view on `/decisions`, request detail and decide forms, "Request a decision" and "Decided: <title>" on the Improvement page's Questions tab, and the web chat approval preview for `decision_request_file`.

**Out of D3, on purpose:**
- The `decision_request_decided` worker job (§6.6). Agreed with the Work Loop coordinator: nothing consumes it yet. The name and payload stay in the spec.
- The `decision_reminders` job (overdue escalation, stale-draft deletion, pending expiry). That is D7. `escalated_at` exists in the table so D7 needs no migration.
- R7 (deferred by Jordan): open questions stay admin-only, with no domains and no curator answering.
- Reworded question subjects across a signals prompt version. SA2-6 (#4404) already carries a subject across a version bump when it normalizes the same; a reworded subject is D5's (SA2-15).

## Global constraints

- Postgres-only (A3): Alembic only, repositories registered PG-only, `RequiresPostgresBackend` gives 501.
- Behind the `company_decisions` switch: every route answers 404 `feature_disabled` while it is off, and the MCP tools are hidden.
- Person credential (`require_person_credential`) for confirm, vote, decide, decline, move and withdraw. Filing is open to any authenticated caller, but anything other than a person credential files a **draft**.
- A draft is visible only to its `requested_by`. It is never routed, counted or shown to owners or admins.
- Settings are runtime-read `instance.yaml` keys. New key: `company_decisions.request_file_per_minute` (int, default 6, 1–120), declared in `/admin/server-config` and in the server-config layout.
- No comments in code. Tests only under the named exceptions.

## Task 1: Migration and models

- Alembic revision `decision_requests`:
  - Table `decision_requests`: `id` (`drq_…`), `question` (text, ≤ 500), `question_key`, `context` (≤ 4000), `readings` (JSONB, ≤ 5 items), `domain_id` (FK memory_domains, RESTRICT), `origin` (check: `open_question`, `memory_conflict`, `decision_review`, `person`, `agent`), `origin_ref`, `status` (check: `draft`, `open`, `decided`, `declined`, `withdrawn`), `pending_decision_id` (FK company_decisions, SET NULL), `requested_by` (FK users, SET NULL), `requested_at`, `requested_via` (check: `web`, `cli`, `mcp`, `chat`), `confirmed_at`, `decision_id` (FK company_decisions, SET NULL), `decided_at`, `linked_by`, `closed_by`, `closed_at`, `close_note`, `escalated_at`, `created_at`, `updated_at`.
  - Partial unique index on `question_key` where `status = 'open'`.
  - Table `decision_request_votes(request_id FK CASCADE, user_id, created_at, via)`, primary key `(request_id, user_id)`.
  - `memory_open_questions`: the status check gains `decided`; a nullable `decision_id` FK to `company_decisions` (SET NULL).
- Models in `src/models/company_decisions.py` and `src/models/memory_signals.py`.
- `scripts/migrate_duckdb_to_pg` `_PK_COLUMNS` registers `decision_request_votes`.

## Task 2: Repository `src/repositories/decision_requests_pg.py`

All state changes run in one locked transaction.
- `file(row)`: insert. An open request with the same key makes it a vote on the existing request (`ON CONFLICT … WHERE status = 'open' DO NOTHING`, then lock and vote). Returns `(request, created, voted)`.
- `insert_draft(row)`: always a new draft.
- `confirm_draft(id, user_id)`: draft → open, or fold into an open request with the same key as a vote (the draft is deleted).
- `vote(id, user_id, via)`: idempotent.
- `get`, `list_for(...)`: scopes `mine` (requested or voted, drafts included for the requester), `routed` (open and closed requests in domains the caller owns; domain-less only for admins), `all` (admins, no drafts).
- `update_text`, `move`, `set_pending`, `clear_pending`, `close_decided(id, decision_id, linked_by, conn)`, `close(id, status, actor, note)`.
- `memory_open_questions_pg.decide` accepts `QUESTION_DECIDED` and `decision_id`, and takes an optional `conn`, so the request close and the question upsert share one transaction.

## Task 3: Routing `src/company_decisions/routing.py`

`owners_for(domain_id) -> RoutingResult(user_ids, source, unowned)`: members of groups holding a `decision_domain` grant on the domain, live; if there are none, or there is no domain, the admins, with `unowned=True`.

## Task 4: Service `src/company_decisions/requests.py`

- `file_request(user, payload, *, person_credential, via)`:
  - With a person credential, the request is filed open: the router is resolved and owners get `decision_request_routed`.
  - Otherwise it becomes a draft for the person behind the agent (`identity_for_audit`), who gets `decision_request_draft`.
  - `open_question_id` copies the question's subject and key and sets `origin = open_question`, `origin_ref = <question id>`; it is admin only, because the Questions tab is.
  - `question_key = normalise_statement(question)`, the same key the SQL `_SIGNALS` computes.
  - Rate-limited per user (`request_file_per_minute`, coordination counter, fails open).
- `confirm_request`, `vote_request`, `update_request` (requester edits context and readings while open; owners and admins move it, with rights on both domains), `decline_request`, `withdraw_request`.
- `decide_request(user, id, payload)`:
  - **Record:** reuses `service.record` with `request_id`, `question_key` and an `open_question` source ref.
    - If the decider is the caller, the decision is active and the request closes as `decided` in the same transaction as the question upsert (`decided`, `decision_id`, `considered_threads` = the key's current threads).
    - If the decision is on someone else's behalf, it is pending; the request stays open with `pending_decision_id` set.
  - **Link:** `link_decision_id`: an active decision; the caller holds rights on both domains; the decision is not modified; its owners are notified; audited `decision_request.link`.
- `service.confirm` closes the request a pending decision answers (same steps). `service.reject` clears `pending_decision_id`.
- After commit, the requester and voters get `decision_request_resolved`. Deciding writes no memory signal.

## Task 5: Contradicted memory items

`POST /api/decisions` and the request decision accept `contradicted_item_ids` (≤ 20). After the decision is active, each visible active memory item gets an ordinary `retire` proposal in memory review, with `reviewer` evidence naming the decision and `payload.decision_id`. The curator of the item's domain approves; `retire` is never in `AUTO_ACTIONS`, so policy always answers `review`. A pending decision files them on confirmation.

## Task 6: Surfaces

- REST `app/api/decision_requests.py`: the §12.1 rows. Audit posture for each route, audit actions `decision_request.file|confirm|vote|update|decide|link|decline|withdraw` in the catalog, written through `log_safe`.
- Inbox kinds in `app/notifications.py`: `decision_request_routed` and `decision_request_draft` (needs you), `decision_request_resolved`.
- CLI `agnes decision-request list|show|file|confirm|vote|decide|decline|move|withdraw`, following the command-UX standard.
- MCP `decision_request_file` (always a draft) and `decision_requests_list` (read), hidden while the switch is off. Confirm, vote, decide, decline, move and withdraw go in the triple-surface `_EXEMPT`: "person credential only: an agent never records or decides a Company Decision (invariant 1)".
- `/api/memory/open-questions` reports `status = decided` with `decision_id` and the decision's title. `count_open` and the Inbox count leave decided questions out, because a decided row is a non-null status like answer and dismiss.

## Task 7: Docs, C4, changelog

User docs (`company-decisions.md`, `corporate-memory` open questions), `docs/api-reference.md`, `docs/corporate-memory-v2.md`, `GLOSSARY.md`, the C4 model (`apiDecisionRequests`), CLI docs, a changelog fragment.

## Tests (each names its exception in the PR body)

1. **Security (exception 2):** an agent session's filing is a draft that neither an owner nor an admin can see or act on until its person confirms it. An agent credential cannot confirm, vote or decide.
2. **Basic coverage:** an open question becomes a request; the owner is notified and decides; the question shows decided with the decision id and leaves `count_open`; filing the same question again adds a vote to the open request.
3. **Boundary:** a decision recorded on someone else's behalf leaves the request open until the named decider confirms, then closes it.
4. **Non-obvious logic (exception 3):** the Python `question_key` equals the SQL key on a set of awkward subjects.
5. **Retire proposals:** a contradicted item gets a `retire` proposal that the policy keeps in review.
