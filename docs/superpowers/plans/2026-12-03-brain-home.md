# Brain home: one Brain UI behind `brain_home` (TEAG-3402)

Goal: show every person the Brain Agnes built for them and give agents the same
overview. Approved design: the Brain home work page and its clickable prototype
(`web/src/_mocks/BrainPrototype.stories.tsx`, untracked, read it for copy and
layout; never commit `web/src/_mocks/`). Everything new is behind one rollout
switch, `brain_home`, off by default; off means every Brain page behaves exactly
as on `main` today.

## Decided by the product owner (do not reopen)

- The knowledge graph is called **Map**: second in the menu, first among the parts.
- Every Brain page is on the parts map, for admins and everyone, under its part.
- The menu shows a count only on **Needs review**. No counts on memory, domains or anything else.
- Brain home keeps: a search, "Your Brain, part by part" (the parts map) and "Waiting for you". No "What Agnes remembers about you", no "New this week", no numbers line under the search.
- What the Brain learned and Brain Score are the pages that exist today, linked from the menu and the map unchanged. Brain Score shows to admins only.
- My memory drops "Company memory I get". Company memory shows the Brain pages (one per domain) above the facts.
- Data packages and skills appear on the map as links to the Library and the Marketplace.
- Decisions stay hidden (no menu, no map) for now. No "Topic" or "Business idea" page.
- A domain page shows where its knowledge comes from.
- Needs review shows a learned proposal as a small table (Now, Proposed, Stored in, From, Checked) with Approve, Edit, Reject.
- Admin › Brain comes in this PR: health tiles plus the same map with admin pages.

## Terms

- **Part**: a column of the map. Parts, in order: Conversations, Learning, Your Brain, Answers. A page belongs to exactly one part.
- **Registry**: `web/src/features/knowledge/brainPages.ts`, the one list of Brain pages. The menu and both maps are built from it.

## Work split (file ownership; do not edit another track's files)

### Track B: backend, switch, API, CLI, MCP

Files: `app/**`, `src/**`, `cli/**`, `tests/**`, `docs/**`, `app/user_docs/**`,
`GLOSSARY.md`, `changelog.d/brain-home.md`, `web/src/api/schema.d.ts` (regenerate only).

