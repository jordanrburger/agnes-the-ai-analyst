### Added
- **Spaces in the Artifacts list (with Spaces on).** A space shows as its own kind with a stacked mark and how
  many artifacts it holds; an artifact says which spaces it sits in ("In Finance handbook"). The Kind filter
  offers Artifact, Space and App (in any case in links), and a new "In space" filter, next to Origin, narrows to one
  space's artifacts across the whole list (not only the loaded rows) and counts each space you can read.
  "Add to space…" in a row's ⋯ and in the bulk bar opens a dialog that mirrors membership: the spaces it is already
  in come first, ticked; untick to remove; a space holding only part of a selection shows a dash; each row says what
  saving will do, one button names the change, and the toast offers Undo. **New space** in the dialog names a space
  that is made when you save. The action shows only to people who can edit a space. Two spaces with the same title
  stay separate in the filter. The list API, `agnes artifact list` / `agnes artifact facets` and the
  `artifact_list` / `artifact_facets` tools take `space` (one space's artifacts) and `is_space` (`--space` /
  `--spaces` on the CLI); each row adds `is_space`, `space_member_count`, `space_preview` (the titles of a space's first three members you can open, in the space's order) and `spaces` (the readable spaces it sits
  in, `{id, title}`). The facets response adds `spaces` (`{space, title, count}` per readable space, ignoring the
  `space` filter, like `origins`).

### Changed
- The Artifacts list calls its things artifacts: the kind "Page" is now "Artifact" (old `kind=Page` links keep
  working), and New page / the New page dialog are New artifact. Group rows in every list are sentence case
  instead of small capitals.
  In the card grid a space without its own cover image shows a fan of paper sheets titled with its first
  artifacts, on a soft tint of the space colour, that spreads on hover, so a space reads as a container at a
  glance; it draws from the list response, with no extra request per card, and an empty space shows the layers
  mark and says "No artifacts yet". A cover the author set wins, as for any artifact. The
  line under a card's title wraps instead of cutting off the owner's name, and a wrapped line never starts with
  a separator dot.
- Pickers fit their content: the shared resource picker no longer opens as a fixed-height box, shows chosen items
  as chips only when several kinds or a search could hide them, and focuses the first row you can pick.
