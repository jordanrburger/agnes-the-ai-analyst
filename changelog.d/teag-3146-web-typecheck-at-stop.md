### Internal

- The agent post-edit hook no longer runs a whole-project `tsc` after every web TypeScript edit; the typecheck runs once, incrementally, when a turn that edited web TypeScript ends, and says so when it cannot run.
