### Internal
- The topic-findings agent-tool test no longer fails when a random finding
  id happens to contain `fc0`: it refuses a leaked id or key only where hex
  characters do not surround it.