1. Switch `brain_home` in `app/switches.py`: purpose rollout, `issue` = this PR's number, introduced 2026-12-03, `config_keys=("features","brain_home")`, bool, default False, live, category product, editable. Description: what turns on (Brain home overview at `/knowledge`, the parts map, the new Brain menu, Admin › Brain, the reworked review, memory and domain pages, `/api/brain/overview`, `agnes brain overview`, MCP `brain_overview`), needs `knowledge` on, what off does.
2. Expose it: `"brain_home": bool(switch_value("brain_home"))` in the bootstrap `switches` dict (`app/web/spa.py`), and a guard `brain_home` in `GUARDS` + `NOT_FOUND_GUARDS` (knowledge on and brain_home on) for the new admin page.
3. `GET /api/brain/overview` (authenticated, self-scoped; admin block only for admins; audit posture read): what the caller's Brain holds, in the caller's reach — per part and page: id, label, href, a count with its noun where one exists (company memory facts that reach the caller, the caller's notes, metrics, terms, certified queries, Brain pages, domains), what waits on the caller (count), domains (name, href, facts, metrics). Admin block: totals across all people, Brain Score latest score and change when `brain_score` is on, conversations analysed. 404 `brain_home_disabled` when off. Reuse existing repositories/services; no new tables.
4. CLI `agnes brain overview` (scope auto, `--json`, human output by part) and MCP tool `brain_overview` (read-only), same payload; follow `command-ux.md` and `tests/test_mcp_tool_parity.py`.
5. Tests: basic coverage of the endpoint (on/off, scoping, admin block) using `shared_app`/`seeded_app`; switch registry test passes.
6. Docs: user doc page for the Brain (`app/user_docs/`), glossary entry for "Your Brain" (the overview) and "Brain part" if the glossary has no word, `.claude/rules/brain.md` gets the registry rule (see Track A), changelog fragment.
7. `pnpm --dir web gen:api` to regenerate `schema.d.ts`.

### Track A: registry, menu, Brain home, Admin › Brain

Files: `web/src/features/knowledge/brainPages.ts` (+ test), `web/src/features/knowledge/brainHome.tsx`, `web/src/features/knowledge/KnowledgeNav.tsx`, `web/src/routes/knowledge/index.tsx`, `web/src/routes/admin/brain.tsx`, `web/pages/admin.brain.json`, `app/web/admin_nav.py` (Admin › Brain entry only), `web/src/bootstrap.ts` (already has `brain_home`), `.claude/rules/brain.md`.

1. Registry: each page has id, label, href, part, one-line description, menu placement (`main` group, `stores` group or none), `adminOnly`, `available(bootstrap)` (the switches and `can` flags that gate the page today), the route paths it owns, and `hidden` with a reason (Decisions, Topics). Pages: Conversations (admin map: Session analysis); Learning: What the Brain learned (`/brain/learned`, `brain_learned` flag), Needs review (`/knowledge/review`), admin adds the Improvement lists; Your Brain: Map (`/knowledge/map`), My memory (`/settings/memory`), Company memory (`/knowledge/memory`, sub-pages Brain pages `/artifacts?origin=brain` when `can.brain_pages`, All facts `/knowledge/all`, Facts that reach you `/memory/items`), Semantic layer (`/knowledge/definitions`, `/semantic-layer/**`, sub-pages Metrics, Terms, Models, Certified queries), Data you can query (`/library?view=data`), Your skills (the Marketplace skills view), Documents (`/library?view=files`); admin adds Ontology, Knowledge digests, Semantic layer health, Semantic sources; Answers: Brain Score (`/knowledge/score/**`, admins). Domains come from `subjectsOf` at runtime (route `/knowledge/subjects/$subject`).
2. Guard test `brainPages.test.ts`: every route file under `web/src/routes/knowledge/**` and `web/src/routes/brain/**`, plus `/settings/memory`, `/memory/items`, `/admin/brain`, is owned by a registry page; every page that is not hidden is on the user or admin map; every `main`/`stores` menu page is on the map; a hidden page has a reason longer than ten characters.
3. Menu (only when `brain_home` on; off keeps today's menu byte for byte): group 1 Your Brain, Map, Needs review (the only count), What the Brain learned, Brain Score (admins); group 2 My memory, Company memory, Semantic layer; then "Your domains" with no counts. Built from the registry.
4. Brain home `/knowledge` when on (off keeps the redirect): `DetailPage` wide, title "Your Brain", subtitle saying what it is in one line. Sections: a search ("Ask what Agnes knows", examples from the caller's domains/metrics) that opens `/knowledge/all?q=…`; "Your Brain, part by part": per part a section of `IndexCardLink` cards (title, description, one quiet fact such as "214 facts" from `/api/brain/overview` when Track B's schema is in, otherwise none); "Waiting for you": up to three `useReviewItems` rows as `ListRow`s and a link to Needs review, or a calm empty line.
5. Admin › Brain `/admin/brain` (admin chrome, guard `brain_home`, admin nav entry next to the other Brain admin pages): `KpiTiles` health (Brain Score, waiting for a person, conversations analysed, Brain used in answers where Agnes already measures it) then the admin map.
6. `.claude/rules/brain.md`: a Brain page is added to the registry in the same PR; the menu and maps are generated from it; the guard test enforces it.

### Track C: review proposal, My memory, Company memory, domain sources

Files: `web/src/routes/knowledge/review.tsx`, `web/src/routes/settings/memory.tsx`, `web/src/routes/knowledge/memory.tsx`, `web/src/routes/knowledge/subjects/$subject.tsx`, new files under `web/src/features/knowledge/` prefixed `brainHome*` only (not `brainHome.tsx` or `brainHomeSwitch.ts`). The switch helper is `brainHomeOn(bootstrap)` in `web/src/features/knowledge/brainHomeSwitch.ts`.

All changes only when `brainHomeOn(bootstrap)`; off is unchanged.

1. Needs review: a learned memory proposal opens in the list's aside as a small table (rows: Now, Proposed, Stored in, From, Checked) with Approve, Edit, Reject, reusing the existing curator review actions (`curatorReview.tsx`, `memoryActions.tsx`); other item kinds keep their link.
2. My memory (`/settings/memory`): no "Company memory I get" link or section.
3. Company memory (`/knowledge/memory`): Brain pages (one card per domain Brain page, from the artifacts API with origin brain) above the facts when `can.brain_pages`; facts list unchanged.
4. Domain page: "Where its knowledge comes from": a small table built from the domain's memory items and definitions (Taught by, Picked up from, Approved by, Written up as (its Brain page), Who gets it), using data the existing APIs return.

## Rules for every track

- Read `CLAUDE.md`, `web/src/patterns/README.md`, `.claude/rules/frontend-patterns.md`, `.claude/rules/frontend-decisions.md` before UI work. Use, compose, extend; never create a file in `web/src/patterns/`. No comments in code. No native elements, no page CSS, no inline style hacks.
- Do not commit, push, stash or switch branches; the coordinator commits.
- Verify your track: `pnpm --dir web check` for web, the smoke lane for Python (`.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`), `python3 scripts/verify_syncmap.py`.
