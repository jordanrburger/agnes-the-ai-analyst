### Internal
- The memory benchmark's B2 arm now backdates each relayed conversation to its
  LoCoMo session date and runs automatic capture in the harness through the
  session-facets job's own functions, so relative dates resolve against the
  session rather than the day of the run. `--b2-capture jobs` keeps the
  previous path through `POST /api/jobs`.
