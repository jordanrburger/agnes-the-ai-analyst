### Changed
- **People lights up several highlights at once.** In Display, the Light up
  switches (Leads, Agents, Groups, Agent questions, Coverage gaps, Away, Needs
  fixing) now combine: a card or row lights up when it matches any of them, and
  each says which it matches. `highlight` on `GET /api/directory/reporting-lines`
  and `view` on `GET /api/directory/people` repeat (`highlight_lenses`,
  `matched_views`), as do `agnes directory reporting-lines --highlight`,
  `agnes directory search --view` and the matching MCP tools.
