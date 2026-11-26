# Brain Pages written for people — design

Supersedes the page layout and page content of
`2026-11-24-brain-pages-design.md`. Who sees what, the jobs, comments becoming
memory signals and the Domain Owner panel stay as that design describes them,
except where this one says otherwise.

## Part 1 — for people

### Why

The first Brain pages copied memory items word for word: machine headings,
near-duplicates, one fact per page, `Sources: [S1]. Last changed … Memory item
mem_…` under every statement, and link lists whose links did not open. Nobody
reads that. Brain Pages should read like a colleague wrote them, and the memory
behind each sentence should stay out of sight until someone asks for it.

### Terms

- **Group**, **Role**, **Memory Domain**, **Memory Scope**, **Domain Owner**,
  **Decision Owner**: as in the glossary today.
- **Reach**: the people a memory item reaches in a conversation: everyone, or
  certain groups. It follows from the item's scope and its domain's sharing
  (admin pages already show it as "Reaches").
- **Brain Space**: one Space per reach. "Brain" holds what reaches everyone;
  "Brain · Finance" what reaches only the Finance group. A person sees the
  Brain Space of every reach they belong to.
- **Brain Page**: one artifact about one subject, written by Agnes for people,
  from at least 3 memory items. Brain Pages are grouped inside their Brain
  Space's index, by memory domain where one fits, otherwise by a group name
  Agnes picks.
- **Source note**: a small marker in the margin next to a sentence. Clicking
  it opens a card with the memory behind that sentence.

### What a reader sees

```
Brain menu ──> Artifacts, filtered to Brain
                 └─ Brain  (Space: index grouped Finance · Operations · …)
                      └─ MRR  (Brain Page)

  MRR                                                   tag: Agnes Brain
  In short: MRR is reported from finance.mrr_monthly, already in EUR.

  Where MRR comes from
  MRR is stored in finance.mrr_monthly, already converted to EUR   •
  at the month-end rate, so it must not be converted again. For    •
  daily trends use finance.revenue_daily instead.
                                ┌───────────────────────────────┐
                                │ From memory · 2 sources        │
                                │ Nils Eriksen, 19 Nov: "All…"   │
                                │ Farid Nasser, 19 Nov: "…do not │
                                │ convert it again"              │
                                │ Open conversation              │
                                └───────────────────────────────┘
```

- Plain prose about one subject, with a short "In short" at the top.
- Tables, data sources, skills and artifacts the memory names are links,
  only when Agnes finds them; nothing is invented.
- Where two people say different things, the page says so and who said what.
  When that is settled, the page is rewritten.
- No ids, no source lines, no history in the text. Earlier wording is in the
  artifact's versions. "Written by Agnes" is the artifact's tag.
- Any comment, on a sentence or on the page, goes to Agnes, which decides what
  it is: a correction of the memory behind it, new knowledge, or a request to
  reorganise. People never pick a comment type.

### What Agnes does on its own

- Sonnet writes each page, and Sonnet checks every sentence against the
  memory behind it. A sentence the memory does not back is replaced by the
  memory item's own wording.
- A page is rewritten only when its memory changes, or when the page format
  changes.
- Every week a stronger model (Opus) re-reads a sample of pages against their
  memory. The error rate shows in the Brain metrics, and a page with problems
  is rewritten.
- Subjects with fewer than 3 facts fold into the nearest broader page.
- Nothing is fixed by hand: the system builds and rebuilds everything.

### Not in this change

- No new controls for links outside the instance: Brain Pages get no public
  link, and the reader site already asks for a sign-in.
- No "What changed" section and no history in the source card.

### Done when

On the Brain test instance, all old Brain artifacts are trashed and the jobs
rebuild everything. Reading as Anna (a non-admin analyst): the Brain menu leads
to her Brain Space, a page answers what someone at the company would come for
in words they would use, the source card helps instead of cluttering, links
open, and a comment on a wrong sentence comes back as a corrected page and a
reply.

## Part 2 — for agents

