# SharePoint document-level access, slice 6a: derived content (build plan)

Issue #4182 (SharePoint document-level access, slice 6a (derived content)). Parent #3787, Linear TEAG-90.
Spec: programme plan `2026-10-11-sharepoint-document-level-access.md` → *Slice 6a*, §2, §2a; design v7 N5–N8, H6;
the scope additions in the comment on #4182. Builds on slice 1 (`src/sharepoint_access/dependencies.py`,
`manifest.py`, `sp_content_dependencies`, `legacy` rows from migration 0279).

## 0. What slice 1 already did, what is left

Slice 1 wired the **read** side: `readable_digests` (`app/api/knowledge_search.py:596`, `:636`, `app/api/sync.py:2792`),
`readable_memory_items` (`src/corporate_memory/delivery.py:31`, `domain_items.py:21`), `readable_agent_memories`
(`app/chat/agent_profile.py:1155`, `app/api/kai.py:1625`, `app/chat/user_memory.py:318`). Nothing calls
`dependencies.record()` yet, so every digest version, memory revision and agent note written after migration 0279
has no record and is hidden for every non-bypass reader in `document` mode. This slice adds the **writers**, the
`agnes pull` package rule, the owner/admin agent-memory views, and the H6 test.

`collection` mode stays exactly today's behaviour: `manifest_readable` returns everything there, and every writer
below only adds rows to `sp_content_dependencies`.

## 1. Interface with slice 6b (agreed through sp-acl-impl-lead, 2026-10-13)

- `SubjectKind.CHAT_TURN`, `subject_id = TurnRecord.turn_id` (= `chat_messages.turn_id`).
- 6b writes a record for every turn: `none` at turn open, `file` rows for every SharePoint-origin file the predicate
  admits into a tool result, before the result reaches the model; a delegate's rows are added to the delegating turn.
  6b adds the append-only `dependencies.add(...)`. The per-turn rows in `collection` mode are a customer-impact
  "change" that 6b takes to Tomáš.
- 6a owns the read side (`files_for(CHAT_TURN, …)`) and the session → turn lookup. A turn with no record is
  **unknown**.
- Until 6b is merged, the e2e check seeds `chat_turn` rows directly (§9).

## 2. Shared helpers

**`src/repositories/sp_content_dependencies_pg.py`**: owns `RECORD_LEGACY/NONE/FILE` (the copies in
`src/sharepoint_access/manifest.py` go); `record(..., conn=None)` uses a passed connection instead of
`engine.begin()`; `states_for` returns typed rows.

**`src/sharepoint_access/dependencies.py`**
- `FileSet`, a frozen dataclass `(files: frozenset[tuple[str, str]], unknown: bool)` with `union()`. A `legacy` or
  `none` record decodes to known with no files (N8: legacy items are delivered as today); no record → `unknown`.
- `files_for(subject_kind, ids) -> FileSet`: the one decoder of the store.
- `record(subject_kind, subject_id, files, *, conn=None)`.
- `session_files(session_ids) -> FileSet`: turn ids from a new `chat_messages` repository method
  `turn_ids_for_sessions(session_ids) -> (turn_ids, has_untracked)` (a message with `turn_id IS NULL` makes the
  session unknown), composed with `files_for(CHAT_TURN, …)`.

Only SharePoint-origin files are recorded (`corpus_files.sp_origin = 'sharepoint'`); other files need no manifest
because their collection grant already decides.

**`src/sharepoint_access/manifest.py`**
- `manifest_readable` is rewritten on `files_for`: readable when not unknown and every file's current readable
  sha256 matches.
- One generic `filter_readable(scope, kind, rows, subject_id)`; `readable_digests`, `readable_memory_items` and
  `readable_agent_memories` become one-liners over it. `readable_agent_memories` takes `scopes: Sequence[ReadScope]`
  (callers build `read_scope_for_user` or `read_scope_for_request`), so no second agent-memory helper.

## 3. Digests

**`src/knowledge_digests.py`**
- `_list_chunks` joins `corpus_files` and returns `file_id`, `sha256` and `sp_origin` with each chunk (no extra
  query).
