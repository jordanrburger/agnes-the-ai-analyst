# SPA rewrite acceleration — from page-by-page porting to a UI production line

Status: design, awaiting review
Tracking: #3132 (pages), #3131 (patterns)
Related: [`docs/frontend-spa.md`](../../frontend-spa.md), `.claude/rules/frontend-patterns.md`, `.claude/rules/frontend-mirrors.md`

## 1. End goal

Agnes has one frontend: the React SPA in `web/`. Every Jinja template is
deleted, every page is built from a small set of archetypes and patterns, and
those patterns live in `@keboola/design` where other Keboola apps reuse them.

The rewrite is the means. The goal is what it leaves behind: **anyone — a
person or an agent — can ask for a page and get a correct, consistent first
result**, because the system around the agent already knows how an Agnes page
looks, which pattern answers which need, and what was decided last time the
same question came up. Review becomes "is this the right page", not "fix the
spacing, use the other table, that button is wrong again".

Done means:

- `web/spa-routes.json` has no `spa: false` row and no `/_legacy` twin;
  `app/web/templates/` holds nothing a page renders.
- Every page passes the gates (structure, a11y, parity while a twin exists,
  layout, guards) and the `validate-ui` conformance check against its spec.
- The decision log answers every recurring design question, and the ones that
  can be checked are checked by a guard or a lint rule.
- Patterns that proved stable in Agnes are upstreamed to `@keboola/design`
  with their stories; Agnes imports them instead of owning copies.

The eleven pages waiting on the redesign branch (the `/how-it-works` family)
are out of scope here; they join the line once that design lands.

## 2. Where the time goes today

Measured on the pages flipped so far and the open queue of 70 pages:

| Cost | Cause |
|---|---|
| 54 of 70 remaining pages are blocked | they need a pattern that does not exist yet (charts/KPI, code editor, file preview, transcript viewer, LLM builder shell, wizard) or an unanswered design question |
| Rebase conflicts on almost every PR | every page edits the same shared files: `web/spa-routes.json`, `web/gates/pages.json`, `web/mirrors.json`, `web/src/routeTree.gen.ts`, `web/src/api/schema.d.ts` |
| A full CI cycle per rebase | a web-only diff runs the whole 16-job matrix; only markdown diffs skip it |
| Look is judged by a person, late | the gates check structure and behaviour, not appearance — agnes#3853 passed every gate and was rejected on sight |
| The same question answered repeatedly | decisions live in PR threads and chat; the next agent cannot find them and asks again or guesses |
| Pages ported one at a time, sequentially | the conflicts above make parallel agents more expensive than serial work |

None of these is about how fast an agent writes a page. They are about
everything around it. The plan removes them in that order.

## 3. What the UI platform brings

The keboola/ui UI platform is a set of tools for agent-generated UI:
`validate-ui` (renders a page and has a vision model judge it against a written
brief and the design system), `ui-gen-bench` (measures how often generation is
right the first time), `agent-precheck` (catches known mistakes before
review), and the app-migration skill with its parity ledger. It has not yet
been used on a real migration. Agnes is that case.

What it improves for Agnes:

| Today | With the platform |
|---|---|
| A person spots that a page looks wrong after the PR is open | `validate-ui` scores the page against its spec in CI and names what is off before anyone looks |
| "Consistent" means "the reviewer remembered the last page" | conformance is judged against the approved archetype look and the design-system tokens, every time |
| Agents repeat the same mistakes | `agent-precheck` and the decision log turn each corrected mistake into a check |
| No measure of whether things are getting better | `ui-gen-bench` reports first-pass acceptance per archetype, so we see which patterns still need work |
| Agnes patterns are Agnes-only | proven patterns move to `@keboola/design`; the next Keboola app starts with them |

What Agnes gives back: a real, large migration that exercises the platform.
Every place it misjudges a page or misses a mistake is filed against
keboola/ui as a platform gap — that feedback is half the point.

## 4. How it works — the production line

```
page spec ─▶ archetype + patterns ─▶ build ─▶ gates + validate-ui ─▶ staged (spa:false)
   ▲                                                                     │
   │                                                                     ▼
decision log ◀── gap found: question recorded, agent stops        gallery review
   │                                                                     │
   └──▶ guard / lint rule when checkable                     batch flip + Jinja twin deleted
```

1. **Page spec.** A short file per page: which archetype, which patterns, the
   data it reads, the states it must show, anything unusual. This is also the
   brief `validate-ui` judges against. Specs are written in batches and
   approved in batches.
2. **Archetype and patterns.** The page is assembled from `web/src/patterns`
   (IndexPage, DetailPage, FormPage, SectionTabs, SidePanel, EditableRows,
   DialogShell, PanelSteps, ProseView, StateView and the new ones in §5.2).
   Each archetype's look is approved once, in Storybook; pages inherit it
   instead of being judged individually. `bespoke.json` and the archetype
   guard keep a page from drifting into its own layout.
3. **Build.** An agent claims the page, builds it against the spec, and runs
   the gates locally.
4. **Gates and `validate-ui`.** Structure, a11y, parity, layout and guards
   block. `validate-ui` runs advisory first; once its verdicts agree with the
   human reviews, it blocks too.
5. **Staged.** The page merges with `spa: false`: the code is on `main`, the
   Jinja page still serves users. Staging is what makes parallel work safe —
   nothing users see changes until the flip.
6. **Gallery review.** Staged pages are reviewed together in a gallery of
   screenshots (SPA beside its Jinja twin), not PR by PR.
