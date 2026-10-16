# one-meaning-one-word-one-mark

**Status:** accepted

**Rule:** A state is shown the same way everywhere: one meaning has one word and one mark, taken from the shared status vocabulary, and a page never invents a word, colour or icon for a state.

**Applies to:** every status a person reads in the UI: a run, sync, connection, approval, sharing or health state, in tables, cards, page-head facts, detail sections, panels and history lists, and the words that name the same state in buttons, filters and messages.

**Not for:** free-text labels a person typed, and values that are data rather than a state (a count, a category, a plan name).

**Why:** Each page that needed to say "working" or "failed" picked its own word, colour and icon, so the same state read differently from page to page and a reader had to learn each page's dialect. The shared status mark and its vocabulary exist so that a state has one name wherever it appears.

**Enforcement:**

- spa: `StatusMark` with the words in `web/src/patterns/statusWords.ts` implements the rule (decision D32 in `.claude/rules/frontend-decisions.md`). The guard `web/src/patterns/status-glyph-guard.test.ts` fails a route or feature that imports a status glyph itself. A state with no word yet is a question for the person who owns the patterns, never a local word. The rest is review (`agnes-reviewer-ui`).
- jinja: review only. A Jinja page keeps its current status markup until it is ported to React.

**Known gaps:**

- No guard recognises a status word written as plain text, a colour picked for a state, or a `Badge` used for a state instead of a category; review catches them.