- New pure `_digest_plan(digest, chunks, previous: FileSet, enforced: bool) -> (feed_previous, files)`:
  inputs = the SharePoint-origin files of the chunks (before truncation, the conservative superset). If the
  previous version's files are not all inputs and `enforced`, `feed_previous=False` and `files` = inputs (design: no
  feed-forward across a removed dependency); otherwise `feed_previous=True` and `files` = inputs ∪ previous files.
  Unknown previous (no record) with a previous output: treated like a removed dependency when `enforced`, and as
  no files otherwise. (Q2, agreed 2026-10-13; residual mode check.)
- `_build_prompt(digest, chunks, feed_previous)` takes the already fetched chunks.
- The loop: `files_for(DIGEST_VERSION, [digest_subject_id(d)])` → `_digest_plan` → `_build_prompt` → LLM →
  `record(DIGEST_VERSION, f"{id}@{fp}", files)` → `repo.set_generated(...)` with the same `fp`. Two transactions: a
  crash between them leaves a record for a fingerprint that is never served, which is harmless.
- `digest_fingerprint` appends a fixed mark in `document` mode, so every digest regenerates once at the switch and a
  version that carried a removed file in `collection` mode is rebuilt under the `document` rule; the
  `collection`-mode fingerprint is unchanged.
- Admin digest routes (`app/api/knowledge_digests.py`) stay unfiltered (N5, admin pages unchanged).

## 4. Corporate memory

**`src/corporate_memory/proposal_dependencies.py`** (new, ~80 lines): `proposal_files(proposal_id, conn) -> FileSet`,
the union over the proposal's active (not withdrawn) evidence rows through a dispatch table by evidence source:
- `source='chat'` with a chat-session `thread_id` → `session_files([thread_id])`;
- `thread_id` starting with `note:` (explicit capture of an agent note, `memory_signals_pg.py:83`) →
  `files_for(AGENT_MEMORY, [note id])`;
- `evidence_kind='legacy_item'` → `files_for(MEMORY_REVISION, [current revision of legacy_item_id])`;
- any other source (item report, open question, external KB, reviewer, withdrawal, recheck) → no files.
Plus, for every `update` and `resolve_conflict` proposal (improvement agent, withdrawal revert `withdrawal.py:76`,
recheck `recheck_runner.py:220`): the target item's current revision record, because the new text restates or edits
the old one. `retarget.py` copies evidence, so it is covered.

**Written in the apply transaction** — `src/corporate_memory/review.py::decide`: after `_apply` returns an item with a
new revision (`create`, `update`, `resolve_conflict`), `record(MEMORY_REVISION, f"{item_id}:{revision}", files,
conn=conn)`; unknown → no record (hidden for non-bypass readers in `document` mode). Covers manual approval,
auto-apply and conflict resolution; `retire` writes no revision.

**Auto-apply (N6)** — one helper `review.py::_manifest_blocks_auto(proposal_id, conn) -> bool`: `False` in
`collection` mode without any query (Q1, agreed 2026-10-13; residual mode check), else
`proposal_files(...).unknown`. `policy_decision(proposal, config, *, manifest_unknown: bool = False)` stays pure and
returns `review` when `manifest_unknown`. `auto_apply_if_allowed` and the locked re-check in `decide` both call the
helper.

**Candidate overlay** — `src/corporate_memory/overlay.py` already knows each candidate's proposal: it computes
`proposal_files` for a candidate row and drops the row when the evaluation's scope cannot read it (today such rows
vanish in `document` mode because their synthetic revision has no record). `readable_memory_items` gets no candidate
branch, and `sharepoint_access` does not import `corporate_memory`.

**Check runner** (decided with sp-acl-impl-lead during the build, option (a)): `check_sessions.check_audience` no
longer filters the rule set it delivers into a check session by the runner user's SharePoint scope. With the filter a
SharePoint-derived candidate never reached its check, so it never verified and could not apply automatically (N6,
S29). The check session's own reads still run as the runner user; curators already read proposal text unfiltered.

**Not filtered** (N5 or system jobs): curator/admin pages (`app/api/memory_review.py`), the improvement agent's
`retrieval.py`.

## 5. Agent memory

**Writers** — one helper next to `write_memory` in `app/api/agent_memory.py`:
`record_note_dependencies(memory_id, session_id | None)`: `session_files([session_id])` when a session is given,
else `none`; unknown → no record. Called after `repo.create` in `write_memory` (`:337`, covers the in-sandbox tool,
the MCP chat tool and `me_memory.write_personal_note`) and in `app/api/agents_admin.py::create_agent_memory`
(`:1867`, `None`). Edits (`approve` with content, `edit`, `restore`, `revert`) keep the note's record.

