# Playbook: UI work

Applies to any change under `web/src/`, `app/web/templates/` or
`app/web/static/`, on top of `web-page.md`. The aim is that a page built by an
agent looks and behaves like every other Agnes page without the person having
to correct it. `agnes-reviewer-ui` walks the same list at review time.

Hooks (`scripts/dev/ui_review_gate.py`, wired in `.claude/settings.json` and,
for Codex, `.codex/hooks.json`) make this the default rather than a choice:

- **Before the first UI edit.** An edit to a UI file is refused until the agent
  making it (the main session, or each subagent on its own) has read this file
  and, for `web/src/`, `web/src/patterns/README.md`, or for a partial of the SPA
  document or a static file, `web-page.md`, in this session (the Read tool or `cat`/`sed` on
  the path both count). Vendored files, images, `web/src/api/`, tests and
  stories are not gated.
- **A UI change made from the shell.** A command that rewrites a UI file
  (`sed -i`, a script) cannot be refused beforehand, so it is caught right
  after: the agent is told the steps it skipped and the session is checked as
  UI work when it stops. Use the edit tool for UI files.
- **Before finishing a turn.** When the turn edited UI files and the UI files
  edited on this branch since the last `agnes-reviewer-ui` review add up to 20
  changed lines or a new file, the turn is held once: the agent runs the
  reviewer as a subagent, fixes what it finds, and tells the person what it
  left and why; those fixes count as reviewed. A smaller change waits and adds
  up, across sessions on the same branch, until it is reviewed with the next
  bigger change or by `/agnes-review`. Only files an agent edited count, so a
  pull, merge or branch switch never holds a turn.
- **The UI-change flow** (`scripts/dev/ui_flow.py`, called from the same
  hooks and before `gh pr ready`): on every branch, the first UI edit waits for
  the running app, a before capture and a fit check, and the turn, then the
  ready pull request, waits for the steps in
  [`agnes-ui-flow`](../../agnes-ui-flow/SKILL.md).
- **New shared patterns and status words.** Creating a component file in
  `web/src/patterns/` or changing `statusWords.ts` asks for the person's
  approval (in Codex the first attempt is refused with an instruction to ask).

## Procedure

1. **Read the catalogue first.** `web/src/patterns/README.md`, then
   `.claude/rules/frontend-patterns.md`, `.claude/rules/frontend-decisions.md`
   and `.claude/rules/ux-principles.md` (plus the principle entries it links
   that your change touches). They are the current truth: newer patterns appear
   there before any playbook is updated, so never work from a list remembered
   from an earlier session or copied into a prompt.
2. **Pick the archetype.** One page type per page, from the catalogue's page
   types table. The route file is data hooks plus that one archetype.
3. **Fill every slot from a pattern.** Look each need up in the catalogue
   before writing markup: header actions, view tabs, search, Filter menu,
   Display menu, rows, cards, facts, sections, dialogs, side panels, notices,
   empty, loading and failed states, status, time. Page-specific parts
   (columns, API calls, small composites) live in `web/src/features/<page>/`
   and are composed from patterns and `@keboola/design` components.
4. **Nothing fits? Compose, then extend, then ask.** Follow the ladder in
   `.claude/rules/frontend-patterns.md` → *When nothing fits*: compose the part
   in `web/src/features/<page>/` from patterns and design-system components;
   failing that, extend the pattern nearest to the job with a prop, slot or
   variant (it may ship in the same PR as this page). A new pattern is the last
   step, only when a second page needs it: never create one on your own. Stop
   and give the person a proposal (the need, the catalogue rows you tried and
   why each falls short, the pages that would use it, a name and props). If
   only this page needs it and it cannot be composed, stop and ask the same
   way. Ship the approved pattern with its first consumer. A new pattern or an extension
   comes with a story, a catalogue row, a line in the rules where a rule
   applies, and a guard where the rule can be checked (D47).
5. **Status.** Show a state the vocabulary names (runs, agents, schedules)
   only with `StatusMark` and the words in `web/src/patterns/statusWords.ts`
   (D32); map a run with `runStatus`, pass
   `quiet` in a list. A `Badge` is for a category or kind, never a state. Never invent a
   word, a colour or an icon for a state; if the state you need has no name
   yet, ask the person (step 4). One meaning, one word, one mark.
6. **Time.** Show one record's own time with `Timestamp` (D28) and a time in
   a row, feed or period header with `web/src/patterns/moment.ts` (D35). Never `toLocaleString`,
   `Intl.DateTimeFormat` or a hand-written "N days ago".
7. **Rows are rows.** A clickable row in a list is a `ListRow` (D34), a card
   an `IndexCardLink` with `onRowActivate`, never a `Button` or a hand-styled
   anchor. Settled rows
   stay quiet; only exceptions carry a mark.
8. **Design-system components as shipped.** `@keboola/design` components are
   used for the job they were made for, with their own variants, and are never
   restyled locally (no className or `tw:` overrides on their look). A needed
   look change is a design-system change or a pattern extension (step 4).
   Which component fits a job is in `web/node_modules/@keboola/design/AGENTS.md`
   (decision tree, composition recipes) and the props of the most-used
   components are in `COMPONENT-API.md` beside it; both ship with the
   installed version. Read those first; for a component `COMPONENT-API.md`
   does not list, read its types in `dist/*.d.ts`, never the compiled `.js`.
   Where they differ from this playbook or the pattern catalogue, the Agnes
   rule applies.
9. **Tinted surfaces have no border.** A background-tinted surface (callout,
   chip, tinted card) is drawn without a border.
10. **Tokens, not literals.** Colours, hover, selected, focus, disabled and
    radii come from `app/web/static/css/design-tokens.css` (`--ds-*`, D21).
    Grep a variable there before using it: an undefined variable renders
    nothing and no check fails. No raw hex, no new global CSS or JS file, no
    Jinja page (D66), no page CSS.
11. **Every state.** Each list, panel or section handles pending, empty and
    failed: skeleton through the archetype or the state view, an empty state
    that says why and what to do next, a failed message that names the next
    step.
12. **Words.** Plain words, one word per meaning across the app (check
    `GLOSSARY.md` and neighbouring screens), labels that say what a control
    does. Never invent a status word.
    The product name comes from the instance brand (`brandNames(bootstrap.instance)`),
    never a literal "Agnes"; `tests/test_brand_prose_sweep.py` ratchets it.
    A plain-text preview of Markdown follows security.md section 16.
13. **Check it in the running app before calling it done**, through the
    UI-change flow ([`agnes-ui-flow`](../../agnes-ui-flow/SKILL.md)). Passing
    tests do not show a page that looks wrong.

## Before you finish

- Run `agnes-reviewer-ui` on your changes (the Stop hook asks for it anyway)
  and fix every finding that cites a rule. Tell the person about anything you
  leave, and why.
- Run the guards that cover UI: `pnpm --dir web test` for the files under
  `web/src/patterns/*guard*.test.ts`, and the smoke lane from the builder's
  rules.
- Add a `changelog.d/<slug>.md` fragment for user-visible behaviour.
