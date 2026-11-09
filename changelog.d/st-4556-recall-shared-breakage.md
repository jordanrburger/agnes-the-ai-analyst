### Internal
- **Shadow recall no longer counts flakes and shared breakage as selector misses.** `scripts/ci/shadow_recall.py` drops
  failures of a test that passed on rerun in at least two runs of the window, and failures of a test that failed as a
  new failure under at least three pull requests that did not change its file within 24 hours (`--shared-breakage-prs`,
  `--shared-breakage-hours`), so the coverage selector's change-level recall measures what a `selected` merge queue
  would actually let through.
- **Shadow recall finds a merge-queue cascade whichever entry reported first.** A failure the entry ahead (the run of
  the base commit) also had is carried over even when that entry's results were recorded after the entry behind it.
- **The coverage selector runs the tests that name a changed module-level name.** A test that reads a registry such as
  `FOUNDATION_TOOL_NAMES` at run time is not attributed to it by coverage, because the module body ran at import; the
  selector now adds every test file naming a changed top-level name (up to the usual 40-file cap), which caught the
  gate-table guard of `tests/test_mcp_passthrough_api.py` it had missed on PR 6747.
