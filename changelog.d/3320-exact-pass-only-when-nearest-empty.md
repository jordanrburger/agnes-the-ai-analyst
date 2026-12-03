### Changed
- Artifact search by meaning scores every readable section only when the vector index finds no readable artifact, so a search over all artifacts no longer spends tens of seconds on that scan and runs into its deadline. A search in a narrow view, such as your own artifacts, can now list fewer artifacts: those found by words or among the nearest sections.
