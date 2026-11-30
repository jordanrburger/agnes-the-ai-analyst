### Fixed
- **A pasted artifact link no longer loses its last character.** New artifact
  ids, share ids and design-system ids never end in `_` or `-`, which chat apps
  and editors often leave out of a link they make clickable, so the shortened
  link answered "not found". Links made earlier keep working when pasted whole,
  and the not-found messages in the CLI, the reader page and the artifact pages
  now say that a link copied from a chat or an editor may have lost a trailing
  `_` or `-`.
