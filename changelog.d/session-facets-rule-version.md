### Internal
- Each stored session-analysis verdict now records which version of the reconcile rules and which Agnes
  release produced it (`reconcile_version`, `agnes_release`), so a jump in the success rate can be told
  apart from a rule change. Existing rows stay empty.
