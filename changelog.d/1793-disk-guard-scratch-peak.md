### Changed
- **The disk guard learns how much scratch space a table sync really uses.** A Keboola sync or
  materialized sync that stages its download on the scratch disk now records the largest scratch use
  it saw for that table, and writes one `Scratch peak` line per table to the server log with the
  path the table took, its output size and that peak. With `features.disk_guard` on, the next
  estimate for the table is never lower than the recorded peak. Syncs that read through the DuckDB
  extension, and the DuckDB spill of the final conversion, are not seen by the measurement.
