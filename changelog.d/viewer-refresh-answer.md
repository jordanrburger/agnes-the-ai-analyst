### Fixed
- **A per-reader report with many certified queries shows its numbers soon
  after its queries finish.** Once a viewer-mode refresh has committed, its
  answer re-checks every entry under one read of the table registry and the
  access rules instead of reading them again for each entry, and judges when
  the next refresh may run on the state it just wrote. The live-data status
  the artifact viewer polls does the same, so it no longer competes with the
  refresh for the database.
