### Fixed
- **Deleting a person who owns artifacts or design systems answers `409` instead of
  `500`.** The message names how many of each they own, so an admin knows to transfer
  or delete them first; a `?hard=true` purge is refused before it stops any of the
  person's runs or conversations.
