# Brain pages: company memory as artifacts people read and comment on

Design, 24 Nov 2026. Owner: Matyáš Jirát. Status: for approval.

## Terms

- **Brain space**: one artifact space per instance, named "Brain", owned by the system identity *Agnes Brain*. It is the only place people read and fix company memory.
- **Area**: one artifact inside the Brain space, for one part of the business (for example Finance, Operations). Agnes creates areas.
- **Topic page**: one page inside an area, for one subject (for example "Active subscribers").
- **Statement**: one section of a topic page. One statement shows exactly one memory item, word for word.
- **Summary**: at most 3 lines at the top of a topic page, written by Agnes and marked as a summary.
- **Suggested change**: a change to a statement that waits for approval, shown next to the statement to the people who may decide it.
- **Domain Owner**: a person a super admin grants curation of a memory domain. Without being an admin, they approve or reject memory changes for that domain and retire its items. Admins can do the same in every domain. This role exists today; Domain Owners work on the Review page in Brain now.

---

# Part 1: for people

## What changes

Company memory becomes a set of readable pages. People read the knowledge there, fix it there, and approve changes there. Memory items stay the truth behind the pages, so the checks, group access and delivery to sessions keep working as today.

## How it looks

- **Brain** (space): the home page lists the areas, the latest changes and the open suggested changes.
- **Area** (artifact, for example Finance): an overview with what the area covers and its pages.
- **Topic page**: a summary of at most 3 lines, then the statements, then "What changed" and "Sources". Every statement shows who taught it, when, and their own words.

## How knowledge gets in and gets fixed

1. **From conversations**, as today: Agnes finds what people teach or correct, stores it as memory, and the page updates.
2. **From the page**: a comment on a statement means "this is wrong or incomplete". A person can also suggest new text for a statement. Agnes picks it up within minutes, checks it like any other correction, and answers in the comment thread.
3. **Approval works as today.** With review, a Domain Owner of the area (or an admin) accepts or rejects the suggested change next to the statement. With auto, the change applies after the checks.
4. **Structure is Agnes's job.** Agnes decides the areas and pages from the conversations. People steer it with a comment on the Brain home page or an area overview ("Pricing should be its own area"). Agnes never renames, splits or merges a page silently: every move is listed, and the old page points to the new one.
5. **A page never shows more than a person's sessions would get.** Knowledge for one group lives in pages only that group can open.

## Decided

- Memory items stay the truth; pages are the only place people use.
- Agnes designs the structure from conversations.
- Statements word for word, plus a summary of at most 3 lines. No free prose for now.
- No knowledge graph for now.
- Pages show who taught each statement, when, and their own words. The conversation link shows only to people who may read it today.
- Only Agnes publishes the pages. People suggest text, which goes through the normal checks and approval.

## Not in this design

- Pages written as free prose (possible follow-up).
- The knowledge graph.
- Moving the truth into the pages.

---

# Part 2: for agents

## Intent

Make company memory legible and steerable by people, in the place they already read documents, without weakening the memory loop (checks, approval, scopes, delivery). Success: a non-admin person fixes a statement with a comment, and a second non-admin person gets the fixed answer in a new session within the Brain's speed target (about three minutes), with the page showing the change and its source.

## Goals

1. Every active company memory item a person may receive is visible on exactly one topic page they can open (except items gated per person, see section 1).
2. A comment or a suggested text on a statement reaches the memory loop as a signal about that item within minutes.
3. Suggested changes that fit a statement are decided on the page; the Review page stays for the rest.
4. Structure (areas, pages) is created and maintained by Agnes, stable for readers.

## Non-goals

