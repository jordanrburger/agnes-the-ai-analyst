# Brain Pages after the direction review — design

Amends `2026-11-25-brain-pages-written-for-people-design.md` after the
direction review on keboola/agnes-the-ai-analyst#8211 (2026-11-25). Where the
two disagree, this one wins. Decided with the Brain domain owner on 2026-11-26.

## Part 1 — for people

### What changes

- **A Brain is a memory domain, plus Company.** Admins already create memory
  domains and share them with groups; each shared domain is a Brain with its
  own Brain Space. Company holds what reaches everyone. No more combined
  Spaces such as "Brain · Finance, Sales".
- **A fact meant for two teams shows in both Brains.** The memory item stays
  the one truth; both pages are written from it, and a correction on either
  page fixes the item and both pages.
- **Access comes from the Brain, live.** Losing access to a Brain closes its
  pages at once, not after the next sync.
- **Brain pages live apart from ordinary artifacts.** They have their own list
  under the Brain menu, search labels them, and agents can read them with the
  rights of the person they work for.
- **The source card shows quotes only to Domain Owners and admins.** Other readers
  see who said it and when.
- **Pages are Markdown.** Same look and same source dots as today; agents read
  them with the tools they already use for documents.
- **Smaller first release.** The Opus audit runs only when an admin starts it,
  and links between twin pages are gone. Restructuring and the minimum page
  size stay: a page needs a reason to visit, and a single item gets its own
  page only when it is a whole procedure.

### Not in this change

Filing facts nobody has placed yet, delivering pages to agents at the start
of a task, measuring usefulness, expiry for knowledge that changes, rewriting
only the changed part of a page, and erasure when a person leaves. Each comes
in a later PR.

### Done when

On brain-lab, after a reset and rebuild: every review point is checked live
(quotes hidden from a plain reader, pages absent from the ordinary list and
search, hidden when the switch is off, access gone the moment a grant is
removed, one Space per Brain, a two-domain fact in both Brains, an agent
reading a page, Markdown pages with working source dots), and a new walkthrough
video shows it.

## Part 2 — for agents

Branch `mj/brain-pages`, rebased on main 2026-11-26; migrations are
`0674_brain_pages` and `0675_brain_pages_for_people`, and this change adds
`0676_brain_pages_brains`. Switch `brain_pages` stays the only switch.

### Terms

- **Brain**: where a Brain Page lives and who may read it. Two kinds:
  **Company** (key `everyone`) and a **domain Brain** (key `domain:<memory
  domain id>`). A memory domain is a Brain only while it has at least one
  group grant and no everyone grant; a domain shared with everyone feeds
  Company.
- **Brain key**: the `audience_key` stored on `brain_areas`; it now holds a
  Brain key instead of `groups:<ids>`.

### 1. Brains (review points 5 and 7)

- `audience.py`: `Audience` gains `domain_id: str | None` (None for Company).
  New `brains_of(item, sharing) -> list[Audience]` replaces `audience_of` /
  `checked_audience` for placement:
  - item reaches everyone (`describe` → everyone, not narrowed) → `[Company]`;
  - otherwise, for each domain `d` of the item that is a Brain: include
    Brain `d` when the item's scope is `all`, or when its scope is
    `group:<g>` and `d`'s grant groups are exactly `{g}`;
  - an item with no domain and a group scope, an admins-only or narrowed
    item → `[]` (stays out; the filing rule is a later PR);
  - the SharePoint check stays as today (a blocked or unknown file → `[]`,
    unknown counted as unchecked).
  Every reader of Brain `d` receives the item: its reach is the union of its
  domains' groups, which contains `d`'s groups.
- `sharing.py`: revert the Everyone-carrier change (`everyone_group_id`,
  `carrier_group_id`). Keep `group_ids` on `SharedWith`. A domain granted to
  the Everyone group is a domain Brain for that group.
- Naming: Space titles `Brain · Company` and `Brain · <domain name>`; a
  domain Brain's page title keeps the ` · <domain name>` suffix; Company
  pages have none. Slugs keep a tag of the Brain key.
- Data (0667): `brain_assignments` primary key becomes
  `(audience_key, item_id)` (add the column, backfill from the topic's area,
  swap the key). Reset (`{"reset": true}`) still clears everything, so the
  live rebuild starts clean.
