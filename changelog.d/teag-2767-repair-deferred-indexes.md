### Fixed
- **A startup repair that replays the inbox push migration on a large instance no longer refuses every boot.** When
  `notifications` or `push_deliveries` holds over 200k rows, that migration leaves three indexes for an operator to
  build. The repair now records them as deferred when it replays the migration, and the schema check after it accepts
  them as missing, even if the table is pruned before the check runs. Every other gap still refuses the boot.
