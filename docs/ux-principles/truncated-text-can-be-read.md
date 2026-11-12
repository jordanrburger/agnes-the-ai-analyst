# truncated-text-can-be-read

**Status:** proposed

**Rule:** Text cut with an ellipsis can be read in full: its whole value shows when the pointer rests on it, and a person never has to guess what a shortened name, path or line says.

**Applies to:** every name, title, path, owner, preview line and error line in the React app that is cut to one or a few lines with an ellipsis (`tw:truncate`, `tw:line-clamp-*`): table cells, list rows, cards, pickers, headers.

**Not for:** text that is cut on purpose and can be opened in place (a collapsed message with Show more), decorative text, and Jinja pages.

**Why:** On 2026-11-05, 30 elements in routes and features cut text with an ellipsis and no way to read the rest: file names in pickers, channel and topic titles, owners, error lines in the sync list. A long name that differs only at its end could not be told apart. TEAG-1452.

**Enforcement:**

- spa: an element cut with `tw:truncate` or `tw:line-clamp-*` carries `title` with its full text (or `aria-label`), or the text goes through the design system's `Truncated`, which shows a tooltip when the text is cut. Guard: `web/src/patterns/ux-truncated-text.test.ts` fails, in routes and features, a native element with one of those classes and no `title` or `aria-label`, unless the file is a `debt` entry in `web/ux-exemptions.json` whose `count` covers it; the total only goes down.
- jinja: review only.

**Known gaps:**

- 7 files with 8 truncations are `debt`: their content is more than one expression (an icon and a name, a conditional), so the full text needs composing.
- `title` shows on pointer hover, not on keyboard focus of non-focusable text; `Truncated` is the fuller answer and a later step.
- Truncation inside `web/src/patterns` (`TitleCell`, `ListRow`) and through CSS classes other than the Tailwind ones is not scanned.