- Every caller that compared `audience.key` with one item reach
  (`sync.page_urls_for_items`, `panel.fits_panel`, `audience.item_in_reach`,
  `proposal_in_reach`, the build's out-of-reach check) asks "is this item in
  this Brain" via `brains_of`.
- `page_urls_for_items(item_ids, subject)` returns, per item, the first page
  the subject may read (domain Brains before Company).

### 2. Protected origin (point 2)

- `origin = "brain"` joins the origin values (`app/api/artifacts_models.py`).
  `ArtifactsService.create` takes a keyword-only `system_origin: str | None`;
  it is accepted only when it is `"brain"` and the actor is the Brain user,
  otherwise `ArtifactError("origin_not_allowed", 403)`. No request model
  exposes it.
- Archive import: `transfer._check_origin` refuses `"brain"`
  (`origin_not_allowed`).
- 0667 backfills `origin = 'brain'` for artifacts owned by the Brain user.
- One helper `is_brain_artifact(artifact) -> bool` (`origin == "brain"`,
  in `app/auth/system_users.py` next to `owned_by_brain`, which goes)
  replaces `owned_by_brain` and every email check (`app/artifacts/access.py`,
  `src/artifacts/content_access.py`, `app/api/brain_pages.py`,
  `app/api/artifacts.py` `is_brain`, `src/brain_pages/entities.py`,
  `src/brain_pages/comments.py`, `src/artifacts/service.py` comment hook).
  Origin classifies; it grants nothing.
- The public `brain` keyword is dropped from new versions.

### 3. Its own list, labelled search, off means hidden (point 3)

- `ArtifactsPgRepository._list_view_where`: without an `origin` filter add
  `p.origin <> 'brain'`; with `origin=brain` return only Brain artifacts the
  caller may read (section 4) and nothing while `brain_pages` is off. Same in
  `review_view`. `_list_filters` accepts `origin=brain` without the
  `confluence_import` gate.
- Brain menu → `/artifacts?origin=brain`; `railActive` matches `origin=brain`
  (drop `keyword`/`topic`). The React list keeps the param.
- Global search (`app/web/static/js/global_search.js`): a second request
  `origin=brain&q=…&limit=5` while `can.brain_pages`, shown as its own group
  "Brain" with `where: "Brain page"`.
- Previews: `previews.enqueue_after_publish` and the preview sweep skip
  `origin = 'brain'`. Embeddings stay as they are (indexed under better
  search).

### 4. Live access from the Brain (point 4)

- New `src/brain_pages/access.py`:
  - `brain_key_of(artifact_id) -> str | None` (a page via its topic's area, a
    Space via its home area);
  - `brain_read(subject, brain_key) -> bool`: Company → any existing person,
    or an agent principal with at least one person behind it; domain Brain
    `d` → `d` in `audience_for(subject).domain_ids`, or `domain_ids is None`
    (admin reach). Agents get their memory-domain intersection this way
    (point 6);
  - `readable_brain_ids(subject) -> frozenset[str]` for list and batch paths.
- `app/artifacts/access.py`: for a Brain artifact, `effective_level` returns
  `"read"` when `brain_read` holds (the Brain user keeps its owner level),
  else no access; off → 404 as today. The same rule in `effective_levels`,
  `locked_level_reader` and `readable_artifact_ids`, and the list SQL takes
  `readable_brain_ids` as a bound id array (`p.id = ANY(:brain_ids)`) for
  Brain rows instead of grants.
- `Publisher._share` stops copying grants: Brain artifacts are
  `instance_audience = "shared"` with no grants (it removes any it finds).
- A memory-domain grant change (`app/api/access.py` create and delete,
  `library_sharing.set_shares` for `memory_domain`) bumps `share_generation`
  of that Brain's artifacts in the same request
  (`brain_pages.access.close_tokens(domain_id)`), then queues the sync as
  today.
- Old versions: a Brain page's earlier version is readable by a reader only
  when none of its items is retired without a successor (no active item with
  `replaces_item_id` = that item); otherwise Domain Owners of the Brain's domain
  (Company: any Domain Owner) and admins only. Applies to the versions API and the
  reader host's `/versions` and `/v/{n}`.

### 5. Agents (point 6)

- Remove `_brain_artifact_ids` from `src/agent_scope_intersection.py`; agent
  reach for Brain artifacts is `brain_read(principal, key)` from section 4.
  Agents never edit them (`content_access` stays). The Brain identity alone
  publishes.

### 6. Source card (point 1)

- `cards.source_card`: `their_words` only when the caller curates the item
  or is an admin; other readers get `who` and `when`. `conversation_url`
  stays as gated today. The card in the viewer shows "who · when" without a
  quote.

### 7. Markdown pages and provenance

- `render.py` writes Markdown only, no spans and no CSS: `# Title`,
  `**In short:** …`, `## heading`, paragraphs; `publish` sends
  `{"markdown": md}`. The record keeps per sentence `text`, `item_ids` and
  `section` (index of its section; `-1` for In short) in
  `brain_page_state.sentences`, per revision, with `items` → revision as
  today. That is the provenance: artifact, revision, section, sentence, item
  revision; nothing goes into artifact `properties`.
- New route `GET /api/brain-pages/pages/{artifact_id}/sentences?revision=n`
  → `{sentences: [{id, text}]}` in page order, same access as the page.
- Viewer: on a Brain artifact it fetches that list and sends
  `{type: "pub-bp-report", sentences}` to the frame; `review-helper.js`
  finds each sentence's text in the rendered document (whitespace-normalised
  text nodes, in order, occurrence-aware), keeps a Range per sentence and
  reports `pub-bp-marks` from the Range rects. `[data-bp]` spans still work
  for pages published before this change.
- `PAGE_FORMAT` bumps, so every page republishes once.

### 8. Smaller first release

- Weekly audit: remove the scheduler entry; the job stays and runs with
  `agnes admin jobs enqueue brain-pages-audit`.
- Twin links: removed from build, render, fingerprint, tests and docs.
- Restructuring and `MIN_PAGE_ITEMS = 3` stay. A topic with fewer items
  keeps its own page when one of its items is a procedure: its statement has
  at least 3 numbered or bulleted steps, or at least 600 characters.
- Suggestions panel: unchanged in this PR (it already decides through the
  Review queue's own route); noted in the PR as a view of that queue.

### 9. Surfaces and docs

Changelog fragment, `GLOSSARY.md` (Brain, Brain Space, Brain Page),
`docs/corporate-memory-v2.md`, `docs/artifacts.md` (origin `brain`, list
exclusion, live access), `docs/api-reference.md` (sentences route, origin
filter), `docs/feature-flags.md` and the switch text (no weekly audit),
`docs/jobs-classification.md`, user docs, C4 worker component text.

### 10. Verification on brain-lab

Merge into `mj/brain-lab` (with a brain-lab join revision for 0667), deploy,
reset, sync, settle. Check each review point live as Anna (non-admin) and as
admin, plus an agent run; record the walkthrough video after.

### Left to the builder

Exact Range matching code, wording of the "Brain" search group, how the
backfill picks the area for an assignment row.
