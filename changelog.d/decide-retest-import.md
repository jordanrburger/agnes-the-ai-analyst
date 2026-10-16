### Fixed
- **Pull-request CI runs its impacted lane again instead of the full suite.**
  Since the merge-queue re-test landed, the plan step in `decide` imported the
  pytest plugin that records queue tests and failed on the runner's bare
  `python3`. Its fallback then marked every pull request as ejected and ran all
  34 test shards plus `ejection-retest` on it. The planner now reads the record
  file names from a module without pytest, and `decide` imports the planner on
  its own first, so a broken import fails the pull request that introduces it
  instead of silently widening every run.
