### Added
- **Tables marks a partitioned Keboola table whose numbers lose precision.** NUMERIC, DECIMAL and NUMBER
  columns of a partitioned table stay floating point, so large values can lose digits (the switch
  `keboola_precision_notice`, off by default, #5723). With it on, the table's row shows a "Precision"
  mark naming the columns, and the admin registry returns them as `precision_notice`. Reloading the table
  with an exact numeric type clears the mark. The data is the same with the switch off.