- No knowledge graph extraction (WS7's `extract_graph` and `write_brain_record` stay on the experiment branch).
- No prose pages.
- No change to how sessions receive memory (`delivery.py` stays the delivery path).
- No personal memory (Memory Notes) on these pages.

## Anti-goals (would make it a failure even if it works)

- A page shows a person an item they may not receive (access leak).
- Text on a page that no memory item backs (except the marked summary).
- Unapproved text visible to readers.
- Pages that move, split or rename without notice, so links and bookmarks break.
- Two places to fix the same knowledge.

## Constraints

- Rules in `.claude/rules/brain.md` (speed, reach, measure, same judge) and `CLAUDE.md` (Postgres-only new state, rule 4; live config, rule 5; artifact versions only through `ArtifactsService`, rule 12; glossary words, rule 17).
- Artifact pages share their artifact's permissions (`src/artifacts/pages.py`); pages have no grants of their own.
- Who receives an item: scope (`all` / `group:<id>`, `src/corporate_memory/scope.py`), the groups its memory domains are shared with (`delivery.admits`, `domain_items.items_in_domain`), and, when SharePoint access is on, per-person source readability (`sharepoint_access.manifest.readable_memory_items`).
- Only artifact Editors publish (`ArtifactsService.submit_version`, `service.py:1916`); a stale base is refused (`409 base_not_head`).
- Artifacts have no "suggested edit" concept today; proposed versions became comments (migration 0161).
- Approval: `approval_policy` `review` (default) or `auto` (`policy.py` `policy_decision`); Domain Owners hold `memory_domain_curation`; Decision Owners and business-owner routing as in `docs/corporate-memory-v2.md`.

## Approaches considered

1. **Statements only, written by code** (WS7). Traceable and cheap; reads like a list.
2. **Prose written by Agnes** (like knowledge digests). Reads well; drifts from items, hard to route a comment to one item, costly. Rejected for now: the link to the original messages matters most.
3. **Statements plus a summary of at most 3 lines (chosen).** Statements keep one-to-one traceability for comments; the summary helps people orient.

Separately, on where the truth lives: **pages as the store** was rejected because checks, scopes, ranking and delivery would need rebuilding around page sections. **Items stay the store, pages are the only human surface** was chosen.

## Design

### 1. Structure model

- **Brain space**: one space per instance, owned by the system identity `brain@system.local` ("Agnes Brain"); created on first sync (WS7: `ensure_brain_user`, `_create_space`). Home page generated from areas and recent changes.
- **Area artifact** per (area, audience). *Call (builder check):* a page never shows more than a session would receive. The audience of an item is the full delivery rule above, not only its scope. Items are bucketed by audience; each bucket of an area is one artifact shared exactly with that audience (the everyone bucket uses `instance_audience="everyone"`). Sharing is recomputed when a domain's sharing or an item's domains change.
  - Items gated per person by SharePoint readability stay off shared pages; they remain in the admin list. Goal 1 holds for the rest.
  - *Call (planning):* items whose audience cannot be expressed as a union of groups (`SharedWith.narrowed_by`, a group scope that narrows its domains' groups, or `admins_only`) stay off shared pages too.
  - Areas are separate from memory domains: areas group by subject for readers, domains decide who receives. One area can span several audience artifacts.
  - The Brain home page shows only areas, changes and counts the reader's audiences allow (generated per audience, or a list of links that artifact permissions filter). Builder's call which.
- **Topic page** per topic inside its area artifact (pages, switch `artifact_knowledge_spaces`).
- **State** (Postgres-only, new tables, Alembic revision): areas, topics, the item → topic assignment with the statement's stable section id, and restructure history. WS7 kept assignments in artifact properties (`brain-items`); a table is needed now because comments must resolve section → item and restructures must keep history.

### 2. Assignment (Agnes decides the structure)

- New or changed items get an area and a topic from the memory extractor model, as in WS7 (`_assign`, `ASSIGN_SCHEMA`), now with areas as a second level.
- Inputs: the item, the existing areas and topics with their item counts, and open structure requests (comments on the Brain home page or an area overview).
- Stability rules:
  - an assigned item keeps its topic unless a restructure is applied;
  - a new area needs at least N topics (builder's call, start with 3) before it gets its own artifact; until then its topics live in area "General";
  - a restructure (rename, split, merge, move) applies without approval, because structure carries no knowledge; it is listed in "What changed" on the overview, the old page keeps a pointer to the new one, and an admin can revert it. *Call (builder check).* Anyone who can comment on the home page or an overview can request a restructure; Agnes decides.

### 3. Rendering

- Statement = one memory item, word for word.
- Sources (decided, Q1 = a): every reader sees the name, the date and the person's own words. The link to the conversation shows only to the session owner and transcript readers, as `evidence_links.conversation_url` does today. *Call (planning):* that URL depends on the viewer, so a published page cannot embed it; the page links to a Brain route that checks the viewer at click time and redirects or refuses. Excerpts from sessions marked sensitive or private are never shown (they do not reach memory today; the builder confirms this still holds).
- Summary: at most 3 lines, regenerated only when the page's statements change; marked as written by Agnes. Enforced in the prompt and by truncation.
- "What changed": replaced and retired items, with the correction's source. Fix the WS7 gap: an `update` that supersedes a statement moves the old text to "What changed" (WS7 showed CSAT 4.2 and 4.5 both as current because the improvement step created a new item instead of an update).
- Publishing goes through `ArtifactsService` as the system identity; unchanged pages are not republished.

### 4. Comments and suggested text become signals

- **Comment on a statement** (passage comment anchored inside one statement section) → a signal about that item. Reuse the item-report path: `src/corporate_memory/item_reports.py` `report_item` records an `item_report` signal (`user_corrected`, confirmed by the user) and calls `enqueue_direct_improvement()`, which skips the hourly wait. The comment's thread id is stored on the signal so the outcome can be posted back.
- **Suggested text** (decided, Q2 = B): only the system identity publishes Brain artifacts. People never edit a statement; they propose replacement text for it (a comment carrying the new statement). It becomes a signal like any comment and goes through checks and `approval_policy` as today. Under review, a Domain Owner or admin decides it in the Domain Owner panel (section 5); a Domain Owner who wrote it may approve it there in one step, as they could on the Review page today. No direct publish by people, so no text without an item and no `409 base_not_head` clash with Agnes's republish.
- **Comment on a page** (document comment, or not anchored in one statement) → an `explicit_capture`-like signal with the topic as context.
- **Comment on the Brain home page or an area overview** → a structure request for the assignment step (section 2), not a memory signal.
- Signal shape (*call, planning*): reuse `report_item` with new keyword arguments `capture_id="artcomment:<thread_id>"` and `source_ref=<thread_id>`, so the improvement agent sees an ordinary item report and the outcome can be found by capture id. Hook: comment creation already calls `notify_changed(…, "comment")` (`service.py` ~3626). Add a handler for artifacts owned by the Brain system identity that records the signal. Rate limits: reuse `REPORTS_PER_DAY` semantics or a per-person cap.
- The signal keeps the commenter as the person, so reach and conflict rules apply as for any correction.

### 5. Closing the loop on the page

- When the proposal from a comment is decided, Agnes replies in the thread (what changed, or why not) and sets the thread to `addressed` (with `addressed_in_version`) or `dismissed` with a note.
- With `approval_policy: review`, a pending proposal is **not** page content. *Call (builder check):* it shows only to the people who may decide it (the item's Domain Owners and admins), as a Domain Owner panel next to the statement, with Accept and Reject. This needs new UI. Proposals that do not fit a statement (new items with a narrower audience, scope widening, admin-only proposals, proposals passed to Decision Owners) stay on the Review page.
- Accept/Reject call the existing proposal decision (`review.decide()`), with its domain checks.

### 6. Delivery and search

- Unchanged: sessions get items through `delivery.py` and `knowledge_search`.
- Add: sessions and agents can open the page behind an item (link from the item), so an answer can cite the page. The WS7 session hint (`km_brain.md`, MCP instructions) is optional, builder's call.

### 7. Rollout

- Behind one rollout switch for the whole capability, off by default.
- The Learned and Review pages in Brain stay; people are pointed to the Brain space.

## Decisions from the review

- **Q1 (a):** sources show name, date and own words to every reader; the conversation link only to those who may read it today.
- **Q2 (B):** only Agnes publishes; people propose text that goes through the normal checks and approval.
- Builder check calls (marked *Call* above): the full delivery rule decides page audience; suggestions are visible only to deciders; restructures need no approval; speed is measured as two numbers.

## What is left to the builder

- Exact Postgres schema for areas, topics, assignments and restructure history.
- Naming and linking of audience artifacts of one area.
- Minimum topics per area before its own artifact.
- UI form of the Domain Owner panel and of "suggest text".
- Migration of existing memory items into pages on first run (batching, cost cap).

## How we will know it works

Reuse the Brain evaluator (`scripts/eval/run_eval`, runbook `docs/eval/company-brain-evaluator-runbook.md`) and the WS7 synthetic company:

1. A non-admin comments on a statement; a second non-admin gets the fixed answer in a new session. *Call (builder check):* two numbers, because review puts a person in the loop: with `auto`, comment to answer (target about three minutes); with `review`, comment to suggestion ready for the Domain Owner, plus accept to answer (each about three minutes). Corrections that `policy_decision` routes to a person even under `auto` are reported separately.
2. Share of items visible on exactly one page; zero items visible to a person outside their audience.
3. Readers can find the right page from the space home in a hand test.
4. Cost per comment that ends in a right answer.
