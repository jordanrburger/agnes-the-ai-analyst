### Internal
- **Shadow recall no longer counts flakes and shared breakage as selector misses.** `scripts/ci/shadow_recall.py` drops
  failures of a test that passed on rerun in at least two runs of the window, and failures of a test that failed as a
  new failure under at least three pull requests that did not change its file (`--shared-breakage-prs`), so the
  coverage selector's change-level recall measures what a `selected` merge queue would actually let through.
- **Shadow recall finds a merge-queue cascade whichever entry reported first.** A failure the entry ahead (the run of
  the base commit) also had is carried over even when that entry's results were recorded after the entry behind it.
