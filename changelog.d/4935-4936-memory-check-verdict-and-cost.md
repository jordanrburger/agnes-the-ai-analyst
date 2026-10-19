### Fixed
- **An expanded memory check no longer shows a verdict from a check that didn't finish.** When the
  proposal's latest evaluation is still running, was stopped by a decision, or ended unverified for a
  reason other than a scored result (the daily check budget was spent, a run errored, it never
  finished), the verdict says the check didn't finish and why, matching the summary, and the answers
  are marked partial. It used to read "The change helps" from a budget-stopped 1-of-3 run.
- **Memory check runs, attempts and evaluations record what they really cost again.** The cost was
  read the moment an attempt finished, before the broker had written its ledger rows, so it was
  often $0.00. Every check tick now re-reads the ledger for attempts that finished in the last 7 days
  and corrects their runs and evaluations; this also fills in the ones already stored as $0.00. The
  daily check budget was never affected.
