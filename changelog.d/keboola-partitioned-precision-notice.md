### Added
- **Tables marks a partitioned Keboola table whose numbers lose precision.** NUMERIC, DECIMAL and NUMBER
  columns of a partitioned table stay floating point, so large values can lose digits (the switch
  `keboola_precision_notice`, off by default, #5723). With it on, the table's row shows a "Precision"
  mark naming the columns, and the admin registry returns them as `precision_notice`. Changing the table to a
  full refresh or an incremental sync stores them exactly and clears the mark. The data is the same with the switch off.
