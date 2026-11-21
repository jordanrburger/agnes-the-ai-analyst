### Changed
- **Headings no longer touch the text under them.** A page subtitle now starts
  12 px under the page title, a section's detail line 4 px under the section
  title, and the search in a list beside its record 12 px under the list's
  title. The Log out page separates its title, its text and its button.

### Internal
- The layout gate now fails any page where the first line under an `h1`, `h2`
  or `h3` starts less than 0.4 × the heading's font size below it. The gate
  measures the rendered page, so an inline margin that overrides a margin
  class fails too. The rule is recorded as the proposed `heading-typography`
  UX principle.
