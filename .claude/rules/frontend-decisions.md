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
