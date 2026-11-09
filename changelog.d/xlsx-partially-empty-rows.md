### Fixed
- **An uploaded `.xlsx` sheet keeps every row that has at least one filled cell.** A row with one
  empty cell was dropped along with the fully blank ones; now only rows whose cells are all empty
  are skipped.
