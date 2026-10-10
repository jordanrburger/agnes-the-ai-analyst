---
paths: ["web/**", "app/web/**"]
---

# Frontend decisions

Every frontend question that has already been answered, in one place. Read it
before asking how a page should look, behave or be built: a question answered
here is not asked again, and the answer here wins over what a neighbouring page
does.

The log is append-only. A new answer is added in the PR that needed it, as the
next `D<n>`. A reversed answer gets a new entry that names the one it
supersedes; the old entry stays.

Entry format:

```
### D<n>: <the question, as someone would ask it>

**Answer:** <one or two sentences>
**Why:** <one sentence>
**Source:** <PR or issue link>
```

### D1: Does a new page get a Jinja version?

**Answer:** No. A new page is React only, with `"legacy": false` in its route
record and no `/_legacy` twin.
**Why:** A twin exists only to compare a migrated page with the page it
replaced; a new page replaced nothing.
**Source:** `docs/frontend-spa.md`, keboola/agnes-the-ai-analyst#3132

### D2: How does page CSS reach a React page?

**Answer:** Through the `stylesheets` list in the page's route record, the same
files the Jinja twin loads. No second copy of the CSS in `web/`.
**Why:** One stylesheet serving both heads keeps the parity gate meaningful.
**Source:** `.claude/rules/frontend-mirrors.md`

### D3: Can a page lay itself out by hand?

**Answer:** Only when it is listed in `web/src/patterns/bespoke.json` with a
reason. Every other page starts from an archetype in `web/src/patterns/`, and a
layout no archetype can produce is a pattern change first.
**Why:** Agent-built pages stay consistent only when they share archetypes.
**Source:** `.claude/rules/frontend-patterns.md`, keboola/agnes-the-ai-analyst#3131

### D4: How are conflicts in generated files resolved?

**Answer:** `web/src/routeTree.gen.ts` and `web/src/api/schema.d.ts` are never
merged by hand. Take either side, then regenerate (`pnpm --dir web gen:api`,
`pnpm --dir web build`) and commit the result.
**Why:** CI fails on any difference from the generated output, so a hand merge
only adds a round trip.
**Source:** `.github/workflows/ci.yml` (Web job)

### D5: Is each migrated page flipped in its own PR?

**Answer:** No. Pages are built and merged staged (React head at its path,
`spa: false`), then flipped together in one batch PR once their gates pass.
**Why:** Flips touch the shared route registry; one batch is one conflict
instead of one per page.
**Source:** `docs/superpowers/specs/2026-10-09-spa-rewrite-acceleration-design.md`

### D6: Which pages stay Jinja for good?

**Answer:** None. Every page is ported, including `/login*`, `/auth/logout`,
`/privacy`, `/slack/bind` and `/_debug/error-surfaces`. A page with an open
blocker (sign-in, logout) is resolved first and ported last.
**Why:** The migration ends with no Jinja page left, not with a list of
exceptions.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q1)

### D7: Can an SPA route be public (signed out)?

**Answer:** Yes, through a `public: true` route option; the shell then serves
the page without a session and the page renders its signed-out variant. The
option is not built yet: until the shell change lands, `parse_spa_routes`
rejects the key, so the first page that needs it adds it to `_ROUTE_KEYS` and
`_make_handler`.
**Why:** `/setup`, `/auth/password/setup` and `/auth/password/reset` are
reached before sign-in.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q2)

### D8: Can an SPA route refuse personal access tokens?

**Answer:** Yes, through a `session_only: true` route option next to `public`;
a request authenticated by a token is refused. Not built yet, like `public`
(D7): the first page that needs it adds the key to the shell.
**Why:** `/auth/password/change` must only be reachable from a browser
session.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q3)

### D9: Is news stored as HTML or Markdown?

**Answer:** HTML, as today. It is sanitized once on save by
`src/sanitize_news.py`, and the React page renders the stored, sanitized HTML.
No migration to Markdown.
**Why:** The allowlist was built so news can embed video (YouTube, Vimeo,
Loom) and richer layout than Markdown gives.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q4), `src/sanitize_news.py`

