# Editorial rules for the Agnes business news timeline

Entries follow `news.schema.json` and live in `app/agnes_features/news.json`,
which ships in the image and is what the Agnes features pages read. Each entry's
source references live apart, in `provenance.json` next to this file, keyed by
the entry `id`; the two files are edited in the same PR and never duplicated.
Reader: a business user back from holiday.

## Inclusion

1. New capability: a person can complete a meaningful task they could not
   before, through a usable surface (web, CLI, MCP, API), even if an admin must
   turn it on.
2. Improvement: materially changes an existing task (broader sharing, another
   source, fewer steps, a new surface, more control).
3. Fix: restores a core workflow or affects correctness, access, money,
   privacy or lost work. Drop cosmetic and implementation fixes.
4. Always assess removals, deprecations, changed defaults and required user
   action (`action_required`).
5. Exclude scaffolding, migrations, tests, refactors, CI, infra without a
   user outcome. Section headings are hints, not the decision.
6. No second entry for the same capability being documented, released or
   gaining another internal component. A later entry must describe a new
   delta for the reader.
7. A core without a user surface is not a launch; date the launch when the
   surface arrived.
8. No quota. Precision first, then coverage of every significant launch,
   removal and required action.

## Fields

- `feature_key`: `<pillar>.<short-kebab-name>` — stable across entries for
  the same capability (e.g. `p06.people-sharing`).
- `pillar`: p01 Chat with Agnes · p02 Company data and access · p03 Metrics
  and business definitions · p04 Company knowledge · p05 Agents that work for
  you · p06 Publish and collaborate (Artifacts) · p07 Data apps · p08 Skills
  and plugins · p09 Connect your own tools · p10 Governance, privacy and cost ·
  p11 Agents that can pay (Wallet) · platform (truly cross-cutting only).
- `date`: the release date of the CHANGELOG section (`date_basis:
  release_date`) or, for an unreleased `changelog.d/` fragment, the date its
  file was added on main (`git log --diff-filter=A --format=%cs origin/main --
  changelog.d/<file>`, `date_basis: main_merge`).
- `status`: Available (on by default, may need prerequisites) · Admin turns
  on (off by default; admin or operator enables it) · Experimental. Check the
  switch default in `app/switches.py` at the reviewed commit. If availability
  depends on a parent feature (e.g. anything inside Artifacts), say so in
  `requires_*`.
- `audience` (optional): `everyone` (default when absent) or `admin` for a
  change only an admin or operator acts on (technical migrations, removed
  admin APIs, deployment steps). The reader hides `admin` entries until the
  viewer asks for them; keep them instead of dropping them.
- Dates: an entry states only what was available on its `date`. A later
  milestone gets its own entry, or its clause is dated in the summary
  ("since 2 Sep, …").
- `link`: the most specific page section, an app path `/features/<slug>#<anchor>`
  with slugs ask-agnes, company-data, metrics, company-knowledge, agents,
  artifacts, data-apps, skills-and-plugins, your-tools, governance,
  agent-wallet, technical (`/features#<anchor>` for the overview); anchors why,
  can-do, looks, controls, how, build, extend, next, more. The `pillar` code
  of the entry stays pNN and maps to the page slug above in the same order.
- Titles: outcome, not mechanism ("Share an artifact with named people", not
  "artifact_user_grants table"). Summaries: 1–2 sentences, plain language,
  in English, UI labels as they appear in the product.
- `source_refs` (in `provenance.json`, keyed by the entry `id`, never in
  `news.json`): `{file: "CHANGELOG.md", ref: "## [1.5.0] - 2026-10-06 / Added", quote: "<first 120 chars of the bullet>"}` or `{file: "changelog.d/<name>.md", ref: "<commit sha>"}`.

## Never

Customer or deployment names, internal hostnames, person names, secrets,
ticket IDs. They stay out of every published field.
