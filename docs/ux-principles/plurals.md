# plurals

**Status:** proposed

**Rule:** A count shown with its word uses the word that agrees with the count ("1 table", "0 tables", "3 people") and writes the count in the viewer's locale; every count-and-word pair, and every word chosen by a count, comes from the one shared helper.

**Applies to:** every label, heading, toast, placeholder, button text, aria label and description in the React app that shows a number of things with a noun ("3 tables", "1 open topic"), or picks a word by such a number ("is"/"are", "it"/"them", "acts"/"act").

**Not for:** a sentence that says something different about a single record instead of counting it — it names the record (“Archived “Q3 report””), or the language has its own word ("yesterday", "Every hour", "Delete this conversation?"). Words that do not depend on a count. Jinja pages and server-rendered text.

**Why:** On 2026-11-03 about 400 hand-written `n === 1 ? 'x' : 'xs'` ternaries and some 40 local `plural()` helpers in `web/src` each decided the noun on their own: some formatted the count, most did not, a few wrote `count > 1` and showed "0 item". One helper decides the word and formats the count, so every screen reads alike and a fix lands everywhere.

**Enforcement:**

- spa: `pluralize(count, one, other?)` and `pluralWord(count, one, other?)` in `web/src/patterns/pluralize.ts` pick the word with `Intl.PluralRules` (the copy is English) and format the count with `Intl.NumberFormat` in the viewer's locale; `other` defaults to `one` + "s". ESLint `agnes/no-manual-plural` (`web/eslint.config.js`) fails a ternary that compares something with `1` and picks between two strings, two word-named values (`one`/`many`, `noun.one`/`noun.other`) or a hand-written "1 <word>" beside a counted template. Guard: `web/src/patterns/ux-plurals.test.ts` runs the same detector over `web/src` (tests and stories aside) against `web/ux-exemptions.json`; an exempted file is skipped by the lint rule, the number of `debt` entries only goes down, and it is zero.
- jinja: review only. When a Jinja page's count label is touched, make the noun agree with the count.

**Known gaps:**

- The detector reads the ternary only. A plural built another way (`if (n === 1) return …`, a lookup table, `count > 1 ? 's' : ''`) is not caught.
- A singular sentence of its own is told apart from a plural by the absence of a written "1 <word>"; one phrased with "a" or "one" ("one thing to fix") passes.
- Jinja pages are not checked.
