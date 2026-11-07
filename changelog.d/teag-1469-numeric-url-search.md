### Fixed
- **A digits-only search in the address no longer breaks the page.** Opening
  `/knowledge/all?q=2025`, any Knowledge tab, `/documentation`, `/agents` or
  Admin → Access → Resources with a search term made only of digits showed
  "Something went wrong!" instead of the results. The pages now read a plain
  value in the address (digits, `true`, `false`) as the text it was typed as.
- **Ask about an artifact opens its Ask chat again.** The Ask link
  (`/chat?artifact=…&ask=1`) lost its `ask=1` and always started a plain new
  discussion; it now reuses or starts the artifact's Ask chat, as designed.
