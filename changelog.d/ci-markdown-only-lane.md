### Internal
- **A pull request that changes only markdown no longer runs the full test
  matrix.** `ci.yml` classifies the diff (`scripts/ci/ci_scope.py`); a
  markdown-only change under `docs/`, `.claude/`, `changelog.d/` or the root
  skips the 16 test shards and `docker-build` and runs one `docs-tests` job
  with the tests that read the changed files. The required `test` and
  `docker-build` checks still report, so approval and the merge queue work
  unchanged.
