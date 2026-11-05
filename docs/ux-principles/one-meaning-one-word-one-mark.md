# one-meaning-one-word-one-mark

**Status:** accepted

**Rule:** A state is shown the same way everywhere: one meaning has one word and one mark. A state the shared vocabulary names (`statusWords.ts`: runs, agents, schedules) uses that word and mark; any other state uses the same word every other screen uses for it, and a page never invents a second word, colour or icon for a state that already has one.

**Applies to:** every status a person reads in the UI: a run, sync, connection, approval, sharing or health state, in tables, cards, page-head facts, detail sections, panels and history lists, and the words that name the same state in buttons, filters and messages.

**Not for:** free-text labels a person typed, and values that are data rather than a state (a count, a category, a plan name).

**Why:** Each page that needed to say "working" or "failed" picked its own word, colour and icon, so the same state read differently from page to page and a reader had to learn each page's dialect. The shared status mark and its vocabulary exist so that a state has one name wherever it appears.

**Enforcement:**

- spa: `StatusMark` with the words in `web/src/patterns/statusWords.ts` implements the rule for the states it names (decision D32 in `.claude/rules/frontend-decisions.md`). The guard `web/src/patterns/status-glyph-guard.test.ts` fails a route or feature that imports a status glyph itself, and `web/src/patterns/status-badge-guard.test.ts` fails a `Badge` whose label is a word of the shared vocabulary (a state shown as a category), unless its file is in `web/ux-exemptions.json`. Everything else (a state outside the vocabulary shown with two different words, a coloured status word) is review only (`agnes-reviewer-ui`); adding a word to the vocabulary needs the person's approval.
- jinja: review only. A Jinja page keeps its current status markup until it is ported to React.

**Known gaps:**

- The Badge guard reads a literal label only: a `Badge` whose text comes from a variable (`{row.state}`) is review only, as are a status word written as plain text and a colour picked for a state.
