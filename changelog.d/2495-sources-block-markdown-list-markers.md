### Fixed
- **A `sources` block written as a markdown list parsed as no sources at all.**
  An answer's machine-readable `sources` trailer is one claim per line
  (`table: mrr`), but a model asked for "one per line" often reaches for a
  bullet or numbered list instead — more so the more lines the block has,
  which is exactly a multi-document run. Every such line silently failed to
  parse, so a real answer naming several documents rendered its sources row
  as "none declared", indistinguishable from an answer that cited nothing.
  `- `, `* `, `• `, `1.` and `1)` markers in front of a claim's `kind:` are
  now tolerated the same way trailing backticks already were.
