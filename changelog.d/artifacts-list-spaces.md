### Added
- **Spaces in the Artifacts list (with Spaces on).** A space shows as its own kind with a stacked mark and how
  many documents it holds; a document says which spaces it sits in ("In Finance handbook"). The Kind filter
  offers Artifact, Space and App, and a new "In space" filter, next to Origin, narrows to one space's documents
  across the whole list (not only the loaded rows) and counts each space you can read. "Add to space…"
  in a row's ⋯ and in the bulk bar adds artifacts to any space you can edit (several at once; a selected
  space can take the other selected artifacts). Two spaces with the same title stay separate in the filter. The list API,
  `agnes artifact list` / `agnes artifact facets` and the `artifact_list` / `artifact_facets` tools take
  `space` (one space's documents) and `is_space` (`--space` / `--spaces` on the CLI); each row adds `is_space`, `space_member_count` and `spaces` (the readable spaces it
  sits in, `{id, title}`). The facets response adds `spaces` (`{space, title, count}` per readable space,
  ignoring the `space` filter, like `origins`).

### Changed
- The Artifacts list calls its things artifacts: the kind "Page" is now "Artifact" (old `kind=Page` links keep
  working), and New page / the New page dialog are New artifact. Group rows in every list are sentence case
  instead of small capitals.
  In the card grid a space's cover is a fan of paper sheets titled with its first documents, on a soft
  tint of the space colour, that spreads on hover, so a space reads as a container at a glance; an empty
  space shows the layers mark and says "No documents yet". The line under a card's
  title wraps instead of cutting off the owner's name.