**Readers (scope addition 1)** — with the caller's own scope (`read_scope_for_request`, so a `surface=all` admin
bypasses as everywhere, N5):
- `app/api/agents_admin.py::list_agent_memories` (`:1833`; CLI `agnes agent memory list`, the `/me/memories` page,
  the chat pending-notes strip) and `app/api/me_memory.py::list_notes` (`:197`): `readable_agent_memories([scope], …)`;
- `app/api/agents_admin.py::_in_budget_ids` (`:1785`): `app.chat.agent_profile.active_memories_for_readers(agent,
  [owner])` then `select_in_budget`, the spawn path itself, so `in_budget` cannot drift from what a spawn loads.
`agents_admin.py` gains only call sites.

## 6. `agnes pull` packages

**`src/knowledge_packaging.py`** (residual mode check, plan §2):
- `_package_chunks(corpus_id, exclude_sharepoint)`: the one chunk iterator, skipping chunks of SharePoint-origin
  files (`_list_files` already returns `sp_origin`); `build_artifact` and `corpus_fingerprint` both use it. The
  fingerprint stays a plain hash of the chunks that go into the package (in `collection` mode byte-for-byte today's
  value, so nothing rebuilds on deploy).
- `run_packaging_pass` computes `exclude = sp_enforced_now()` once and skips a corpus only when
  `prior.fingerprint == fp and prior.get("sharepoint_excluded", False) == exclude`; a build records
  `sharepoint_excluded` in `state.json` and `artifact_meta`.
- `servable(entry) -> bool`: in `document` mode an entry is servable only when `sharepoint_excluded` and
  `chunks > 0` (a collection with only SharePoint files has no package); in `collection` mode always.

**Routes** — one call each, no condition of their own:
- `app/api/sync.py::_chunk_artifact_entries` (`:2732`) lists only `servable` entries;
- `app/api/knowledge_search.py::download_knowledge_artifact` (`:486`) answers `403 sharepoint_package_withdrawn` when
  not `servable`, before the `If-None-Match` → 304 branch, so a pre-switch ETag is refused too. The URL has no
  version, so an earlier URL answers 403 until the rebuild and then serves the SharePoint-free package. A package is
  shared, so admins get the same. The CLI already prunes a local package the manifest stops listing
  (`cli/lib/pull.py:2019-2075`), so the laptop copy goes on the next `agnes pull`.

## 7. H6 (scope addition 2, decided (a) by sp-acl-impl-lead)

No code change. One security test (exception 2): a crawler-stored SharePoint file (`<stem>.md`, `file_type='md'`,
`sp_origin='sharepoint'`) for a source spreadsheet goes through `ingest_file` without a `table_registry` row. Extend
the closest existing crawler ingest test rather than adding a file.

Doc task: programme plan §6 gets a pre-switch check: count, read-only, on the customer instance, collections that
hold both SharePoint-crawled files and user uploads (corpus_files with no `graph:` anchor in a collection that has
`graph:` anchors, or in a scope collection), and how many upload files `document` mode would hide; if any, decide
with Tomáš before the switch.

Doc task: programme plan §2 gains two residual mode checks with their reason: (5) `policy_decision` sends a memory
proposal with an unknown manifest to review only in `document` mode, so `collection` mode keeps today's approval
rule (N6); (6) a digest regeneration drops the previous output across a removed dependency only in `document` mode,
in `collection` mode it carries the union of dependencies instead, so digest prompts on the customer instance do not
change. Every written count ("three"/"four" residual checks) in the programme plan's slice sections becomes a
reference to the §2 list.

## 8. Tests (each names its exception)

