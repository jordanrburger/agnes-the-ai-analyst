### Fixed

- The reply box on `/me/issues` and `/admin/issues` drew CodeMirror's bare defaults: a monospace placeholder at page size, no padding, no border, and the character counter at body size against the last toolbar button. A rule in `issue_pages.css` never closed its `}`, which swallowed the whole editor stylesheet into its declaration block. The box now carries the same font, padding, radius and focus ring as every other field in the drawer, so it no longer changes size when the editor bundle lands, and the counter recedes to the far right.
- A comment that hit the 8000 character limit printed "Comment is at the 8000 character limit." into the toolbar as a paragraph, and the counter did not turn red. That sentence is a screen-reader live region and the stylesheet that takes it off screen was in the swallowed block.

### Internal

- Every stylesheet the app ships, including the `<style>` block of every template, is checked for a rule opened inside another rule's declaration block. CSS has no parse error for a missing `}`: the rules behind it are swallowed and dropped in silence, which is how the reply box shipped unstyled, and a later append can restore the brace count while leaving them swallowed. The check found and removed a stray `}` in the Library page's own CSS.
