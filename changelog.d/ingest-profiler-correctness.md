### Fixed
- **An uploaded `.xlsx` sheet with a blank row no longer loses every row below it.** Fully empty rows are now skipped instead of ending the read.
- **Numeric column histograms in the data profile are filled again.** The bucketing no longer depends on a function DuckDB does not have, and a failure is logged as a warning.
- **One column holding `inf` or `NaN` no longer wipes the numeric statistics of the other columns in the profile.**