Branch `mj/brain-pages` (PR keboola/agnes-the-ai-analyst#8211), worktree
`.claude/worktrees/brain-pages`. Rollout switch `brain_pages` stays the only
switch. Everything below is Postgres-only.

### 1. Structure: Spaces of artifacts, no Area or home artifacts

- One Space artifact per reach, title `Brain` (everyone) or `Brain · <group
  names>`, owned by Agnes Brain, shared exactly like the reach today
  (`audience.py` keeps computing it; rename "audience" to "reach" in user-facing
  text only, code names may stay).
- The Space uses the automatic index of `artifact_space_reader`
  (`PUT /api/artifacts/{id}/space-curation`: complete ordered member array,
  `base_revision`/`base_incarnation`, flat groups, `index_layout: "list"`).
  Members are the reach's Brain Page artifacts; groups are the area titles.
  Write curation through the same service the route uses, as Agnes Brain.
- Each Brain Page is its own single-document artifact: its home page is the
  page, with no sub-pages. It is published as HTML with a Markdown companion
  (`html` + `markdown_source`), shared like its Space. Comments anchor on its
  home page as on any artifact. Drop area artifacts, topic pages inside area
  artifacts, the authored home and its "Open suggestions" count. (Builder's
  call, made in review.)
- The Domain Owner panel ("Suggested changes") stays in the side panel of each
  Brain Page, keyed by the page artifact instead of an area page id. The
  Space shows no count. (Call made in review.)
- Data: `brain_areas` keeps `slug`, `title`, `audience_key` and becomes the
  group list (its `artifact_id` unused for new rows); `brain_topics` gains
  `artifact_id` (the Brain Page). New Alembic revision on top of
  `0674_brain_pages`. The brain-lab branch then needs one more join revision.
- Every Brain Space and Brain Page gets the public Tag `brain`: a keyword of
  the served version, which everyone who can read it sees (not the private
  per-person label API). The owner shows as Agnes Brain. (Call made in review:
  a public Tag is the only artifact label others see.)

### 1b. The same subject in two reaches

- A Brain Space holds only the facts of its own reach, so a fact is never
  shown to people it does not reach. When a subject (same topic slug) has a
  page in the everyone Space and in a group's Space, the group page links to
  its twin in a line under "In short" ("What everyone knows about MRR").
  (Decided by the domain owner: link, don't duplicate.) The everyone page does
  not link back: a page is the same for every reader, so a "Finance has more
  on MRR" line would tell everyone that Finance-only knowledge exists. A
  Finance reader finds both pages in the Brain list. (Builder's call.)

### 2. Topic sizes

- After assignment, a topic with fewer than 3 active items for its reach is
  folded into the nearest topic of the same group (assignment prompt rule plus
  a deterministic post-pass; a moved topic keeps its `moved_to_topic_id`
  pointer). A group whose items total fewer than 3 folds into `general`.

### 3. Writing a page

- New `src/brain_pages/write.py`. Input: topic title, the items (id, title,
  statement, disputed flag and the conflicting item), and linkable entities
  found in the statements. Output JSON:
  `{in_short, sections: [{heading, paragraphs: [{sentences: [{text, item_ids}]}]}]}`.
  Every sentence names at least one item id from the input; a sentence naming
  none, or an unknown id, is dropped.
- Check pass, `src/brain_pages/check.py`: one call per page lists the sentences
  with their items and returns the sentences the items do not back. Each of
  those is replaced by its first item's statement, verbatim.
- Models: purposes `brain_pages_write` and `brain_pages_check` under workload
  `corporate_memory`, on a new live setting `corporate_memory_v2.brain_pages_model`
  (an `instance.yaml` key, read on every call; default the instance's Sonnet
  model). Register it with the config guards and the server-settings layout.
- Disagreement: disputed items and items in an open conflict are written as
  "X says …; Y says …". Resolving the conflict changes the items, which
  changes the fingerprint and rewrites the page.
- Links: resolve names in statements to catalog tables, data sources, skills
  and artifacts with existing lookups; link to the app URL with
  `target="_blank"`. Unresolved names stay plain text. The writer gets the
  resolved list and may only link those.
- Remove from the page: the Sources table, per-section `Sources:` lines,
  "What changed", "Summary written by Agnes", item ids. Keep `In short`
  (at most 3 sentences).
- Fingerprint: add a `PAGE_FORMAT` version to the topic value in
  `build.py::_topic_page`, so a format change republishes every page on the
  next sync without `full`.
- Cost: rewrite only when the fingerprint changes. Log spend per purpose.

### 4. Source notes

- The HTML page wraps each sentence in
  `<span data-bp="<sentence id>">`; sentence ids are opaque (`bs_` + hash of page
  id and sentence text). No item ids, names or dates appear in the page.
- `brain_page_state` gains `sentences` (JSONB: sentence id -> item ids), kept
  per published revision, so a comment on an older revision still maps to the
  items behind the sentence it quoted. (Call made in review.)
- Published HTML is served as stored (rich inline HTML and scripts are
  supported in the reading frame), so `data-bp` spans survive. The builder
  confirms that the frame bridge can report their positions before building
  the margin; if it cannot, fall back to anchoring cards on sentence text.
- New route `GET /api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}`
  returns the card for the caller: `{sources: [{who, when, their_words,
  conversation_url|null}], review_url|null}`. Same access rules as the evidence
  route today (receives the item, may open the conversation, Domain Owner or admin
  for `review_url`); 404 when the caller may not read the page. Declare its
  audit posture, add it to `docs/api-reference.md`, the CLI and MCP surfaces or
  a reasoned `_EXEMPT`, and the smoke file.
- Viewer: for Brain artifacts (`brain_page: true` on the artifact detail
  response), the reading frame reports the positions of `[data-bp]` spans
  through the existing frame bridge used for comment highlights; the viewer
  draws a margin dot per sentence and opens a card (React, from the route
  above) on click. Read `web/src/patterns/README.md` and reuse the comment
  margin's pattern. Nothing new on the reader site.

### 5. Comments

- Drop the link kinds `statement`/`page`/`structure` as chosen by where the
  comment was made. Every new comment on a Brain Space or Brain Page goes
  through one classifier call (purpose `brain_pages_comment`, background model)
  with the comment, the quoted sentence if any, and the page's items:
  `{kind: correction|new_knowledge|structure|none, item_ids}`. A correction
  becomes an `item_report` signal per named item; new knowledge an
  `explicit_capture` signal; structure the existing structure request; none
  gets no signal and no reply.
- A passage comment's quote is mapped to sentence ids by text, then to items;
  that list is given to the classifier as the likely items.
- Settle, replies, daily cap and trust rules stay as they are.

### 6. Brain menu

- While `brain_pages` is on, the Brain rail item opens `/artifacts?keyword=brain`
  (`web/src/chrome/AppRail.tsx`, `railActive.ts`). Off: unchanged.

### 7. Brain test instance

- A `{"reset": true}` payload of `brain-pages-sync` trashes (not purges)
  every artifact owned by `brain@system.local`, both the first experiment's
  and the current ones, and forgets all Brain state; no SQL by hand. Leave
  `brain_artifacts` off. (Call made in review: one path does both.)
- Merge `mj/brain-pages` into `mj/brain-lab`, deploy, run `brain-pages-sync`
  then `brain-pages-settle`.

### 8. Validation

- Unit and Postgres tests for: writer output handling (dropped sentences,
  unknown ids), check-pass replacement, fingerprint with `PAGE_FORMAT`, topic
  folding, the sentence route's access matrix, comment classification routing.
- Live, as Anna in Chrome on the Brain test instance: Brain menu → list → her
  Brain Space → a page in each of 3 groups. For each, judge whether a person
  at the company would get their answer, in their words, without ids or
  clutter; open source cards; open a table link; comment on a wrong sentence
  and follow it to the reply and the rewritten page. Fix in code and re-read
  until it passes. Report spend by purpose.

### 9. From the second review (Codex), adopted

- Filter: the list filter for published Tags is `keyword=brain`, not `tag=`
  (`tag` filters personal labels, `app/api/artifacts.py:629-645`). The Brain
  menu opens `/artifacts?keyword=brain`.
- Space curation needs `home_mode="index"`, both Space switches, the
  revision/incarnation handshake and at most 1,000 members
  (`src/artifacts/spaces.py:26`, `:272-312`).
- Access: apply the reach filter (`audience.py`: narrowed and SharePoint-gated
  items excluded) to conflicting items before they reach the writer. When a
  page's reach shrinks or it has no items left, trash the page artifact in the
  same sync, before any rewrite can fail or queue; removing a Space member
  alone leaves direct links open.
- The source-card route checks artifact access and the current item and
  evidence access for the revision it was asked about; the page bridge only
  sends a sentence id, and the server decides what the caller may see.
- The writer's output is structured data that the renderer escapes; the
  model never writes HTML.
- Every claim needs evidence: the title, "In short", headings and each
  sentence. The check also reports facts the writer left out and blended
  disagreements. When a page fails the check, publish a short attributed
  section per item instead of prose (the fallback), never a half-checked page.
- Comments: map a passage comment through the thread's own selector and
  version to the sentence ids of that revision (occurrence-aware, so repeated
  sentences do not collide). One comment can correct several items: store one
  link row per item (new table or a link-items column), route idempotently,
  and reply once with what changed and what did not.
- Budget: a page-format change rewrites every page. Rewrites run within the
  sync's per-run cap and continue on the next run; spend is logged per
  purpose.

### 10. Owner decisions after the second review

- Source notes stay one per sentence, as designed, to keep a very clear link
  to the source material. If live reading shows they clutter the page, they
  move to one per paragraph.
- Section headings stay subject headings, not questions.
- Pages publish automatically. A new job `brain-pages-audit` (weekly, and on
  demand) re-reads a sample of published pages against their memory items
  with a stronger model than the writer (the instance's Opus model, purpose
  `brain_pages_audit`): unsupported claims, dropped facts, blended
  disagreements. It stores per-page findings and an error rate per run, which
  the Brain metrics show (the ops export's daily tables). A page with findings
  is rewritten on the next sync.

### Left to the builder

Prompt wording, the exact card styling, the sentence-id hash, how many items
go into one writer call before splitting a page.
