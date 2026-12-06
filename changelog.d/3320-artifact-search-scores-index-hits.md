### Fixed
- Artifact search by meaning scores only the sections the vector index returned, so a search over all artifacts answers within its deadline instead of falling back to words with no results. An artifact found only by words is ranked by its word match and re-ranked on its title and summary.
