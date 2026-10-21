# exceptions-carry-marks

**Status:** accepted

**Rule:** In a collection, only the rows that need attention carry a mark; settled rows (healthy, done, default) stay quiet, so an exception is the first thing the eye finds.

**Applies to:** record collections and related-record lists where most rows are in the normal state: tables, cards, activity and history lists, and the status column of each.

**Not for:** a column whose whole job is to show every row's state to compare them (a status board a person filters on), and a collection where no state is the common one.

**Why:** A badge, icon or colour on every row makes a long list loud and hides the one row that failed. When the common case is quiet, a failing, waiting or blocked row stands out without a filter.

**Enforcement:**

- spa: `StatusMark` passed `quiet` in a list draws nothing for a settled row (decision D32), so a list built on it follows the rule. Whether a list passes `quiet`, and every collection not built on it, is review only (`agnes-reviewer-ui`).
- jinja: review only.

**Known gaps:**

- No guard detects a list that leaves out `quiet` or marks every row some other way.
- Which states count as settled for a given collection is a judgement the reviewer makes from the page's purpose.
