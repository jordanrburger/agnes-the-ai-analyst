### Changed
- **With metric governance on, the analyst agent uses the most trusted definition first.** Before
  computing a business number it looks for an approved metric, then a certified query in state
  `certified`, and only then any other registered metric, saying in the answer when the definition
  it used is not approved or has lapsed. A stale or uncertified certified query counts as the
  agent's own SQL. Instances with metric governance off see no change.
