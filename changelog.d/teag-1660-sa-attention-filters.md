### Fixed

- **Session analysis: Needs attention follows the Started by, Person and Agent filters.** On `/admin/session-analysis`, the computed rows (lowest-success Category, most common failure, frustrated or unhappy people) and their Conversations links now keep those filters, and the findings footnote says when findings don't follow them. The most common failure's link no longer lists Correct Refusals the row didn't count, and the rows take the window's rate and failure count from the summary totals.
- **Session analysis: a link carrying Started by, Person or Agent no longer breaks the page while those filters are switched off.** The page ignores them instead of showing "Session analysis is not available".
