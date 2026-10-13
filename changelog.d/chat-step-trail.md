### Changed
- **The steps Agnes takes read as plain verbs in one quiet line per run.**
  While Agnes works, the line names the step in progress with its elapsed
  time ("Querying data · 4s"); when the turn ends it folds to "4 steps", or
  to the single step's past tense ("Read the data catalog"), and only says
  "1 failed" when nothing recovered. Agnes's own tools get proper names
  instead of humanised ids, a chained shell command is never given a
  friendly label, and a failed step says what went wrong in readable text
  (without "Error executing tool …" prefixes) with a Connect link when a
  connection is missing. Details open on the result first and the SQL or
  command after it. Numbers in result tables are formatted. Live and
  reloaded conversations render the same trail, built from the design
  system's step components; the previous step cards remain as the fallback.
