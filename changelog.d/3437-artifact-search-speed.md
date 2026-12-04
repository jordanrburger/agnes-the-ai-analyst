### Changed
- **Artifact search is faster.** The next page of a search ranked by meaning reuses the order of
  the first one for up to two minutes (access is still checked on every page), a repeated search
  does not send the same passages to the re-ranker again, and the word match no longer spends most
  of its time removing accents from texts that have none. The last part also speeds up the plain
  Artifacts list search and its filter counts.
