### Internal

- The `guards` test lane now also runs five cheap whole-repository checks that the impacted pull-request lane missed and the merge queue then failed on most often (the MCP foundation allowlist, the `is_user_admin` read-path ratchet, the documented server-config keys, the eval corpus fixture and the root `CLAUDE.md` size). The unused canary-set builder (`scripts/ci/canary_set.py`) is removed.