### D10: Does a migration drop a control the Jinja page has?

**Answer:** No. Everything the Jinja page shows is ported (on `/me/profile`:
the table-policy readout and the browser notification toggle). When an
archetype such as `DetailPage` cannot hold a section, the page gets a
page-specific section or the archetype grows.
**Why:** Dropping a user-visible control is a product change, not a migration.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q5)

### D11: Do LLM builders share one pattern?

**Answer:** Yes. One `BuilderShell` pattern (conversation pane + live
configuration) for every builder, its look taken from Evgeniia's latest
agent builder redesign (agent sharing #3477, approval cards #3933).
**Why:** Eight builders diverge visually unless they share one host.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q6)

### D12: Wizards and steppers: new pattern or grow an existing one?

**Answer:** Grow `PanelSteps` into a stepper with per-step validation, built
by composing design-system components (`Stepper` from `@keboola/design`) and
configured per page. No second step pattern.
**Why:** One step pattern, assembled from the design system, keeps wizards
alike.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q7)

### D13: Which chart library does a page use?

**Answer:** It depends on who draws the chart. A static chart in a page uses
the design system's charts (Recharts, from `@keboola/design`). A chart an
agent generates uses the renderer chat already ships (Flint / Vega-Lite).
TanStack charts may be tried in a spike, not adopted page by page.
**Why:** Pages stay on the design system; agent output stays on the chat
renderer that already understands it.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q8)

### D14: Which code editor do prompt and ontology pages use?

**Answer:** The design system's `CodeEditor` (and `MergeEditor` for diffs).
A new editor dependency only if those cannot do the job.
**Why:** The design system already ships the editors.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q9)

### D15: How is `/how-it-works` migrated?

**Answer:** As a bespoke page with the same look it has today, no pattern
(listed in `web/src/patterns/bespoke.json`), and among the last pages, since it
may be folded into the documentation pages instead.
**Why:** Building a pattern for a page that may disappear is wasted work.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q10), keboola/agnes-the-ai-analyst#3853

### D16: What happens to a Jinja PR in flight when its page is migrated?

**Answer:** The page is migrated anyway, and the in-flight PR is asked (a
comment on it) to move its template edits to the React head. `/apps` and
`/apps/detail/{slug}` (staged today) go into the next flip batch without
waiting for draft #3463, which follows.
**Why:** A long-lived draft cannot hold a page's migration hostage.
**Source:** keboola/agnes-the-ai-analyst#3132 (Q11), keboola/agnes-the-ai-analyst#3463

### D17: Can a page add its own stylesheet?

**Answer:** No. A new or migrated React page adds no page stylesheet to its
route record; its look comes from the patterns and `@keboola/design`. The one
exception is `css/filter_toolbar.css`, the shared filter toolbar's stylesheet,
which `web/src/design-system-baseline.test.ts` allows as a pattern stylesheet.
The page entries that exist are frozen in `web/design-system-baseline.json` and
only shrink. Supersedes D2.
**Why:** Page CSS is how pages drift apart; one fix in `patterns.css` reaches
every page.
**Source:** `web/src/design-system-baseline.test.ts`, `.claude/rules/frontend-patterns.md`

### D18: Does a new page sit on the white sheet or the grey canvas?

**Answer:** The white sheet. App-chrome pages get it by default (`sheet`
defaults to `true` for `chrome: "app"`; admin chrome has its own white
container). `"sheet": false` opts a page out and needs a reason in its PR.
**Why:** The Jinja pages all sit on a white sheet, and a page left on the grey
reads as a different product.
**Source:** `app/web/spa.py` (`sheet`), keboola/agnes-the-ai-analyst#4017

### D19: What does a page show while it loads?

**Answer:** A skeleton, never a spinner or "Loading…" text. The archetypes
draw it from `query.isPending`, `StateView state="loading"` draws it inside a
part of a page, and a page only passes the text screen readers announce.
**Why:** The shell, the router and every archetype then draw the same frame,
so the page fills in where it stands instead of the footer showing first.
**Source:** `web/src/patterns/PageSkeleton.tsx`

