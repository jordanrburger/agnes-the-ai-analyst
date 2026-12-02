# heading-typography

**Status:** accepted

**Rule:** A heading sits clearly apart from the text under it, with a gap of at least 0.4 × the heading's font size between its last line and the first line below, never 0; it takes its size, weight and tracking from the shared type scale, and it is written in sentence case like every label and button.

**Applies to:** every `h1`, `h2` and `h3` on a page and whatever sits directly under it: a page title and its subtitle, section and card headings, panel and dialog titles, empty-state titles. The gap is measured between the bottom of the heading's last line and the top of the first line of text, image or control below it, so a 28px page title needs 11px, a 20px section heading 8px and a 16px panel title 6px. The type scale is the `--ds-fs-*` steps in `app/web/static/css/design-tokens.css` (`title-1` 28px for a page title, `title-2` 20px and `title-3` 18px for sections, `lead` 16px for a panel title, D76), weight 600, and the tracking `app/web/static/css/look-next.css` gives `h1`–`h3`; a page sets none of them on a heading of its own. Sentence case covers headings, field labels, buttons, tabs, menu items and table headers: only the first word and proper nouns start with a capital ("Add data source", not "Add Data Source").

**Not for:** a heading with nothing under it, text beside a heading rather than under it (actions, badges and counts in the heading's row), headings visible only to screen readers, the proper nouns inside a sentence-case label ("Connect Google Drive"), and text an author wrote (artifact pages, chat answers, news, user documentation).

**Why:** On 2026-11-21 the sign-in redesign (TEAG-2426) gave its subtitle `tw:mt-2`, and an inline `style={{ margin: 0 }}` on the same element overrode it, so the subtitle sat 0 px under the heading. The class names read correctly and nothing measured the page, so it was caught only from a screenshot. No principle covered type, and D76 fixed only the type sizes of panels.

**Enforcement:**

- spa: the gap is measured in the browser on every gated page by the `heading-gap` check of `web/gates/layout.spec.ts` (`pnpm --dir web gates:layout`, detector in `web/gates/lib/layout.ts`). It reads the heading's last line and the first line of text under it, or the box of a field, a filled button or an image, with `getBoundingClientRect`, so an inline style that beats a margin class fails exactly like a missing margin; the spec's `heading-typography` fixtures prove a glued subtitle fails and a heading with actions beside it passes. A finding is fixed in the pattern that draws the heading, as every layout finding is. The type scale and sentence case: review only.
- jinja: review only. No page is a Jinja template any more (D66); the Artifacts reader host's own pages (D65) are reviewed by hand.

**Known gaps:**

- A heading's size, weight and tracking outside the scale, and Title Case labels: review only.
- Dialogs, menus and popovers render in a portal outside `#agnes-spa`, which the gate does not read.
- Titles drawn as a `p`, `div` or `span` (`Note` headings, `setting-group__title`, `section-empty__title`) and `h4`–`h6` are not measured.
- The gate measures each page in the state its gate record seeds; an error, empty or loading state that the seed does not reach is not measured.
- No feedback at edit time: the post-edit check (`web/scripts/ux-check-file.ts`) reads source, and a gap only exists once the page is rendered, so a glued heading shows up when `pnpm --dir web gates:layout` runs locally or in CI's frontend gates.
