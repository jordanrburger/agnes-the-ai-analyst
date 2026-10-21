### Internal

- Backlog rules: a Feature issue needs a `## Feature switch` section naming its rollout switch (or why none is needed), checked by lint rule F5; the `agnes-backlog` skill decides the switch in a new Step 1a.
- `.github/backlog/rules.yml` no longer carries a `version` field and the golden set no longer records `rules_version`; nothing read them, and every rule change rewrote every golden case.
