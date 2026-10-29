### Internal

- CI: the repository variable `MERGE_QUEUE_SCOPE=selected` makes the merge queue run the coverage selector's selection of the entry's own diff instead of the full suite, with a base-commit re-check before it ejects an entry for a failing test and a non-blocking full-suite run on about 10% of entries (`cq-plus-*` jobs); a push to `main` is then skipped when the queue gate already passed. Unset, the queue and the push run exactly as before.
