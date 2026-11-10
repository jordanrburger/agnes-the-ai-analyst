### Changed
- **Exact graph answers now say they cover only what the graph holds.** `graph_aggregate`,
  `agnes graph aggregate` and `POST /api/graph/aggregate` already said a number covers only what
  the caller can read. Their note, the tool description and the analyst prompt now also say that
  facts extraction missed are absent and that one thing recorded under several ids counts more
  than once, so an agent reports the number as a count over the part of the graph it can read, not
  as the true total. Behind the existing **Exact answers from the graph** switch.
