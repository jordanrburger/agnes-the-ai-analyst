### Fixed
- **A startup repair that replays the inbox push migration on a large instance no longer refuses every boot.** That
  migration leaves an index on `notifications`, and two on `push_deliveries`, for an operator to build when that
  table holds over 200k rows. The repair now records the indexes the migration left while it replays it, and the
  schema check after it accepts them as missing, even if the table is pruned before the check runs. Every other gap
  still refuses the boot.
