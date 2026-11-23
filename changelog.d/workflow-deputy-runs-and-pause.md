### Fixed
- **A workflow's deputy can look at its runs.** The Settings tab promised that a deputy can look at runs, but a
  deputy the workflow was not shared with as an Editor got "not found" for the run list and every run. An active
  deputy now sees the Runs tab, the run list, its summary and each run's detail, including the "Not sure it was
  sent" buttons they may answer; a deputy who cannot read the workflow gets no definition with a run, and a deputy
  still cannot start or cancel runs. The deputy description no longer promises re-running a failed run, which no
  deputy can do yet. See [Workflows](/documentation/workflows).
- **A workflow paused by its deputy says so.** The page said "Paused because the owner paused it." when a deputy
  had paused the workflow; it now names the deputy, for example "Paused because Jana Nováková paused it as a
  deputy."
