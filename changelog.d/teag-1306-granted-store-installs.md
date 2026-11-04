### Fixed
- **Adding a private skill or plugin shared with your group now shows as added.** The Library and
  the Marketplace read installs without the caller's store-entity grants. A hidden item reached
  through a grant was added, and it was served to the user's agents, but its row still read
  "Add" after every reload. Both now read installs with the same grant set the serve path uses.
