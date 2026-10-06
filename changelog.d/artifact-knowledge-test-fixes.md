### Fixed
- Artifact search results: a new search starts on "Best match" and the dropdown shows it, the excerpt highlights the matched words, and a match found in a decision is centred on that decision's text (existing artifacts pick this up when re-indexed).
- Artifact page: the pinned header's "Copy link" has the same menu (reader / review / presentation / raw) as the main header.
- Knowledge map: the Force/Rings choice is remembered per browser; this artifact, final and draft artifacts and decisions by outcome now use clearly different colours and shapes (draft is a hollow dashed circle).
- Decisions card: saving, editing or deleting a decision updates the card in place instead of reloading the page.
- "Suggest from a version" no longer proposes decisions that are already recorded.
- The error for editing a superseded decision names the replacing decision by title instead of showing an id.

### Changed
- The `@` mention suggestions offer an instance Admin only when they have access to the artifact of their own (owner, shared with them or one of their groups; Editor level on a private thread). An Admin typed in by hand is still accepted.
