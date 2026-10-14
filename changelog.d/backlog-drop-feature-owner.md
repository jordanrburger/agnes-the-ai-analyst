### Internal
- The backlog feature registry (`.github/backlog/features.yml`) no longer has an `owner` field: whoever is assigned to a feature's epic on GitHub owns it. The issue lint rule `I2-owner` is now `I2-assignee`, a warning that an initiative has nobody assigned, and `I1-registry` checks only the registry entry, its status and the `feature:*` label.
