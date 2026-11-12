---
name: agnes-ux-principles
description: Add, change or retire a UX principle (a user-facing rule every UI follows, kept in docs/ux-principles/). Use when asked to add, amend or retire a UX principle or UI rule; when a PR fixes a UX problem on one page that could recur on others (the way a quick filter was added to one picker); or when a person describes a UI behaviour they want everywhere.
---

# Agnes UX principles

A UX principle is a user-facing outcome ("a list of more than 6 items offers a
quick filter") that every agent building UI follows. One file per principle in
`docs/ux-principles/<slug>.md`, listed in `.claude/rules/ux-principles.md` (the
index agents load on every UI edit), enforced in structure or CI wherever that
is possible and stated as `review only` where it is not.

## Steps

1. **Search first.** Read `.claude/rules/ux-principles.md` and grep
   `docs/ux-principles/`. Amend an existing entry instead of adding a second
   one for the same outcome. When a new rule conflicts with an old one, mark
   the old one `retired` with `**Superseded by:**` naming the new slug.
2. **Phrase the outcome, not the implementation.** One testable sentence in
   `**Rule:**`, with the number where there is one ("more than 6 items").
   Write `**Applies to:**` explicitly (which kinds of UI) and `**Not for:**`
   (what it deliberately leaves alone). The slug is kebab-case words, stable,
   never reused and never numbered, so parallel branches cannot collide.
3. **Pick the strongest enforcement rung, per surface (`spa:` and `jinja:`).**
   - Structure: the shared pattern in `web/src/patterns/` implements the
     rule, so a page cannot get it wrong. Prefer this.
   - CI guard: a test that fails on a violation, with fixtures proving the
     detector, and an exemption ratchet in `web/ux-exemptions.json` (the model
     is `web/src/patterns/ux-list-quick-filter.test.ts`). The test names the
     slug so `tests/test_ux_principles.py` can tie it to the entry. The
     detector lives in `web/src/patterns/ux-detectors/<name>.ts` with no
     relative imports, exporting `PRINCIPLE`, `SCANNED`, `FILES` and
     `findings(source, file)`; the guard `ux-<name>.test.ts` imports it, and
     the post-edit hook runs it on each edited file
     (`web/scripts/ux-check-file.ts`, about 0.2 s), so a violation shows up
     at edit time, not in CI.
   - `review only`: say so for the surface, and list the surface under
     `**Known gaps:**`.
4. **Inventory existing violations.** Fix them when small. Otherwise freeze
   each as a `debt` exemption in `web/ux-exemptions.json` (one-line reason,
   and the guard's `DEBT_CEILING` set to the new count, which may only go
   down). `bounded` is only for a collection that cannot exceed the number in
   the rule by construction, and the reason states the bound.
5. **One PR carries all of it:** the entry, its line in
   `.claude/rules/ux-principles.md` (the Rule sentence verbatim), the guard and
   its tests, the exemptions, and a `changelog.d/` fragment. Then run
   `python3 scripts/dev/sync_codex_kit.py` and commit what it writes, so the
   Codex layer (`.agents/skills/`) is current.
6. **The wording is a product decision.** A new or changed `**Rule:**` is
   confirmed by the product owner: the PR asks them to confirm the wording and
   the entry stays `**Status:** proposed` until they do, then `accepted`.
7. **Retire, never delete.** Set `**Status:** retired`, add `**Retired:**` with
   the reason (or `**Superseded by:**`), and remove its index line and
   exemptions. The file stays, so the slug is never reused.

## Someone who is not an engineer proposes a principle

They give the outcome in a sentence and one concrete example ("on the users
page I could not find a group among 40"). Turn that into the entry; do not ask
them for enforcement details.

## Entry format

`# <slug>`, then bold-label lines: `**Status:**` (accepted, proposed,
retired), `**Rule:**`, `**Applies to:**`, `**Not for:**`, `**Why:**` (the
incident or PR link), `**Enforcement:**` (a `- spa:` and a `- jinja:` bullet,
each naming test file paths in backticks or saying `review only`), `**Known
gaps:**`. Copy `docs/ux-principles/list-quick-filter.md`.

## Checks

`tests/test_ux_principles.py` fails on a malformed entry, a stale or drifted
index line, an Enforcement test path that does not exist or never mentions the
slug, and an exemption for a missing file or principle.