- `tests/db_pg/test_sharepoint_derived_content_pg.py` (exception 2, security property; one seeded world like
  slice 1's `test_sharepoint_read_scope_pg.py`, reusing its fixtures):
  1. digest generated from a SharePoint file → `document` mode: reader of the file gets it, `p-none`-like reader 404;
     feed-forward dropped after the file leaves the inputs;
  2. memory proposal with chat evidence whose turn read a SharePoint file → auto-apply refused while a turn is
     unknown (document mode), applied after; the revision readable only to readers of every file; `collection`
     mode: today's decision;
  3. agent note from a session that read a SharePoint file → hidden from a non-reader in the owner view and the
     spawn, visible to the owner who can read it;
  4. pull: `document` mode manifest omits a SharePoint-only collection, download of a pre-switch build 403s.
- The H6 test (§7).
- Existing tests that break because `record()` is now called are updated, not duplicated.

## 9. Local e2e environment and the done-when check

- Own Postgres database `agnes_s6a_4182` on the main checkout's side-car, own `DATA_DIR` and `CONFIG_DIR` under
  `.scratch/e2e/` (gitignored), port 8046, the slice-5 `start-agnes.sh` pattern (main `.env` sourced by the script,
  never read). Connection to mirror-a with the `sp-crawler` certificate, scopes `A/`, `B/`, `C/`, first walk, crawl
  with LLM fact extraction off unless needed; personas and PATs as in slice 2/5 (ask `sharepoint-admin-of-testing-instance`
  for anything on the tenant).
- Chat is off; per-turn marks are seeded as `chat_turn` rows (§1 contract) until 6b merges.
- Evidence on the PR, `document` mode, after a walk:
  - **S05** as `p-none`: `GET /api/knowledge/digests/{id}/content` → 404 for the digest over the fixture
    collection; `GET /api/memory/bundle` and the pull manifest → no item citing a `B/` file; pull manifest →
    no SharePoint package, old package URL → 403. Positive control `p-full`.
  - **S29** with `approval_policy: auto`, `min_distinct_users: 2`: two personas (`p-full`, `p-disabled`) each get a
    chat session whose turn read `B/b-deal.docx` (seeded marks + `memory_signals` rows), the improvement agent runs:
    while one turn is unknown the proposal stays in review; after the marks exist it applies automatically, its
    revision's record lists `b-deal.docx`; `p-full` gets the item, `p-none` and `p-a-only` do not.
  - Agent memory owner/admin views: `GET /api/v1/agents/{id}/memories` and `/api/me/memory/notes` as a reader who
    cannot open `B/` omit the note; as a `surface=all` admin they show it.
  - `scripts/leak_matrix.py` persona results (`collection` and `document`) with the SharePoint profile.
  - `collection` mode: the same calls return today's answers (no filtering, auto-apply unchanged).

## 10. Delivery

- No migration (Q1 keeps the manifest inside the apply transaction; `0293_sharepoint_derived_content` stays unused
  unless sp-acl-impl-lead picks the per-proposal store).
- `changelog.d/sharepoint-derived-content.md` (Changed: derived content follows document access in `document` mode).
- `app/user_docs/`: the SharePoint access page gains a "Digests, memory and `agnes pull`" section.
- C4: no new component (helpers inside existing ones).
- PR description: Customer instance impact (all "no change" except: extra rows in `sp_content_dependencies` per
  digest generation, revision and agent note, and one `files_for` read per digest generation and per revision
  apply).

## 11. Review log

- Gemini (adversarial, 2026-10-13): ETag 304 before the package check (fixed in §6); recheck/withdrawal revisions
  inherit the target's record (§4); overlay rows have no `candidate` flag (§4, now filtered inside the overlay);
  admin bypass in the owner view and `none` records for typed notes (already in §5).
- Structural review (2026-10-13): `FileSet` without a `legacy` flag and one decoder (§2); one generic reader filter
  (§2); overlay filters its own rows instead of `sharepoint_access` importing `corporate_memory` (§4); each mode
  check behind one owner (`_manifest_blocks_auto`, `servable`, `_digest_plan`) and no query in `collection` mode
  (§3, §4, §6); packaging rebuild by an explicit flag, not a fingerprint prefix (§6); `_in_budget_ids` reuses the
  spawn path (§5); `proposal_dependencies.py` with a dispatch table (§4).
- Laptop sessions and session-less notes (Tomáš, 2026-10-14, option B): evidence with `source='analyst'` resolves to
  no files, and a note written without a chat session records `none`, so both are delivered as today, like tables
  (N8 legacy). The server cannot see which SharePoint files a laptop session read; the residual risk and the future
  fix (a memory-signal tool that carries the session id) are tracked in #4063. Other unrecognised evidence stays
  unknown.