### D21: How does a component show hover, selected, focus, disabled, and its corner?

**Answer:** Through the foundation tokens in
`app/web/static/css/design-tokens.css`, never a literal. Hover is
`--ds-state-hover` (an ink wash, so it reads on white, canvas or sunken alike;
`--ds-state-hover-solid` where the cell must be opaque) and pressed is
`--ds-state-pressed`. Hover is never the blue: a neutral control, row or menu
item that turns blue on hover reads as selected. Only an element that is
already blue at rest (an applied filter chip, an accent "add" link) deepens
its own blue. Selected is the sky accent: `--ds-state-selected-bg`
with `--ds-state-selected-ink` on nav items and rows, an underline in
`--ds-state-selected-line` on tabs, and a white chip on a `--ds-surface-sunken`
track on segmented controls. Focus is `--ds-focus-outline` (inputs may add
`--ds-focus-halo`), disabled is `--ds-disabled-opacity`, a modal backdrop is
`--ds-scrim`. Corners come from `--ds-radius-sm` (6), `-md` (8), `-lg` (10:
buttons, inputs, select lists), `-xl` (16: menus, popovers) and `-2xl` (24:
modals), plus `--ds-radius-pill` for badges and avatars. **Every card**, on a
classic page or in React, uses `--ds-radius-card`, which equals the corner the
`@keboola/design` `Card` renders; never round a card with a literal or another
step. A card's corner changes for all cards at once, in that one token, and only
together with the design-system Card. React components get the same values
from `@keboola/design` through the brand file.
**Why:** The UI had 23 hand-written radii, cards in ten different corners, ~99
hover colours and ~32 "selected" treatments; a state written once is a state
that matches.
**Source:** `app/web/static/css/design-tokens.css`; reviewed against `REVIEW.md` § 4 (paved paths)

### D22: How is a list page's toolbar laid out?

**Answer:** One control per job. Views (tab row, counts where the list already knows them) pick the set of records, one Filter menu narrows it, one Display menu arranges it (layout, ordering, grouping, fields shown), and the actions sit in the page header, not the toolbar. Every page header, list or detail, shows at most one secondary action, then the primary, then ⋯; several things to create become one New menu. A page with several sections is one list grouped by kind (the default; Display can regroup it into one table of shared columns, grouping and ordering in the URL) and gets one shared toolbar (search and Filter cover every section, a filter narrows only the sections that have its field, each section keeps its own count and empty message) and one New button with a menu when it can create several kinds of thing. Stat cards become view tabs with counts. Rules: `Rules` story at `Patterns/ListToolbar`.
**Why:** Nine list pages each built their own filter bar, so status was shown eight ways, sort lived in four places and the primary action in three; headers grew rows of equal buttons.
**Source:** keboola/agnes-the-ai-analyst#4016 (Design B), list-toolbar pattern PR

### D23: Which button style goes where?

**Answer:** Four `@keboola/design` `Button` variants, each with one job. `primary` is the one main action (page header, dialog, row); `secondary` is every other visible action (header secondary, ⋯ trigger, row actions, selection bar, forms, settings cards, empty states); `invisible` is a quiet control (list toolbar via `ToolbarButton`, panel close, icon buttons) and the button that backs out of a dialog without doing anything (Cancel, Keep editing, a Close beside a main action); `danger` is a button that deletes or revokes something (a row's Delete, a danger zone, the Confirm in a destructive dialog), and `inline`/`ButtonInline` is a text-like action. `outline` is retired. Classic pages map the same way: `ds.button` variant `primary`, `secondary` (now the same primary-tinted fill), `ghost` for invisible and for Cancel, `danger`. The `agnes/button-variant` lint rule refuses `variant="outline"` and a Cancel/Keep editing `Button` that is not `invisible`. Live reference: `Foundations/Buttons` in Storybook.
**Why:** Outline drew a border plus a grey fill on every secondary action, so screens with many buttons looked busy and broke the "tinted surfaces have no border" rule; secondary was used in 14 places with no defined job, and each dialog picked its own Cancel.
**Source:** button system PR (`Foundations/Buttons` story)
