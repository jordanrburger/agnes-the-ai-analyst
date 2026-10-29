### Fixed
- **A person who cannot open a collection can no longer tell whether it
  exists.** Collection slugs come from collection names, and several routes
  answered "not found" for a missing collection but a different error for one
  that exists and is closed to the caller. The Library file page and the file
  preview, raw and publish routes now answer `404 file_not_found` for both;
  renaming or deleting a collection you cannot open answers
  `404 collection_not_found` for both (someone who can open it but is neither
  owner nor admin still gets `403 collection_not_owned`); and adding a
  collection to your stack answers `404 artefact_not_found` for both instead
  of `403 no_access`.
- **An agent or co-session token gets the same answer for a missing
  collection and an existing one.** Deleting a collection, and the Library's
  folder peek and matching-files rows, used to fail with a server error for
  an existing collection and answer 404 for a missing one. They now refuse
  both alike.
