### Fixed
- Agent addresses generated from long names now fit the same 64-character limit as explicit addresses, including collision suffixes. Existing addresses remain usable, and draft addresses still follow name changes.
- Agent, schedule and agent template names reject invalid Unicode instead of failing while saving or displaying them. Valid Unicode names, including emoji, remain supported.