7. **Batch flip.** Approved pages flip in one small PR per batch, and their
   Jinja templates are deleted in the same batch.

When an agent hits something neither the spec, the patterns nor the decision
log answers, it **records the question and stops that page** instead of
guessing. The answer is written once into the decision log; every later agent
reads it automatically.

## 5. The levers

### 5.1 One decision session up front

Every open question behind the blocked pages is written down ahead of time,
each with a recommended answer and the pages it unblocks. They are confirmed
in one sitting, not discovered one PR at a time. Answers go to
`.claude/rules/frontend-decisions.md` (§6.2).

### 5.2 All missing patterns at once

The six missing patterns — charts and KPI tiles, code editor, file preview,
transcript viewer, the LLM builder shell, the wizard — are built in parallel,
each with stories and an approved look, before the pages that need them.
Unblocked pages are built at the same time.

### 5.3 Conflict-free registries

Before scaling out agents, remove the shared files every page edits:

- `web/spa-routes.json`, `web/gates/pages.json` and `web/mirrors.json` become
  one fragment per page (e.g. `web/pages/<slug>.json`), assembled at build
  time and validated by a test. A page PR touches only its own fragment.
- `web/src/routeTree.gen.ts` and `web/src/api/schema.d.ts` stop being
  hand-merged: they are regenerated, and a check fails if the committed copy is
  stale. Conflicts in them are resolved by regenerating, never by hand.
- Dependency additions to `web/package.json` are batched into the pattern
  work, not made per page.

After this, six to eight agents work on pages at once without touching the
same file.

### 5.4 A fast CI path for web-only diffs

`scripts/ci/ci_scope.py` gains a web-only scope alongside the markdown-only
one: a diff confined to `web/` (and the page fragments) runs the frontend
checks and gates, not the Python matrix. The merge queue still runs the full
suite on the merged result, so `main` is protected exactly as today.

### 5.5 Batch approvals

The person's time is the scarcest input, so it is spent in batches: specs
approved together, staged pages reviewed together in the gallery, flips
grouped. Several pages can share one PR when they share a pattern, which also
spares the merge queue and Devin's review capacity.

## 6. Coordination — a living plan many agents can update

### 6.1 Status lives next to the code

Each page has a status record in its fragment (`spec`, `building`, `staged`,
`approved`, `flipped`, plus the claiming PR). The page's own PR updates it, so
status cannot drift from reality and two agents never edit the same line. The
table in #3132 is generated from these records by a script; nobody edits it by
hand.

### 6.2 Decision log

`.claude/rules/frontend-decisions.md` is loaded automatically for any work
under `web/**`. One entry per decision: the question, the answer, the pages it
came from, the date. Entries are append-only; a reversed decision gets a new
entry that names the one it replaces. A decision that can be checked
mechanically moves on to a guard, a lint rule or a gate, and its entry links
to that check — the log holds what still needs judgement.

### 6.3 Claims

Agents on one machine take a claim on a page (a lock file outside the repo)
before starting, so two sessions never build the same page. The PR is the
public claim; the lock covers the minutes before it exists.

### 6.4 Gaps

A gap is a question an agent could not answer from the spec, the patterns or
the decision log. It is recorded on the page's status (`blocked: <question>`)
and in a single open-questions list; the page waits, the agent moves to the
next one. Questions are answered in batches like everything else.

## 7. Phases

No dates: each phase starts when the previous one's exit condition holds, and
phases overlap where the work allows.

| Phase | Work | Exit condition |
|---|---|---|
| 0 — Foundation | conflict-free registries (§5.3), web-only CI scope (§5.4), decision log file, status records, gallery, `validate-ui` advisory in CI; questions prepared and the decision session held | a page PR touches no shared file; the decision log answers the known questions |
| 1 — Patterns | the six missing patterns with stories and approved looks; the ~16 unblocked pages built in parallel | no remaining page is blocked on a missing pattern |
| 2 — Main wave | six to eight agents on pages; specs, gallery and flips in daily batches | every page except the heavy ones is flipped |
| 3 — Heavy pages | chat, `/admin/tables`, `/admin/access` — each with its own spec and a person closely involved | no `spa: false` row and no Jinja twin remain |
| 4 — Upstream | stable patterns into `@keboola/design`; `validate-ui` made blocking; platform gaps filed in keboola/ui | Agnes imports the patterns; the platform's first-pass rate is measured |

Phase 4 blocks nothing in Agnes; it is where the work pays off for other apps.

## 8. Risks

| Risk | Mitigation |
|---|---|
| The person's review time becomes the bottleneck | batch approvals; archetype looks approved once; `validate-ui` filters before review |
| CI runner capacity and Devin's review queue saturate with many small PRs | web-only scope; several pages per PR when they share a pattern |
| `validate-ui` disagrees with human judgement | advisory until its verdicts match; disagreements filed as platform gaps |
| Heavy pages slip | they get their own phase and spec; the rest of the line does not wait for them |
| A new pattern turns out wrong after pages use it | looks approved in Storybook before any page uses the pattern |
| A decision is reversed mid-wave | the log records the replacement; a guard catches pages built on the old answer |

## 9. What is not decided here

- The exact fragment file format and the assembly step — settled in the
  implementation plan for Phase 0.
- Which `validate-ui` score counts as passing — set after the advisory period
  from the agreement with human reviews.
- The order of pages inside the main wave — follows pattern readiness and is
  visible in the generated #3132 table.
