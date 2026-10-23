# Named browse destinations — study and proposed shape

**Status:** built on `feat/named-browse-destinations` (2026-09-23). Decisions in
§3.2–§3.6 were signed off as written. Deviations found while building: the
Library's "+ Add" menu had no marketplace/shared-data links to redirect, so
`add_menu` instead scopes which create entries each page offers (and the button
says what it does: "+ Build", "+ New"); the Definitions strip renders only on
Data packages and the unswitched Library; `GET /me/activity` carries a real
audit action (`usage.leaderboard_view`) because the leaderboard is other
people's data; the "Your activity" strip is not switch-gated (self-scoped).

**Problem.** Wave 0 (2026-08, PR #1336 and the 2026-08-12 Library merge)
folded Marketplace, Data Packages, Memory, Data apps and My Stack into one
`/library`, reachable by query string, and deleted or unlinked the pages people
knew by name. Analysts who already knew the query strings kept working.
Non-technical users on an instance that pinned a pre-Wave-0 build report that
they cannot find anything, and that instance will not upgrade until the
navigation is organised around named destinations again.

**Outcome wanted.** A switch that gives an instance a rail of named browse
destinations — Marketplace · Data packages · Memory · Library · Agents ·
Activity center — each a real page with its own name, lede and empty state,
without changing the default product for every other instance.

---

## 1. What the study found

### 1.1 The current IA on `origin/main` (fdde68535)

`_app_rail.html` is the only chrome. Two fixed zones: chat on top
(New chat · Pinned/Recent · Chats), browse at the bottom (Library · Agents ·
Admin behind a divider · profile). Every row carries an icon because the rail
collapses to a 56px glyph strip.

Three switches already shape this rail, and each is a precedent for what we
add:

| switch | what it does | shape |
|---|---|---|
| `nav_style` (`rail` / `topbar`) | lays the SAME rows out horizontally | one class on `<nav>`, no markup fork; `test_rail_topbar_mode.py` derives zones structurally and fails if a zone has no placement |
| `rail_library_bands` (default off) | draws Marketplace · Data Packages · Memory rows that link INTO `/library?scope=…` / `?section=…` | three `<a>` rows behind one `{% if %}` in the same zone; active state reads the query string |
| `studio`, `can_agent_profiles`, `can_data_apps` … | hide an entry point; the route keeps its own hard gate | a boolean in the chrome context |

`rail_library_bands` exists because Wave 0 dropped the rows and "a caller who
did not already know the query string had no way left to find any of the
three". It was the cheapest fix at the time and it is exactly what the
reported problem says is not enough: the rows open a page whose h1 still
reads "Library", with an eyebrow naming the section. The template's own
comment explains why the h1 cannot change — `?section=` only opens and
scrolls one band; every other row stays on screen, so a heading that named
the section would claim a narrowing that never happened
(`tests/test_web_library_entry_heading.py` enforces this).

**That is the load-bearing finding.** The Library rows are not filtered by
`?section=`; they are grouped. A destination page has to be server-narrowed
to earn its own heading.

`app/library_model.py` already has almost everything a narrowed page needs:

- `_SECTION_ORDER` / `_SECTION_LABELS` / `_SECTION_HINTS` / `_SECTION_KINDS`
  — eight section keys (`data_package`, `plugin`, `skill`, `agent`, `recipe`,
  `files`, `data_app`, `memory_domain`), each with a label, a hint, a kind
  colour and a glyph.
- `_SECTION_TAB` splits them into Knowledge (data_package, data_app, recipe,
  files, memory_domain) and Capabilities (plugin, skill, agent).
- `LibraryQuery.section` narrows the flattened rows to ONE section
  (`library_model.py:2913`); the web route never sets it, only the API does.
- Every row carries `publisher_kind` (`organization` | `user`) and a derived
  `trust_level` (`org` | `verified` | `unverified`), consumed by
  `macros/_trustmark.html::level_for`.
- `LIBRARY_DISPATCH` maps each kind to the service that adds/removes it —
  skills, plugins and agent templates all dispatch to the marketplace.

The rendering, however, is monolithic: `library.html` is 5,620 lines, its row
macro (`library_row`, lines 152–630) and ~1,800 lines of page JS are inline,
and the card grid is a client-side projection of the table
(`filter_toolbar.js`, `storageKey: 'lib-view'`, table default). There is no
reusable "inventory" partial; any second browse page either reuses
`library.html` or duplicates it.

`app/web/router.py` is 13,466 lines and holds every redirect the Wave 0
retirements left behind:

| route | today | note |
|---|---|---|
| `/marketplace` | 302 → `/library?scope=available` (`?tab=my` → `scope=mine`) | detail routes under it are live |
| `/catalog` | 302 → `/library?scope=available` | detail routes live |
| `/corporate-memory` | 302 → `/library?section=memory_domain` when the band would have a row; otherwise still renders the legacy page (601-line template) | conditional |
| `/apps` | 302 → `/library?section=data_app` when the caller can see an app; otherwise legacy page | conditional |
| `/stack` | 302 → `/library?stack=in_stack` | template deleted (#1088) |
| `/artefacts` | 307 → `/library` | |
| `/activity-center` | **308** → `/admin/activity` (`require_admin`) | permanent, browser-cached |
| `/me/stats` | 301 → `/me/activity` | |

`_RAIL_DETAIL_BACK` sends every detail page's back link to
`/library?section=<kind>`; it is a Jinja global, so it is one map to make
switch-aware.

### 1.2 The prototype (`design/workspace-frontend-preview`)

React/Vite, standalone, fixture data. Walked in the browser (Marketplace,
Data packages, Memory, Activity center).

Navigation: a "Get started" row, an EXPLORE group of **Marketplace**
(with Curated / Flea Market sub-rows), **Data packages**, **Skills**
(badged NEW), **Memory**, **Activity center**, then Help & FAQ. No Chats, no
Library, no Agents — the prototype is a browse-and-learn workspace, not the
chat product. Every browse page is: hero (eyebrow, one-line title, one-line
subtitle), a toolbar (search, a category select, a single "Card view" label),
and a card grid. Cards show kind, trust chip (Curated), name, description,
tags, owner, an Added / Available / Access required state and "View details".

Activity center: a period picker (7/30/90 days), "Your activity" (active
days, sessions, tools explored, data packages), a milestone strip (5/10/20
active days), a sessions-over-time chart, "Your go-to toolkit", token usage
(with a "partial coverage" caveat), "Your prompts" (counts only) and a
"Sample prompt history" (text, own prompts, filterable), then **"A little
friendly competition"**: a top-10 leaderboard ranked by active days with team
labels and a "YOU" marker, and "Better together" — average active days per
team member and participation percent per team. Three states are modelled:
ready, empty, unavailable ("Unavailable data is different from no activity").

The README is explicit that it is a reference, not an implementation, and
names the things that do not carry over: the palette, the runtime, and any
inference of prompts or tokens from tool events.

### 1.3 The history being reversed

- **PR #1336** (merged 2026-08-15) deleted the topnav chrome, 21 legacy
  templates and the classic tour. It did not delete Marketplace / Memory /
  Apps pages — those were folded by the 2026-08-12 merge spec and #1088,
  which turned `/stack` into a redirect and deleted `stack_unified.html`.
  So: Marketplace browse shell and My Stack are **gone** (rebuild);
  `corporate_memory.html` and `data_apps.html` still **exist** but are
  reached only when the Library redirect declines.
- **PR #2524** (merged 2026-09-16) added `nav_style: topbar` and the
  `rail_library_bands` rows, and wrote down the rule this ask is about:
  "one presentation mode over one template, not a second chrome". Its guard
  (`TestTopbarZoneCoverage`) is what keeps a new rail zone from silently
  falling out of the bar.
- **PR #2523** (draft, open) regroups the rail into three zones and moves the
  admin setup chain off it. It touches `_app_rail.html` and `rail.css`. It
  will conflict with this work at the row level; whichever lands second
  re-applies its rows. Not a blocker, but the two should not be built in
  ignorance of each other.

### 1.4 Where the study contradicts the brief

1. **`publisher_kind` is not in `app/library_model.py`.** It is a column on
   `store_entities` and `data_packages`, surfaced onto Library rows by
   `library_model.py:1830` and `:2272`. The rows also carry a three-state
   `trust_level`. The brief's tab rule "Verified = `publisher_kind ==
   organization`" would put a community item the organisation has
   **verified** (`trust_level == "verified"`, which the product labels
   "Verified by your organization") on the Community tab. Recommendation
   below (§3.2).
2. **`/skills` is not a browse page.** It is the Builder — one authoring
   surface for skills, plugins and agent templates. Nothing to reconcile
   with Marketplace beyond a "Build your own" action linking to it. The
   prototype's "Skills" nav row is a *browse* of skills, which in our IA is
   the Marketplace.
3. **`/activity-center` cannot be safely repointed.** It is a 308, which
   browsers cache permanently; anyone who has ever followed it will keep
   landing on `/admin/activity` whatever the server now says. §3.5 resolves
   this by not reusing the path.
4. **The Library's `?section=` links are not filters**, so "a link to
   `/library?section=data_package` that renders a page titled Library" is
   not a design lapse but a consequence of how that page works. The fix has
   to be server-side narrowing, not a heading change.

---

## 2. The decision: replace or second model?

**Neither, in the sense TEAG-41 warns about.** One `_app_rail.html`, one
topbar placement contract, one set of routes. What the switch changes is the
**destination table**: which browse rows exist, where each points, and which
sections each page holds. It does not change which template renders, and it
adds no zone to the rail (the new rows live in the existing
`.rail-nav-bottom` zone, so `test_rail_topbar_mode.py` needs no new
placement).

This is the same shape `rail_library_bands` already has — a flag inside one
template — extended one step: the flag now also decides what the URL behind
the row renders. The QA matrix grows by one boolean, not by a second chrome.

Concretely:

- **`app/web/browse_destinations.py`** (new, sibling of `admin_nav.py`): one
  declarative table. Each destination: `key`, `label`, `href`, rail `id`,
  icon key, gate (e.g. `can_agent_profiles`), the Library section keys it
  holds, its h1, lede and empty-state copy, and the tab set it renders.
  A resolver returns the active list for a switch state. The rail, the
  routes, `_RAIL_DETAIL_BACK`, the legacy redirects and the tests all read
  this one table.
- **Switch `named_browse_destinations`** in `app/switches.py` beside
  `nav_style` and `rail_library_bands`: `kind="bool"`, `default=False`,
  `effect="live"`, `category="product"`, `editable=True`, config key
  `instance.named_browse_destinations`, env
  `AGNES_NAMED_BROWSE_DESTINATIONS`. Description framed by what it does:
  "Named browse destinations instead of a single Library". Flipping the
  default later is the one-line `default=True`.
- **Precedence with `rail_library_bands`:** named wins. When named is on the
  three band rows never render (they would duplicate the destinations).
  When named is off, bands behaves exactly as today.

### 2.1 Alternatives considered

- **A second `_app_rail_named.html`.** Doubles every rail guard, the topbar
  contract and the collapse/peek JS. Rejected — this is the fork TEAG-41
  forbids.
- **Separate hand-written templates per destination.** Honest "own page",
  but the only reusable inventory renderer is inline in `library.html`
  (row macro + 1,800 lines of JS). Four copies of that, or a refactor of a
  5,620-line load-bearing page first. Rejected on cost and regression risk.
- **Chosen: `library.html` becomes destination-aware.** The route passes a
  `destination` object (name, lede, empty state, tabs, sections, which
  toolbar pieces show) and a server-narrowed `LibraryQuery`. `/library`
  itself passes the Library destination. Each destination is then its own
  URL, its own lit rail row, its own h1, its own empty state, its own row
  set — everything a user can observe — while the template is shared.
  `tests/test_web_library_entry_heading.py` keeps holding for `/library`;
  the destination pages get their own heading tests because their heading
  IS truthful (the rows outside the destination are not on the page).

---

## 3. Target IA and the open questions, decided

### 3.1 Rail, switch on

New chat · Chats · **Marketplace** · **Data packages** · **Memory** ·
**Library** · **Agents** · **Activity center** · Admin · (Report a problem,
Take Agnes to your tools, Profile — unchanged, already present).

Switch off: today's rail, byte-for-byte (New chat · Chats · Library · Agents ·
Admin), `rail_library_bands` still honoured.

**Flat rail (added after review, 2026-09-23).** With the switch on the rail is
also flat: search · New chat · Chats (a plain row to `/chats`) · Agents · one
divider · Marketplace · Data packages · Memory · Library · a second divider ·
Activity center · Admin, with "Take Agnes to your tools", Report a problem
(Postgres instances only — issue reports are a PG-only table), setup and the
profile pinned to the bottom. Agents sits with the things you DO (chat, agents);
the divider opens the places you BROWSE. The Pinned/Recent conversation list does not render in
the rail — two scrolling lists of titles between New chat and Marketplace were
what made the column read as messy to a non-technical reader; the Chats page
holds the list. One class on the same `<nav>` (`rail-flat`) plus a `{% if %}`
around the list region; the topbar presentation resets the flat rules and is
unchanged. Off state untouched.

### 3.2 Marketplace — `/marketplace`

Sections: `skill`, `plugin`, `agent` (agent templates). Two tabs:

- **Verified** — `trust_level in ("org", "verified")`: published by the
  organisation, or a community item the organisation has verified.
- **Community** — everything else.

This differs from the brief (`publisher_kind == organization` only) and is a
decision to confirm. The product already tells the reader "Verified by your
organization" on a verified community item; putting that row under a tab
called Community would contradict its own chip. If the intent is strictly
"who published it", the tab rule is one line in the destination table.

Actions: "Build your own" → `/skills` (the Builder). The route stops
redirecting when the switch is on; `?tab=my` (the old My Stack tab) maps to
the "In stack only" toggle on this page.

**Search across the two tabs (revised 2026-09-23, round 3).** The first build
narrowed the rows server-side to the open tab, which made a search blind to
the other half: "no match" on Verified while three Community rows matched, and
nothing on the page could count rows it had never been sent. Both tabs' rows
now render (the other tab's `hidden`, tagged with the trust tab in `data-tab`)
and the strip IS the page's `#lib-tabs` segmented control, so the existing
badge counts, the "N more in <other tab>" line and the empty state's "Show
Community" button work here exactly as for Knowledge/Capabilities. Each tab
stays a real `?tab=` URL: the buttons are links, a plain click switches in
place and the address bar follows (`replaceState`), a modified click opens the
URL as a link would.

### 3.3 Data packages — `/data-packages`

Sections: `data_package` and **`recipe`**. Recipes are "prepared analyses you
can run" over governed data, granted through the same stack mechanism as
packages, with their detail page under `/catalog/r/`. To a non-technical
reader they are "ready-made analyses on this data", which is a data
destination, not an artefact. Decision to confirm; moving them is one entry
in the table.

### 3.4 Memory — `/memory`

Section: `memory_domain`. `/corporate-memory` 302s here when the switch is
on (unconditionally — the legacy page's "only redirect if the band has a
row" guard exists because the Library band hides an empty domain; the
destination page has its own empty state, so the guard is unnecessary).
`/memory/d/{slug}` detail pages are untouched.

### 3.5 Library — `/library`

Switch on: sections `files` and `data_app` only — files you upload, outputs
your agents generate, collections, and hosted apps. The Knowledge /
Capabilities tabs disappear here because both remaining sections are
Knowledge; a two-tab strip with one populated tab is a stray control. The
"+ Add" menu keeps the upload entry (and "Publish external apps" for admins with data apps on); build moved to Marketplace's "+ Build" (decided in the audit round); "Install from the
marketplace" and "Add shared data" become links to the destinations.

Switch off: unchanged.

### 3.6 Activity center — `/me/activity`, promoted

The page exists (Sessions · Token usage · Data access · Sync activity) under
the profile menu. It becomes a rail row labelled **Activity center**. The
route stays `/me/activity`; `/activity` is added as a plain 302 alias for
people who type the label. **`/activity-center` is left exactly as it is**:
it is a permanently cached 308 to an admin page, so repointing it would work
for nobody who has used it and would surprise the admins who have.

Additions, from the prototype, all computed from data the page already has
access to:

- **Your activity** strip: active days in the period, sessions, distinct
  tools, distinct data packages, with the milestone row (5/10/20 active
  days). Source: `/api/me/stats/sessions` and `/queries`; one new
  server-rendered strip (no new endpoint — see `app/services/activity_summary.py`; the design first proposed a `GET /api/me/stats/summary?days=` read) to avoid three client-side
  passes.
- **Your prompts**: counts only (prompts, prompted sessions, prompts per
  session). No prompt history panel — the Chats list already is the reader's
  own prompt history, and a second copy of it inside Activity is the kind of
  duplication the rail redesign has been removing.
- **A little friendly competition**: top-10 leaderboard by active days with
  team (group) label, and per-team average active days + participation.
  Behind a **second switch, `activity_leaderboard`, default off**
  (`instance.activity_leaderboard`, `AGNES_ACTIVITY_LEADERBOARD`). Teams are
  the instance's non-system `user_groups`. Names shown are display names;
  the payload carries no prompt text, no session titles, no per-session
  rows for other people. Server-rendered from `build_activity_leaderboard` (the design first proposed `GET /api/activity/community?days=`),
  gated on the switch (404 when off) and on `get_current_user`.
- **Governance**: nothing on this page shows another person's prompt text
  under any switch state. The reader's own prompt *counts* are operational
  telemetry (the content-export policy in
  `src/observability/content_policy.py` draws exactly that line: counts and
  sizes are always fine, text is not). No text leaves the instance, so
  `observability.content_export` is not consulted — there is nothing to
  export. Stated here so a reviewer does not look for a check that would be
  vacuous.
- **Data**: active-days-per-user is one new read on the existing `usage`
  repository pair (`summary_top_users` and `summary_dau` are its siblings);
  it is added to both `usage.py` and `usage_pg.py` in the same change with a
  contract test, per the pre-A3 rule for an existing pair. No new app-state
  table, no migration.

**Page structure (revised after a UX audit, 2026-09-23).** The first build kept
the page's old tab strip between two cards, so the tabs looked like page
navigation while swapping only one card, and the period picker inside the strip
did not reach the tabs (tokens were fixed at 30 days, logs unbounded). The page
is now three sections under ONE control model: the period lives in the head and
applies to everything; "Your activity" (with a sessions-per-day sparkline) and
the community panels sit together; "The record behind the numbers" is one card
whose four views are a segmented control inside its own head, each a real
`?view=` URL, with no nested collapsibles. The three self-stats endpoints took an
optional `days` query parameter so the views honour the period. The account
eyebrow and Profile button left the head (the account menu already has both).

**Dark mode (found during the audit, fixed here).** `detail-page.css`,
`paper-skin.css` and `trustmark.css` were scoped to `[data-theme="paper"]`
alone; choosing dark replaces that value with `dark`, so every detail page fell
back to the retired gradient-slab layout. `_theme_resolve.html` now stamps
`data-theme-variant="paper"` in dark on a paper instance (the `blue` variant was
the precedent), the three sheets are scoped to either, and a scoped token block
remaps `--ds-kind-*` onto the dark `--ds-resource-*` inks. Pre-existing, not
caused by this switch, but the switch is what puts non-technical readers on
those pages.

**Round 3 (2026-09-23): the prototype's panels, with real data.** A second
look at the prototype's Activity center asked which of its sections the
product can back. Added, because the data exists: "Your go-to toolkit" (top
tools from `usage_events.tool_name` via the existing
`adoption_user_top_tools` read on both backends; top tables from the caller's
own `query.*` audit rows, which the strip already scanned for "data read"),
"Your prompts" as a panel with a daily trend (prompts per day come from the
same session rows the sparkline already bucketed), a "Tokens & cost" summary
(the tokens read the record view already makes, shown once more as one number
and a cost), metric cards with a helper line each, the habit strip as a
banner, and a rhythm chart whose bars answer on hover with a screen-reader
table beside it (no `<details>` — the page's no-collapsible rule stands).
"Tools per session" became "Tools explored", a true distinct count over the
period, because the event rows support it where the summed `distinct_tools`
column never did. Not added: the prototype's **prompt history** (the server
keeps counts, not prompt text, for uploaded sessions; showing text would be a
new content surface under `observability.content_export`, a separate
decision), and a "recent sessions" table (the record card already lists
every session). Leaderboard rows gained podium ranks, initials and the team
under the name; the table runs edge to edge in its card.

**Welcome tour (revised 2026-09-23, round 4).** `tour.js` reads
`window._agNamedDestinations` (stamped by `_app_scripts.html`) once at load.
Under the switch the Library card is replaced by two cards, Marketplace and
Data packages, ringing those rail rows from /chat — a first-time reader's
Library is empty (it holds only what they upload), so a card about it taught
nothing, and those two rows hold what a newcomer came for (decided by the
product owner, 2026-09-23, over the alternative of keeping one reworded
Library card). The Add card has a switch-on variant (build lives in
Marketplace), the in-stack card uses the product's words ("Add to my agents",
"Agents use it") in both states and drops the required-items line under the
switch, the Share step also anchors on a card's editable sharing control
(`data-card-share`) so card view no longer loses it, and the final card says
"Take {brand} to your tools" like the rail. The one-card skill-builder tour
was removed (nothing linked to its `?spotlight=` entry). "Add it to your
agents" moved to `/marketplace` under the switch (owner's call, same day):
Data packages was the other candidate, but packages an admin grants are
already on for the reader's agents under the default stack auto-membership,
so the page has no "Add to my agents" control for a newcomer to press —
Marketplace has one on every verified skill and plugin. The + Add and Share
cards stay on /library; on an empty Library the Share card skips itself, by
design.
Not touched here, pre-existing: a first visit to `/` lands on
`/how-it-works#connect`, which marks the `use_anywhere` checklist step, and
the tour auto-launches only for a reader with NO step done — so it never
fires unattended for a real newcomer. Needs its own decision.

**Ledes (revised).** Each destination's one-line description uses the
prototype's voice — "Your next insight starts here.", "Good knowledge gets
better shared." — before saying plainly what the page holds.

### 3.7 Redirects, both ways

| URL | switch off | switch on |
|---|---|---|
| `/library?section=data_package` | Library, band opened | 302 → `/data-packages` |
| `/library?section=recipe` | Library, band opened | 302 → `/data-packages?section=recipe` |
| `/library?section=memory_domain` | Library, band opened | 302 → `/memory` |
| `/library?section=skill|plugin|agent` | Library, band opened | 302 → `/marketplace` (clean — the three sections are the whole page, so a `?section=` would only scroll) |
| `/library?scope=available` | Library, "Not added yet" | 302 → `/marketplace` |
| `/library?section=files|data_app`, `?stack=in_stack` | Library | Library |
| `/marketplace` | 302 → Library | renders |
| `/catalog` | 302 → Library | 302 → `/data-packages` |
| `/corporate-memory` | conditional 302 → Library | 302 → `/memory` |
| `/apps` | conditional 302 → Library | 302 → `/library?section=data_app` (unchanged) |
| `/stack` | 302 → `/library?stack=in_stack` | unchanged |
| `/activity` | 302 → `/me/activity` | 302 → `/me/activity` |
| `/activity-center` | 308 → `/admin/activity` | unchanged |
| detail-page back links (`_RAIL_DETAIL_BACK`) | Library section | the owning destination |

All new redirects are 302 so a switch flip is not cached.

### 3.8 Search

The rail's global search hits `/api/knowledge/search` — tables, curated
knowledge, uploaded documents — not the Library's rows. Splitting the Library
changes nothing about it. Each destination page keeps the toolbar search its
rows already have (the filter-toolbar engine). No change.

### 3.9 Cards by default

The view engine gains a `defaultView` option. Destination pages and the
Library under the switch pass `'grid'`; a stored `lib-view` preference still
wins, so nobody who chose the table loses it. The pre-JS inline script in
`library.html` honours the same default so the grid does not flash in.
Switch off: table default, unchanged.

---

## 4. Constraints checked

- **Guard tests.** `test_web_nav_user_parity.py`: the new pages get their
  door from rail hrefs that are present in the template text under an
  `{% if %}`, so the static sweep passes in both states; the
  `REDIRECTED_UNDER_RAIL` behavioural test keeps asserting the default-off
  302s. `test_a_retired_browse_page_is_folded_not_stranded` currently
  forbids `library.html` from linking `/marketplace` while the redirect
  exists — it becomes switch-aware (asserting each state behaviourally, not
  by grepping one template). `test_rail_topbar_mode.py`: no new zone, no
  new control type, passes as-is. `test_rail_nav_vocabulary.py` and
  `test_rail_library_bands_flag.py`: unchanged; a new file pins named-on
  behaviour and the named-beats-bands precedence. `test_ui_layout_theme.py`
  classes that pin the bottom zone's row set are checked during the build.
- **Design system.** Only `--ds-*` tokens; pages keep extending
  `base_index.html` (which extends `base_ds.html`). Five themes unaffected —
  no new colours are introduced; the destination hero uses the existing
  `.page-eyebrow` / `.page-title` / `.page-lede` and each section's
  `--ds-kind-*` accent.
- **Vendor neutrality.** No client or person names in code, config, docs,
  commits or the PR. The switch is described by what it does.
- **PG-first (A3).** No new app-state table. The one new repository read is
  on an existing pair and is mirrored.
- **Changelog.** `changelog.d/named-browse-destinations.md`, `### Added`.

---

## 5. Build plan (for `/agnes-build`)

Three parallel tasks and one serial integration step.

**Task A — switch, destination table, rail, redirects.**
`app/switches.py`, `app/instance_config.py`, `app/web/browse_destinations.py`
(new), `app/web/router.py` (chrome context keys, the 302 table above,
`_detail_back` reading the destination table, the `/marketplace`,
`/data-packages`, `/memory`, `/activity` routes rendering `library.html`
with a `destination` object), `_app_rail.html` (rows rendered from the
resolver; icons per row), tests: `test_switches.py` additions,
`tests/test_rail_named_destinations.py` (new: rows, active state, precedence
over bands, both `nav_style` presentations, redirects both ways), updates to
`test_web_nav_user_parity.py`.

**Task B — destination-aware Library.**
`app/library_model.py` (`LibraryQuery.sections: tuple[str, ...]` applied at
the one narrowing site; a `publisher`/trust filter token for the Marketplace
tabs), `library.html` (`destination` object drives h1, lede, eyebrow, empty
state, tab strip, which "+ Add" entries and toolbar pieces show),
`filter_toolbar.js` (`defaultView`), tests: per-destination heading and
empty-state tests, cards-default test, the existing Library tests unchanged.

**Task C — Activity center.**
`me_activity.html` (new "Your activity" strip, milestones, prompt counts,
community section with ready / empty / unavailable / off states),
`app/api/me_stats.py` (`/summary`), `app/api/activity_community.py` (new,
switch-gated), `src/repositories/usage.py` + `usage_pg.py` (one mirrored
read) + `tests/db_pg/test_usage_contract.py`, `app/switches.py`
(`activity_leaderboard`), `src/audit_posture.py` entries for the new GETs,
the five-registry updates a new endpoint trips (smoke, api-reference,
triple-surface, read posture, openapi snapshot).

**Integration (serial).** Task A's routes consume Task B's `destination`
contract; the contract is fixed in this document so both can proceed:

```python
destination = {
  "key": "data_packages",          # table key
  "label": "Data packages",        # rail + h1
  "lede": "Governed data you can query, and ready-made analyses on it.",
  "eyebrow": "",                   # empty for a real destination
  "sections": ("data_package", "recipe"),
  "tabs": (),                      # () → no tab strip; Marketplace passes its two
  "empty": {"title": "...", "body": "...", "actions": [...]},
  "add_menu": ("upload", "collection", "build"),   # which entries show
  "default_view": "grid",
}
```

Then `verify-agnes-change` (sync-map → guards → `--lane impacted` →
`--lane fast`), `/agnes-review`, screenshots of every destination in both
switch states at 1440×900 in light and dark, and the walkthrough for a
non-technical reviewer.

**Out of scope, stated:** the prototype's "Get started" and "Help & FAQ"
rows (the rail already has an onboarding card and `/how-it-works`); a prompt
history panel; touching `/admin/activity`; deleting `corporate_memory.html`
or `data_apps.html` (they stop being reachable under the switch but remain
the off-state fallback).
