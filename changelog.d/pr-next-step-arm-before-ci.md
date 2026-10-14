### Internal

- `pr_next_step` now tells an agent to arm auto-merge as soon as Devin is done with the head and its threads are settled, before the CI and approval waits, so a session that ends during those waits no longer leaves a clean PR outside the merge queue.
