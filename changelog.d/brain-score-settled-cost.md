### Fixed
- **Brain Score: a stopped run's cost settles in the run list without a reload.** Answers that
  were still running when a run stopped settle their cost shortly after; the set page now
  updates the run list, the last-run cost and the Brain menu score when that happens, instead
  of showing the cost from the moment the run stopped until the page is reloaded.
