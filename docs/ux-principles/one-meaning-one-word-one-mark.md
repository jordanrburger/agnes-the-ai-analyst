# one-meaning-one-word-one-mark

**Status:** accepted

**Rule:** A state is shown the same way everywhere: one meaning has one word and one mark, taken from the shared status vocabulary, and a page never invents a word, colour or icon for a state.

**Applies to:** every status a person reads in the UI: a run, sync, connection, approval, sharing or health state, in tables, cards, page-head facts, detail sections, panels and history lists, and the words that name the same state in buttons, filters and messages.

**Not for:** free-text labels a person typed, and values that are data rather than a state (a count, a category, a plan name).

**Why:** Each page that needed to say "working" or "failed" picked its own word, colour and icon, so the same state read differently from page to page and a reader had to learn each page's dialect. The shared status mark and its vocabulary exist so that a state has one name wherever it appears.

**Enforcement:**

- spa: review only (`agnes-reviewer-ui` and the frontend rules). Use the status pattern and vocabulary the catalogue in `web/src/patterns/README.md` and `.claude/rules/frontend-decisions.md` name at the time of the change; a state with no name yet is a pattern change, not a local word.
- jinja: review only. A Jinja page keeps its current status markup until it is ported to React.

**Known gaps:**

- No guard recognises a locally written status word, colour or icon.
- A status written as plain coloured text, or a `Badge` variant picked for one page, is not detected.
